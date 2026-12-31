"""The engine program OpenAlgo installs for itself from a pinned release."""

from __future__ import annotations

import dataclasses
import hashlib
import io
import os
import sys
import tarfile
import zipfile
from pathlib import Path

import httpx
import pytest

from services.agent.engines import discovery, procs, standalone
from services.agent.engines.acp import grok_build_box_posix, opencode
from services.agent.engines.spec import EngineSpec, Release, ReleaseAsset, get_spec

HOSTS = ("github.com", "release-assets.githubusercontent.com")
PROGRAM = b"\x7fELF the pinned program"
URL = "https://github.com/anomalyco/opencode/releases/download/v9.9.9/opencode"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def zipped(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def tarred(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class Server:
    """github.com redirects each archive to the asset host, which serves it."""

    def __init__(
        self, archive: bytes, *, redirect_to: str = "release-assets.githubusercontent.com"
    ):
        self.archive = archive
        self.redirect_to = redirect_to
        self.asked: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request.url.host)
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": f"https://{self.redirect_to}/a"})
        return httpx.Response(200, content=self.archive)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self), follow_redirects=False)


@pytest.fixture
def place(monkeypatch, tmp_path):
    monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "scratch")
    home = tmp_path / "home"
    home.mkdir()
    return {"HOME": str(home), "USERPROFILE": str(home)}


def pinned(
    archive: bytes,
    *,
    program: bytes = PROGRAM,
    zip_form: bool = True,
    size: int | None = None,
    url: str | None = None,
) -> tuple[EngineSpec, str]:
    key = standalone.release_platform()
    name = "opencode.exe" if key.startswith("win32") else "opencode"
    asset = ReleaseAsset(
        url=url or URL + (".zip" if zip_form else ".tar.gz"),
        sha256=sha(archive),
        size=len(archive) if size is None else size,
        program=name,
        program_sha256=sha(program),
    )
    release = Release(version="9.9.9", hosts=HOSTS, assets={key: asset})
    return dataclasses.replace(get_spec("opencode"), release=release), name


def release_of(spec: EngineSpec) -> Release:
    assert spec.release is not None
    return spec.release


def files_under(folder: Path) -> list[str]:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())


class TestPlatform:
    @pytest.mark.parametrize(
        ("system", "machine", "musl", "key"),
        [
            ("win32", "AMD64", None, "win32-x64"),
            ("win32", "ARM64", None, "win32-arm64"),
            ("darwin", "arm64", None, "darwin-arm64"),
            ("darwin", "x86_64", None, "darwin-x64"),
            ("linux", "x86_64", False, "linux-x64"),
            ("linux", "aarch64", False, "linux-arm64"),
            ("linux", "x86_64", True, "linux-x64-musl"),
            ("linux", "aarch64", True, "linux-arm64-musl"),
        ],
    )
    def test_each_machine_has_its_key(self, system, machine, musl, key):
        assert standalone.release_platform(system, machine, musl) == key


class TestInstall:
    @pytest.mark.parametrize("zip_form", [True, False], ids=["zip", "tar.gz"])
    def test_the_pinned_program_alone_is_put_in_place_and_found(self, place, zip_form):
        key = standalone.release_platform()
        name = "opencode.exe" if key.startswith("win32") else "opencode"
        members = {name: PROGRAM, "../outside": b"x", "LICENSE": b"text"}
        archive = zipped(members) if zip_form else tarred(members)
        spec, _ = pinned(archive, zip_form=zip_form)
        server = Server(archive)

        program = standalone.install(spec, client=server.client(), source=place)

        assert program.read_bytes() == PROGRAM
        assert program == standalone.program_path(spec, "9.9.9", place)
        assert standalone.verified_program(spec, place) == program
        root = standalone.programs_root(place)
        assert files_under(root / "opencode") == sorted([str(Path("9.9.9") / "bin" / name)])
        assert not (root.parent / "outside").exists()
        assert server.asked == ["github.com", "release-assets.githubusercontent.com"]

    def test_an_archive_that_is_not_the_pinned_one_is_refused_and_nothing_stays(self, place):
        spec, name = pinned(zipped({"opencode": PROGRAM}))
        other = zipped({name: b"another program"})
        release = release_of(spec)
        assets = {key: dataclasses.replace(a, size=len(other)) for key, a in release.assets.items()}
        spec = dataclasses.replace(spec, release=dataclasses.replace(release, assets=assets))

        with pytest.raises(standalone.InstallRefused, match="did not match"):
            standalone.install(spec, client=Server(other).client(), source=place)

        assert files_under(standalone.programs_root(place)) == []

    def test_a_program_that_is_not_the_pinned_one_is_refused(self, place):
        spec, name = pinned(b"")
        archive = zipped({name: b"another program"})
        spec, _ = pinned(archive)

        with pytest.raises(standalone.InstallRefused, match="program in the download"):
            standalone.install(spec, client=Server(archive).client(), source=place)

        assert files_under(standalone.programs_root(place)) == []

    def test_a_larger_download_is_cut_off(self, place):
        spec, name = pinned(b"")
        archive = zipped({name: PROGRAM})
        spec, _ = pinned(archive, size=len(archive) - 1)

        with pytest.raises(standalone.InstallRefused, match="larger"):
            standalone.install(spec, client=Server(archive).client(), source=place)

    def test_a_redirect_to_another_host_is_never_followed(self, place):
        spec, name = pinned(b"")
        archive = zipped({name: PROGRAM})
        spec, _ = pinned(archive)
        server = Server(archive, redirect_to="downloads.example.com")

        with pytest.raises(standalone.InstallRefused, match="downloads.example.com"):
            standalone.install(spec, client=server.client(), source=place)

        assert server.asked == ["github.com"]

    def test_a_plain_http_link_is_never_asked(self, place):
        spec, name = pinned(b"")
        archive = zipped({name: PROGRAM})
        spec, _ = pinned(archive, url="http://github.com/a.zip")
        server = Server(archive)

        with pytest.raises(standalone.InstallRefused):
            standalone.install(spec, client=server.client(), source=place)

        assert server.asked == []


class TestFound:
    def install_one(self, place) -> tuple[EngineSpec, Path]:
        key = standalone.release_platform()
        name = "opencode.exe" if key.startswith("win32") else "opencode"
        archive = zipped({name: PROGRAM})
        spec, _ = pinned(archive)
        return spec, standalone.install(spec, client=Server(archive).client(), source=place)

    def test_a_changed_program_is_never_used(self, place):
        spec, program = self.install_one(place)
        program.write_bytes(b"changed")
        os.utime(program, ns=(1, 1))

        assert standalone.verified_program(spec, place) is None
        assert standalone.verified_folders([spec], place) == []

    def test_an_earlier_pinned_program_is_still_used(self, place):
        spec, program = self.install_one(place)
        key = standalone.release_platform()
        release = release_of(spec)
        newer = dataclasses.replace(
            release,
            assets={key: dataclasses.replace(release.assets[key], program_sha256=sha(b"new"))},
            previous={key: (sha(PROGRAM),)},
        )

        assert (
            standalone.verified_program(dataclasses.replace(spec, release=newer), place) == program
        )

    def test_its_folder_comes_after_every_other_folder(self, place, monkeypatch, tmp_path):
        spec, program = self.install_one(place)
        own = tmp_path / "traders-own"
        own.mkdir()
        monkeypatch.setattr(standalone, "all_specs", lambda: (spec,))
        source = {**place, "PATH": str(own)}

        built = discovery.build_search_path(source, login_shell=False)

        assert built[0] == str(own)
        assert built[-1] == str(program.parent)


class TestPin:
    def test_opencode_pins_the_release_its_confinement_was_checked_on(self):
        release = get_spec("opencode").release

        assert release is not None and release.version == opencode.MIN_VERSION_2
        assert set(release.assets) == {
            "win32-x64",
            "win32-arm64",
            "darwin-x64",
            "darwin-arm64",
            "linux-x64",
            "linux-arm64",
            "linux-x64-musl",
            "linux-arm64-musl",
        }
        for key, asset in release.assets.items():
            assert asset.url.startswith(
                "https://github.com/anomalyco/opencode/releases/download/v2.5.1/opencode-"
            ), key
            assert standalone._allowed(asset.url, release.hosts), key
            assert len(asset.sha256) == len(asset.program_sha256) == 64, key
            assert Path(asset.program).name == (
                "opencode.exe" if key.startswith("win32") else "opencode"
            )


TEAM = "5NZ4Q7NXJ4"


class Codesign:
    """``/usr/bin/codesign`` as the test says: each call's arguments, and its exit status."""

    def __init__(self, code: int | None = 0):
        self.code = code
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> int | None:
        self.calls.append(list(args))
        return self.code


@pytest.fixture
def on_a_mac(monkeypatch):
    monkeypatch.setattr(standalone, "release_platform", lambda *_args, **_kw: "darwin-arm64")
    standalone.forget_signers()
    codesign = Codesign()
    monkeypatch.setattr(standalone, "run_codesign", codesign)
    yield codesign
    standalone.forget_signers()


def signed_release(archive: bytes) -> EngineSpec:
    spec, _name = pinned(archive)
    release = dataclasses.replace(release_of(spec), mac_team_id=TEAM)
    return dataclasses.replace(spec, release=release)


class TestMacSigner:
    def test_a_copy_signed_by_the_pinned_team_is_installed_and_used(self, place, on_a_mac):
        archive = zipped({"opencode": PROGRAM})
        spec = signed_release(archive)

        program = standalone.install(spec, client=Server(archive).client(), source=place)

        assert standalone.verified_program(spec, place) == program
        (asked, *_rest) = on_a_mac.calls
        assert asked[:3] == ["--verify", "--strict", "-R"]
        assert f'certificate leaf[subject.OU] = "{TEAM}"' in asked[3]
        assert "anchor apple generic" in asked[3]
        assert asked[-1].endswith("opencode")

    @pytest.mark.parametrize("code", [1, None], ids=["not signed by it", "codesign did not run"])
    def test_an_unsigned_download_is_refused_and_nothing_stays(self, place, on_a_mac, code):
        on_a_mac.code = code
        archive = zipped({"opencode": PROGRAM})
        spec = signed_release(archive)

        with pytest.raises(standalone.InstallRefused) as refused:
            standalone.install(spec, client=Server(archive).client(), source=place)

        assert refused.value.sentence == (
            "The downloaded OpenCode is not signed by its maker, so nothing was installed."
        )
        assert files_under(standalone.programs_root(place)) == []
        assert standalone.verified_program(spec, place) is None

    def test_a_copy_no_longer_signed_is_never_used(self, place, on_a_mac):
        archive = zipped({"opencode": PROGRAM})
        spec = signed_release(archive)
        standalone.install(spec, client=Server(archive).client(), source=place)
        standalone.forget_signers()
        on_a_mac.code = 1

        assert standalone.verified_program(spec, place) is None
        assert standalone.verified_folders([spec], place) == []

    def test_the_signer_is_asked_once_a_start_for_an_unchanged_copy(self, place, on_a_mac):
        archive = zipped({"opencode": PROGRAM})
        spec = signed_release(archive)
        program = standalone.install(spec, client=Server(archive).client(), source=place)
        asked = len(on_a_mac.calls)

        standalone.verified_program(spec, place)
        standalone.verified_program(spec, place)
        same = len(on_a_mac.calls)
        standalone.forget_signers()
        standalone.verified_program(spec, place)

        assert same == asked
        assert len(on_a_mac.calls) == asked + 1
        assert on_a_mac.calls[-1][-1] == str(program)

    def test_a_signer_that_could_not_run_is_asked_again_and_fails_closed_meanwhile(
        self, place, on_a_mac
    ):
        archive = zipped({"opencode": PROGRAM})
        spec = signed_release(archive)
        program = standalone.install(spec, client=Server(archive).client(), source=place)
        standalone.forget_signers()
        asked = len(on_a_mac.calls)
        on_a_mac.code = None

        unanswered = standalone.verified_program(spec, place)
        again = standalone.verified_program(spec, place)
        on_a_mac.code = 0
        answered = standalone.verified_program(spec, place)

        assert unanswered is None and again is None
        assert answered == program
        assert len(on_a_mac.calls) == asked + 3

    @pytest.mark.skipif(os.name == "nt", reason="Windows reports no change time in st_ctime")
    def test_a_copy_whose_file_changed_is_asked_again(self, place, on_a_mac):
        archive = zipped({"opencode": PROGRAM})
        spec = signed_release(archive)
        program = standalone.install(spec, client=Server(archive).client(), source=place)
        standalone.verified_program(spec, place)
        asked = len(on_a_mac.calls)
        os.chmod(program, 0o700)
        os.chmod(program, 0o755)

        standalone.verified_program(spec, place)

        assert len(on_a_mac.calls) == asked + 1

    @pytest.mark.parametrize(
        ("platform_key", "team"),
        [("linux-x64", TEAM), ("linux-arm64-musl", TEAM), ("darwin-arm64", None)],
    )
    def test_no_signer_is_asked_off_a_mac_or_without_a_team(
        self, place, monkeypatch, platform_key, team
    ):
        monkeypatch.setattr(standalone, "release_platform", lambda *_args, **_kw: platform_key)
        standalone.forget_signers()
        codesign = Codesign(code=1)
        monkeypatch.setattr(standalone, "run_codesign", codesign)
        archive = zipped({"opencode": PROGRAM})
        spec, _name = pinned(archive)
        spec = dataclasses.replace(
            spec, release=dataclasses.replace(release_of(spec), mac_team_id=team)
        )

        program = standalone.install(spec, client=Server(archive).client(), source=place)

        assert standalone.verified_program(spec, place) == program
        assert codesign.calls == []

    @pytest.mark.skipif(sys.platform != "darwin", reason="codesign exists only on macOS")
    def test_the_real_codesign_answers_for_a_signed_program(self, place):
        assert standalone.run_codesign(["--verify", "--strict", "/usr/bin/true"]) == 0

    @pytest.mark.skipif(sys.platform != "darwin", reason="codesign exists only on macOS")
    def test_on_a_real_mac_a_copy_without_its_makers_signature_is_never_installed(self, place):
        standalone.forget_signers()
        archive = zipped({"opencode": PROGRAM})
        spec = signed_release(archive)

        with pytest.raises(standalone.InstallRefused, match="not signed by its maker"):
            standalone.install(spec, client=Server(archive).client(), source=place)

        assert standalone.verified_program(spec, place) is None

    def test_opencode_names_its_makers_team(self):
        assert release_of(opencode.SPEC_2).mac_team_id == TEAM


MACHINES = (
    ("win32", "win32-x64"),
    ("win32", "win32-arm64"),
    ("darwin", "darwin-arm64"),
    ("darwin", "darwin-x64"),
    ("linux", "linux-x64"),
    ("linux", "linux-arm64"),
    ("linux", "linux-x64-musl"),
    ("linux", "linux-arm64-musl"),
)


@pytest.mark.parametrize(("system", "key"), MACHINES)
def test_every_real_spec_is_checked_on_every_machine(system, key, place, monkeypatch):
    """The search path and the full engine check finish with every real spec on
    every machine OpenAlgo knows, and an engine with no build for the machine
    says so on its row."""
    monkeypatch.setattr(standalone, "release_platform", lambda *_args, **_kw: key)
    monkeypatch.setattr(discovery, "current_platform", lambda: system)
    monkeypatch.setattr(grok_build_box_posix, "MAC_READY", True)
    source = {**place, "PATH": ""}
    monkeypatch.setattr(
        discovery,
        "search_path",
        lambda rebuild=False: discovery.build_search_path(source, login_shell=False),
    )
    checked = []

    def probe(spec, **_kw):
        checked.append(spec.kind)
        return discovery.EngineState(spec.kind, installed=False)

    monkeypatch.setattr(discovery, "probe_engine", probe)

    states = {state.kind: state for state in discovery._probe_all({}, False, False)}

    assert set(states) == {spec.kind for spec in standalone.all_specs()}
    grok = get_spec("grok_build")
    assert grok.release is not None
    if key in grok.release.assets:
        assert "grok_build" in checked
    else:
        assert states["grok_build"].available is False
        assert (states["grok_build"].reason or "").startswith(
            "Grok Build SDK is not available on this system."
        )


def test_one_spec_that_cannot_be_looked_for_leaves_the_others(place, monkeypatch):
    real = standalone.verified_program
    broken = get_spec("grok_build")

    def look(spec, source=None):
        if spec.kind == broken.kind:
            raise IndexError("tuple index out of range")
        return real(spec, source)

    monkeypatch.setattr(standalone, "verified_program", look)
    monkeypatch.setattr(
        discovery, "search_path", lambda rebuild=False: (_ for _ in ()).throw(KeyError("x"))
    )
    monkeypatch.setattr(
        discovery,
        "probe_engine",
        lambda spec, **_kw: discovery.EngineState(spec.kind, installed=False),
    )

    assert isinstance(standalone.verified_folders(source=place), list)
    states = discovery._probe_all({}, False, False)

    assert len(states) == len(standalone.all_specs())
