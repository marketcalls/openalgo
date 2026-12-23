# Partly ported from OpenMausBot (server/drivers/grok-build/driver.ts, server/drivers/grok-build/account.ts, server/drivers/grok-build/plan.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python as an ACP spec, the SDK installed from its pinned wheel, the key read from OpenAlgo's vault.
"""Grok Build SDK: its spec.

Grok Build's agent runs here through its own SDK, the ``cursor-sdk`` Python
package, which bundles the Node.js and the ``@cursor/sdk`` it drives. The
package is proprietary, so OpenAlgo never ships it, nor does its Docker image:
it installs the pinned wheel for this machine when the trader chooses Install
(``RELEASE``). Its turns run :mod:`grok_build_agent`, OpenAlgo's own ACP
adapter on that package, with OpenAlgo's Python.

This is not ``grok`` (``acp/grok.py``), the Grok Build CLI with a SuperGrok
device sign-in; the two keep their sign-ins and models apart.

Sign-in is OpenAlgo's own browser sign-in (:mod:`services.agent.grok_build_auth`),
whose 90-day key is sealed in the vault; status and models are the account's
answers to ``/v1/me`` and ``/v1/models`` (:mod:`services.agent.grok_build_account`).
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from services.agent.engines import procs, standalone
from services.agent.engines.acp.launch import AcpLaunch, Authentication
from services.agent.engines.discovery import EngineState
from services.agent.engines.models import EngineModels, keep_listed
from services.agent.engines.spec import (
    Confinement,
    EngineSpec,
    Install,
    InstallStep,
    Leftovers,
    LinkRule,
    ModelList,
    Release,
    ReleaseAsset,
    ReleaseExtras,
    ReleasePart,
    SignIn,
)
from services.agent.engines.status import SignInStatus
from services.agent.frames import ErrorKind
from utils.install_kind import in_docker
from utils.logging import get_logger


def _auth() -> Any:
    from services.agent import grok_build_auth

    return grok_build_auth


def _account() -> Any:
    from services.agent import grok_build_account

    return grok_build_account


class _BrowserSignIn:
    """:mod:`services.agent.grok_build_auth`, loaded at the first sign-in call:
    the vault it reads is not loaded with the engine specs."""

    def start(self, kind: str, *, force: bool = False) -> object:
        return _auth().start(kind, force=force)

    def status(self, kind: str) -> object:
        return _auth().status(kind)

    def cancel(self, kind: str) -> object:
        return _auth().cancel(kind)

    def sign_out(self, kind: str) -> object:
        return _auth().sign_out(kind)

    def holds(self, kind: str) -> bool:
        return bool(_auth().holds(kind))


logger = get_logger(__name__)

TITLE = "Grok Build SDK"
ACCOUNT = "Grok Build"
#: The tools Grok Build's model is offered with the adapter's ``tools`` and
#: ``disallowed_tools``, as the model names them: the list of an MCP server's
#: tools, and a call of one, which reaches the bridge alone through the SDK's
#: tool approval. Any other name a Test's model reports fails the Test.
MODEL_TOOLS = ("GetDynamicTools", "CallDynamicTool")
#: The sign-in tool Grok Build's model is offered under the bridge's own server
#: name whatever ``disallowed_tools`` says; cursor-sdk 1.6.1 tells Cursor its
#: client supports MCP sign-in (``supportsMcpAuth: true``, fixed in
#: ``dist/esm/679.js``). The bridge does not serve it; a call of it is refused
#: by the approval callback or by the SDK, which does not support MCP sign-in
#: in local runs, and is a breach.
LISTED_ONLY = ("mcp_auth",)
VAULT_SILENT = f"OpenAlgo could not read the {TITLE} sign-in just now. Try again."
CHANGED_FILES = (
    f"{TITLE}'s files are not the ones OpenAlgo installed, so it was not started. "
    "Install it again in Agent settings, Engines."
)
KIND = "grok_build"
VERSION = "1.6.1"
ADAPTER = Path(__file__).resolve().with_name("grok_build_agent.py")
BOX = Path(__file__).resolve().with_name("grok_build_box.py")
#: OpenAlgo's own code a turn runs: the adapter, its sign-in and the boundary.
BOUNDARY_FILES = (
    *(
        ADAPTER.with_name(name)
        for name in (
            "grok_build_agent.py",
            "grok_build_inside.py",
            "grok_build_login.py",
            "grok_build_login.cjs",
            "grok_build_box.py",
            "grok_build_box_posix.py",
        )
    ),
    *(
        ADAPTER.parent.parent / name
        for name in ("win_box.py", "win_access.py", "linux_box.py", "mac_box.py")
    ),
)
PROJECT_ROOT = Path(__file__).resolve().parents[4]
BRIDGE_URL_ENV = "OPENALGO_BRIDGE_URL"
CHECKS_ENV = "OPENALGO_BOX_CHECKS"
RUNTIME_FOLDER = "runtime"
BOUNDARY_FAILED = (
    f"{TITLE} was not started: the system could not set up the boundary that keeps it out of "
    "your other files. Try again, and restart the computer if it keeps failing."
)
OTHERS_WORK = " The other engines still work."
LOOKUP_FAILED = (
    f"{TITLE} could not look up {ACCOUNT}'s address from inside its boundary. On Linux it "
    "asks this computer's name server by TCP on port 53, never by UDP: make sure that name "
    "server answers over TCP, as systemd-resolved and Docker's do." + OTHERS_WORK
)
#: Why no boundary can be set up here, as the trader is told.
UNCONFINABLE = {
    "kernel": (
        f"{TITLE} needs Linux kernel 6.7 or newer, which can keep it away from OpenAlgo's own "
        "port and the other services on this computer; this one runs {release}."
    ),
    "landlock": (
        f"{TITLE} needs the Linux Landlock feature to keep it out of your other files, and it "
        "is switched off on this system."
    ),
    "landlock_docker": (
        f"{TITLE} needs the Linux Landlock feature to keep it out of your other files, and "
        "this container does not allow it."
    ),
    "seccomp": f"{TITLE} could not set up its boundary on this system.",
    "capabilities": (
        f"{TITLE} could not give up the administrator rights OpenAlgo runs with here, so "
        "OpenAlgo does not run it. Run OpenAlgo as an ordinary user."
    ),
    "unreadable": (
        f"{TITLE} was not started: without the administrator rights OpenAlgo runs with, it "
        "cannot open a folder it needs, such as OpenAlgo's own folder in another user's home. "
        "Run OpenAlgo as the user who owns its folder."
    ),
    "sandbox": (
        f"{TITLE} needs macOS's sandbox-exec to keep it out of your other files, and it is "
        "missing on this Mac."
    ),
    "platform": f"{TITLE} has no boundary on this system yet, so OpenAlgo does not run it here.",
    "logon": (
        f"{TITLE} was not started: OpenAlgo runs here without a Windows sign-in of its own "
        "(as a service, a scheduled task or another account), and it runs Grok Build SDK only "
        "under one. Start OpenAlgo from your own Windows sign-in."
    ),
    "network": (
        f"{TITLE} was not started: inside its boundary it could not open a connection on this "
        "computer, which it needs to reach Grok."
    ),
    "mac": (
        f"{TITLE} is not available on a Mac yet: macOS's sandbox still lets a program read "
        "how your other programs were started, keys in their settings included, and OpenAlgo "
        f"runs {TITLE} only where it cannot."
    ),
    "devnull": (
        f"{TITLE} was not started: Windows does not let its app container open the null "
        "device here, and the Python it runs on cannot be handed one. Install Grok Build SDK "
        "again from the Engines page, which puts back the Python OpenAlgo pins for it."
    ),
}
#: What a check inside the boundary could read or reach, as the trader is told.
READABLE = {
    "env": "OpenAlgo's .env file",
    "database": "OpenAlgo's database",
    "vault": "OpenAlgo's key vault",
    "openalgo": "OpenAlgo's own folder",
    "profile": "your user folder",
    "canary": "another conversation's folder",
    "other_conversation": "another conversation's folder",
    "socket": "a local socket outside its folders",
    "loopback": "a service on this computer",
    "udp": "the network by UDP",
    "registry": "your Windows settings in the registry, your environment variables among them",
    "autologon_password": "the password Windows keeps for signing in automatically",
    "machine_variable": "a machine-wide environment variable named like a key, token or password",
    "process": "OpenAlgo's running process",
    "signal": "OpenAlgo's running process",
    "keychain": "your keychain",
    "open": "other apps on this computer",
}
MACHINE_HINTS = {
    "autologon_password": (
        " Every app on this computer may read it: turn automatic sign-in off (Sysinternals "
        "Autologon, or remove DefaultPassword under Winlogon in the registry)."
    ),
    "machine_variable": (
        " Every app on this computer may read machine-wide variables: keep keys in your own "
        "user variables instead (System Properties, Environment Variables)."
    ),
}
SHARED_FOLDER_HINT = (
    " Windows lets every app read a folder such as Program Files: move OpenAlgo to a folder "
    "of your own."
)
IN_GIT = (
    f"{TITLE} was not started: its working folder is inside a git repository, and it would "
    "send that repository's file names and branch to Grok Build."
)
#: cursor-sdk 1.6.1 (dist/esm/679.js, ``i=4e4``) writes an MCP answer whose text
#: is over 40,000 UTF-8 bytes to a file under the agent's folder and gives the
#: model that file's local path instead, which it has no tool to read.
ANSWER_BYTES = 40_000
MODEL_ENV = "OPENALGO_GROK_BUILD_MODEL"
AUTH_METHOD = "openalgo"
BRIDGE_TOOLS_META = "openalgo/bridgeTools"
#: The SDK reads a key or a site from these; none may reach it or its sign-in.
KEY_ENV = (
    "CURSOR_API_KEY",
    "CURSOR_AUTH_TOKEN",
    "GROK_BUILD_API_KEY",
    "CURSOR_WEBSITE_URL",
    "CURSOR_BACKEND_URL",
)
_DIST_INFO = re.compile(r"cursor_sdk-(?P<version>\d+\.\d+\.\d+[0-9A-Za-z.+-]*)\.dist-info")

_WHEEL = "https://files.pythonhosted.org/packages/"
_UNPACK = ("cursor_sdk", f"cursor_sdk-{VERSION}.dist-info")
_RECORD = f"cursor_sdk-{VERSION}.dist-info/RECORD"
_NODE = "cursor_sdk/_vendor/bridge/bin/node"

# Python 3.14.11's embeddable build as python.org lists it, and the SDK's
# packages as PyPI lists them; the tree pin read from them as installed.
WINDOWS_RUNTIME = ReleaseExtras(
    folder=RUNTIME_FOLDER,
    parts=(
        ReleasePart(
            url="https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip",
            sha256="52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964",
            size=12_663_205,
        ),
        ReleasePart(
            url=_WHEEL
            + "2a/39/e50c7c3a983047577ee07d2a9e53faf5a69493943ec3f6a384bdc792deb2/"
            + "httpx-0.28.1-py3-none-any.whl",
            sha256="d909fcccc110f8c7faf814ca82a9a4d816bc5a6dbfea25d6591d6985b8ba59ad",
            size=73_517,
            into="site",
        ),
        ReleasePart(
            url=_WHEEL
            + "7e/f5/f66802a942d491edb555dd61e3a9961140fd64c90bce1eafd741609d334d/"
            + "httpcore-1.0.9-py3-none-any.whl",
            sha256="2d400746a40668fc9dec9810239072b40b4484b640a8c38fd654a024c7a1bf55",
            size=78_784,
            into="site",
        ),
        ReleasePart(
            url=_WHEEL
            + "04/4b/29cac41a4d98d144bf5f6d33995617b185d14b22401f75ca86f384e87ff1/"
            + "h11-0.16.0-py3-none-any.whl",
            sha256="63cf8bbe7522de3bf65932fda1d9c2772064ffb3dae62d55932da54b31cb6c86",
            size=37_515,
            into="site",
        ),
        ReleasePart(
            url=_WHEEL
            + "da/35/f2287558c17e29fafc8ef3daf819bb9834061cfa43bff8014f7df7f63bdc/"
            + "anyio-4.14.2-py3-none-any.whl",
            sha256="9f505dda5ac9f0c8309b5e8bd445a8c2bf7246f3ce950121e45ea15bc41d1494",
            size=125_813,
            into="site",
        ),
        ReleasePart(
            url=_WHEEL
            + "57/b0/0e52c878c53f245edd3a11020f20979b3f490f245af532c7cae3027754b5/"
            + "idna-3.19-py3-none-any.whl",
            sha256="815e7be7a7806d54abb586dc943addc79e8b2ee16915059658cbeff4b1b43bf4",
            size=68_550,
            into="site",
        ),
        ReleasePart(
            url=_WHEEL
            + "c4/51/29046e48f693c54e5b7412216d447a1d8362c9653148d98c02cdf65fa733/"
            + "certifi-2026.10.19-py3-none-any.whl",
            sha256="42d35340cc5b9ba78e818ddbff0c5b1c2b779de448a340fd1b989f5fa8670e1b",
            size=136_464,
            into="site",
        ),
    ),
    tree_sha256="3e101d9503227dfae718283abb63673131e782d2221759fe300fe75a1f68a17f",
)

# cursor-sdk 1.6.1 as PyPI lists it (uploaded 2026-12-18); each node's sha256
# read from that very wheel.
RELEASE = Release(
    version=VERSION,
    hosts=("files.pythonhosted.org", "www.python.org"),
    assets={
        "win32-x64": ReleaseAsset(
            url=_WHEEL
            + "f6/95/1097b6e3233cbfa7833186e4e10ce80e7796e941e104203ab26537f369ff/"
            + "cursor_sdk-1.6.1-py3-none-win_amd64.whl",
            sha256="954f0bd653689cad63ddb009b43fb5ed995346783e2b6ab513ac9f6cbce8198c",
            size=49_363_859,
            program=f"{_NODE}.exe",
            program_sha256="48d1892809ac34d21aed7b21b3fbf6d6a4273b34a6637215e02f2d8fcefcb38e",
            unpack=_UNPACK,
            record=_RECORD,
            record_sha256="acf2a7da1b2e2b254e3a7929c915a90020f520fbfcdf137ed0be05eaaeb955ea",
        ),
        "darwin-arm64": ReleaseAsset(
            url=_WHEEL
            + "ce/c7/88dd31295b9d7934bc29882503e5e9f97fe07165305871df7622e95d5f3a/"
            + "cursor_sdk-1.6.1-py3-none-macosx_11_0_arm64.whl",
            sha256="c9ebd5ecf2a2e4cea77cd864ba1dd8af10105a9a0f7b47988264fb34d34d3ea7",
            size=53_472_389,
            program=_NODE,
            program_sha256="83f766c7d54f39f0f8f99bf6ae4364c1db505399c2fb270155d3d975d2789c37",
            unpack=_UNPACK,
            record=_RECORD,
            record_sha256="ee77276bd28df6a962ef9a9166130180b8832924af201530258185c5600f0758",
        ),
        "darwin-x64": ReleaseAsset(
            url=_WHEEL
            + "0b/f1/51231b3f1a59d809a2394299cb7cbe1d7fd3f6b7d41d2008573f70c15878/"
            + "cursor_sdk-1.6.1-py3-none-macosx_11_0_x86_64.whl",
            sha256="aa4614647092276526d0468d06acf884e106d78369d7530445008557f9d67b1c",
            size=55_274_736,
            program=_NODE,
            program_sha256="2e7ddcf69ddc3c213d7bf1e9d01cfa979e8b2d55473968f74c3f2f8d7de987b1",
            unpack=_UNPACK,
            record=_RECORD,
            record_sha256="d9dedcb7be7a033396a2f09ae6884ab986f33ae933c54a73d2074ece17683fe1",
        ),
        "linux-x64": ReleaseAsset(
            url=_WHEEL
            + "ee/55/b40d8a98ce75839a61d7f417164c91a8f16fb88b4e13aea29c52d6615fba/"
            + "cursor_sdk-1.6.1-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
            sha256="6520ae1910c0a99649b38cd4907112189eb7b22c65011d2a2bcbac92bb7f30ea",
            size=60_918_884,
            program=_NODE,
            program_sha256="33a44002e9325102d5c6b62ded489d780fa5de598991538bc3c83187718ce48f",
            unpack=_UNPACK,
            record=_RECORD,
            record_sha256="925e72f3b16b806d59b3bf19b12749023d860c9f698085fb544c687b7816e05a",
        ),
        "linux-arm64": ReleaseAsset(
            url=_WHEEL
            + "36/c0/b035678a893c98a96d8fd08613fd472b2d2e5b95554fd3c5d6f615e6eb75/"
            + "cursor_sdk-1.6.1-py3-none-manylinux2014_aarch64.manylinux_2_17_aarch64.whl",
            sha256="b1289f106d54c911908c3d1d5f2f1039527560035c2cfd5d5c9130b222473e06",
            size=59_848_704,
            program=_NODE,
            program_sha256="b8f5804352b9aa4f85b08680b5f0f9d98b3fa1f8962ba6666b81bc9d4e1bc04d",
            unpack=_UNPACK,
            record=_RECORD,
            record_sha256="2a94a55b935782d5a52e19d8ebd44ed3393935ef8f7e2e93e4f1d0f2ddbc93d1",
        ),
    },
    extras={"win32-x64": WINDOWS_RUNTIME},
)


def sdk_folder(node: Path) -> Path:
    """The folder that holds ``cursor_sdk``, from the path of its bundled Node.js."""
    return node.parents[4]


def sdk_version(folder: Path) -> str | None:
    """The installed package's version, from its ``dist-info`` folder's name."""
    try:
        names = [entry.name for entry in folder.iterdir()]
    except OSError:
        return None
    for name in sorted(names):
        found = _DIST_INFO.fullmatch(name)
        if found is not None:
            return found.group("version")
    return None


def runtime_folder(folder: Path) -> Path:
    """The engine's own Python, with the SDK's packages in its ``site`` folder."""
    return folder / RUNTIME_FOLDER


def adapter_argv(folder: Path) -> tuple[str, ...]:
    """The turn's program: OpenAlgo's Python, isolated and writing no bytecode
    into the package, running the launcher, which runs the adapter on the SDK
    inside a boundary the OS enforces (:mod:`grok_build_box`)."""
    launcher = (sys.executable, "-I", "-B", str(BOX), "--sdk", str(folder))
    if sys.platform == "win32":
        return (*launcher, "--runtime", str(runtime_folder(folder)))
    return launcher


def unboxed_argv(folder: Path) -> tuple[str, ...]:
    """The adapter run by OpenAlgo's Python directly."""
    return (sys.executable, "-I", "-B", str(ADAPTER), "--sdk", str(folder))


def boundary_checks(source: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """What the adapter must fail to read inside its boundary: OpenAlgo's
    ``.env``, folder, database and key vault, and the user's own folder."""
    from database import agent_vault

    source = os.environ if source is None else source
    checks: list[dict[str, Any]] = [
        {"label": "env", "path": str(PROJECT_ROOT / ".env"), "folder": False},
        {"label": "openalgo", "path": str(PROJECT_ROOT), "folder": True},
        {"label": "profile", "path": str(Path.home()), "folder": True},
    ]
    for synced in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
        if source.get(synced):
            checks.append({"label": "profile", "path": source[synced], "folder": True})
    url = source.get("DATABASE_URL", "")
    found = re.match(r"sqlite:///(.+)", url)
    if found is not None:
        database = Path(found.group(1))
        database = database if database.is_absolute() else PROJECT_ROOT / database
        checks.append({"label": "database", "path": str(database), "folder": False})
    vault = agent_vault.folder_for(url or None)
    vault = vault if vault.is_absolute() else PROJECT_ROOT / vault
    checks.append({"label": "vault", "path": str(vault), "folder": True})
    return checks


def turn_refusal(argv: tuple[str, ...]) -> str | None:
    """Why a turn must not start: the package ``argv`` runs is no longer the
    pinned one, checked file by file before anything of it runs. Real threads only."""
    node = standalone.verified_program(SPEC)
    if node is None or argv != adapter_argv(sdk_folder(node)):
        return CHANGED_FILES
    return None


def sign_in_status() -> SignInStatus:
    """What the vault and the account say. Real threads only."""
    auth, account = _auth(), _account()
    try:
        held = auth.held()
    except auth.Unreadable as exc:
        return SignInStatus(None, detail=exc.sentence)
    if held is None:
        if auth.ended():
            return SignInStatus(False, {"method": "subscription"}, detail=auth.EXPIRED)
        return SignInStatus(False)
    found = account.verdict(held.key)
    who = {"method": "subscription"}
    email = found.email or held.email
    if email:
        who["email"] = email
    if found.plan == "rejected":
        return SignInStatus(False, who, detail=account.REFUSED_KEY)
    if found.plan == "required":
        return SignInStatus(False, who, detail=account.PAID_PLAN)
    if found.plan == "unknown":
        return SignInStatus(None, who, detail=account.UNREACHABLE)
    if held.renew_soon():
        return SignInStatus(True, who, detail=auth.renew_sentence(held.expires_at_ms))
    return SignInStatus(True, who)


def list_models(signed_in: bool | None) -> EngineModels:
    """The account's models. Real threads only."""
    auth, account = _auth(), _account()
    if signed_in is not True:
        return EngineModels(None, note=f"Sign in to {TITLE} to see its models.")
    try:
        held = auth.held()
    except auth.Unreadable as exc:
        return EngineModels(None, note=exc.sentence)
    if held is None:
        return EngineModels(None, note=f"Sign in to {TITLE} to see its models.")
    try:
        options = account.read_models(held.key)
    except account.AccountError as exc:
        if exc.plan_required:
            account.note(held.key, "required")
            return EngineModels(None, note=account.PAID_PLAN)
        return EngineModels(None, note=account.UNREACHABLE)
    keep_listed(SPEC, options)
    return EngineModels("cli", options, answered=True)


def probe(spec: EngineSpec, *, source: Mapping[str, str] | None = None) -> EngineState:
    """Find the installed SDK, then ask the vault and the account. Real threads only."""
    node = standalone.verified_program(spec, source)
    if node is None:
        return EngineState(spec.kind, installed=False)
    folder = sdk_folder(node)
    version = sdk_version(folder)
    status = sign_in_status()
    return EngineState(
        spec.kind,
        installed=True,
        path=str(node),
        argv=adapter_argv(folder),
        version=version,
        sign_in=status,
        update_in_place=False,
        models=list_models(status.signed_in),
    )


def launched_files(files: list[str]) -> list[str]:
    """The files a turn runs beyond the bundled Node.js among ``files``: the
    package's Python entry, its bridge's manifest and the SDK the bridge loads,
    and OpenAlgo's adapter and boundary code, so that a change to any of them
    asks for the safety Test again."""
    node = next((Path(file) for file in files if Path(file).parent.parent.name == "bridge"), None)
    if node is None:
        return []
    folder = sdk_folder(node)
    bridge = folder / "cursor_sdk" / "_vendor" / "bridge"
    return [
        str(folder / "cursor_sdk" / "__init__.py"),
        str(bridge / "manifest.json"),
        str(bridge / "node_modules" / "@cursor" / "sdk" / "dist" / "cjs" / "index.js"),
        *(str(path) for path in BOUNDARY_FILES),
    ]


class _VaultSilent(Exception):
    """The vault did not answer, so whether a key is held is unknown."""


def _vault_key() -> Any:
    """The key the vault holds, None when it holds none.

    Raises:
        grok_build_auth.Unreadable: the row is there but does not open here.
        _VaultSilent: the vault did not answer.
    """
    auth = _auth()
    try:
        return auth.held()
    except auth.Unreadable:
        raise
    except Exception as exc:
        logger.warning(f"The vault did not give the {TITLE} key for a turn: {type(exc).__name__}")
        raise _VaultSilent from exc


def _signed_out_sentence(auth: Any) -> str:
    try:
        return auth.EXPIRED if auth.ended() else auth.SIGNED_OUT
    except (auth.Unreadable, TimeoutError, SQLAlchemyError):
        return auth.SIGNED_OUT


def authenticate() -> Authentication:
    """The vault's key for this turn's ``authenticate``, read once: the key
    sent is the key the turn's stderr log hides. Real threads only."""
    auth = _auth()
    try:
        held = _vault_key()
    except auth.Unreadable as exc:
        return Authentication(refusal=(ErrorKind.SIGNED_OUT, exc.sentence))
    except _VaultSilent:
        return Authentication(refusal=(ErrorKind.INTERNAL, VAULT_SILENT))
    if held is None:
        return Authentication(refusal=(ErrorKind.SIGNED_OUT, _signed_out_sentence(auth)))
    return Authentication(
        params={"methodId": AUTH_METHOD, "_meta": {"apiKey": held.key}}, secrets=(held.key,)
    )


def turn_env(
    _env: Mapping[str, str], _bridge: str | None, _web: bool, model: str | None
) -> dict[str, str]:
    values = {MODEL_ENV: model} if model else {}
    values[CHECKS_ENV] = json.dumps(boundary_checks())
    return values


def refused_here() -> str | None:
    """Why this machine cannot hold the boundary every sign-in and turn runs in:
    Linux without Landlock ABI 4, or macOS without ``sandbox-exec``."""
    if sys.platform == "linux":
        from services.agent.engines import linux_box

        abi = linux_box.landlock_abi()
        if abi < linux_box.MIN_ABI:
            return boundary_sentence("kernel" if abi else "landlock")
    if sys.platform == "darwin":
        from services.agent.engines import mac_box
        from services.agent.engines.acp import grok_build_box_posix

        if not grok_build_box_posix.MAC_READY:
            return boundary_sentence("mac")
        if mac_box.sandbox_exec() is None:
            return boundary_sentence("sandbox")
    return None


def boundary_sentence(check: object) -> str:
    """Why the boundary refused a turn, from the label the launcher or adapter sent."""
    if check == "git":
        return IN_GIT
    if check == "landlock" and in_docker():
        check = "landlock_docker"
    if check in UNCONFINABLE:
        return UNCONFINABLE[str(check)].format(release=platform.release()) + OTHERS_WORK
    what = READABLE.get(str(check))
    if what is None:
        return BOUNDARY_FAILED
    shared = sys.platform == "win32" and check in ("env", "database", "vault", "openalgo")
    hint = SHARED_FOLDER_HINT if shared else MACHINE_HINTS.get(str(check), "")
    return (
        f"{TITLE} was not started: inside its boundary it could still read {what}, and "
        f"OpenAlgo runs it only where it cannot.{hint}"
    )


def _note_plan(plan: str) -> None:
    """What a turn learned of the sealed key's account, held as its answer."""
    auth = _auth()
    try:
        held = _vault_key()
    except (auth.Unreadable, _VaultSilent):
        return
    if held is not None:
        _account().note(held.key, plan)


def error_sentence(error: Mapping[str, Any], _model: str | None) -> tuple[str, str] | None:
    account = _account()
    data = error.get("data")
    said = data.get("grokBuild") if isinstance(data, dict) else None
    code = data.get("code") if isinstance(data, dict) else None
    if said == "plan" or account.refuses_plan(code):
        _note_plan("required")
        return ErrorKind.CONFIG, account.PAID_PLAN
    if said == "auth":
        _note_plan("rejected")
        return ErrorKind.SIGNED_OUT, account.REFUSED_KEY
    if said == "limit":
        return (
            ErrorKind.LIMIT,
            f"{ACCOUNT} says this account's usage limit has been reached. Wait for it to reset, "
            "then try again.",
        )
    if said == "boundary":
        return ErrorKind.CONFIG, boundary_sentence(
            data.get("check") if isinstance(data, dict) else None
        )
    if said == "network":
        return ErrorKind.PROVIDER, f"{TITLE} could not reach {ACCOUNT}. Try again."
    if said == "lookup":
        return ErrorKind.CONFIG, LOOKUP_FAILED
    return None


def _box() -> Any:
    from services.agent.engines.acp import grok_build_box

    return grok_build_box


def _remove(folder: Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)


def _forget_folder(folder: Path) -> bool:
    """Delete one of this install's folders, its home, and on Windows its app
    container first; False when Windows would not delete the container."""
    if sys.platform == "win32" and not _box().forget_folder(folder):
        logger.warning("Could not delete a Grok Build container")
        return False
    for path in (folder, folder.with_name(f"h-{folder.name}")):
        _remove(path)
    procs.forget_owned(SPEC, folder)
    return True


def forget_conversation(conversation_id: int | str) -> None:
    """Delete a deleted chat's or a safety Test's working folder and home, and
    on Windows its app container first."""
    try:
        folder = procs.engine_conversation_dir(SPEC, conversation_id)
    except (OSError, procs.ScratchRootError):
        return
    _forget_folder(folder)


def forget_stale() -> None:
    """Delete the app containers of this install's folders that are gone. Windows only."""
    if sys.platform != "win32":
        return
    try:
        names = {folder.name for folder in procs.owned_folders(SPEC)}
    except (OSError, procs.ScratchRootError):
        return
    _box().sweep(procs.scratch_root_path(), names)


def forget_everything() -> None:
    """Delete this install's chat and sign-in folders, homes and containers."""
    try:
        folders = procs.owned_folders(SPEC)
    except (OSError, procs.ScratchRootError):
        return
    for folder in folders:
        _forget_folder(folder)


def shared() -> bool:
    """Whether another install under this account has folders of this engine,
    so its program stays; a ledger that cannot be read counts as one."""
    try:
        return procs.others_own(SPEC)
    except (OSError, procs.ScratchRootError):
        return True


SPEC = EngineSpec(
    kind=KIND,
    title=TITLE,
    protocol="acp",
    cli_names=(),
    known_folders={},
    version_pattern=re.compile(r"^(?P<version>\d+\.\d+\.\d+[0-9A-Za-z.+-]*)$"),
    min_version=VERSION,
    install=Install(
        steps={
            "posix": InstallStep(method="pip", text=f"OpenAlgo installs cursor-sdk {VERSION}"),
            "win32": InstallStep(method="pip", text=f"OpenAlgo installs cursor-sdk {VERSION}"),
        },
        docs_url="https://cursor.com/docs/sdk/python",
        refused_here=refused_here,
        leftovers=Leftovers(forget_conversation, forget_stale, forget_everything, shared),
    ),
    sign_in=SignIn(
        kind="browser",
        terminal_args=(),
        account_label=ACCOUNT,
        link=LinkRule(
            hosts=("cursor.com",),
            paths=("/loginDeepControl",),
            query_keys=("challenge", "uuid", "mode", "redirectTarget"),
        ),
        browser=_BrowserSignIn(),
    ),
    status=None,
    keep_out_env=KEY_ENV,
    models=ModelList(),
    launch=AcpLaunch(
        args=(),
        turn_env=turn_env,
        error_sentence=error_sentence,
        authenticate=authenticate,
        lists_tools_in_run=True,
        bridge_tools_meta=BRIDGE_TOOLS_META,
        answers_under_bridge_name=True,
        bridge_url_env=BRIDGE_URL_ENV,
    ),
    bridge_mount="acp_http",
    confinement=Confinement(
        lever=(
            "Grok Build SDK local agent offered MCP tool listing and calls only (MCP "
            "resources and MCP sign-in disallowed), OpenAlgo's bridge its one MCP server, no "
            "settings layer from disk, every tool approval but a call of one of the bridge's "
            "own tools refused and the run ended; the key only in ACP authenticate"
        ),
        confinable=True,
        vendor_internal_tools=MODEL_TOOLS,
        bridge_listed_only=LISTED_ONLY,
        calls_announced=True,
        answer_bytes=ANSWER_BYTES,
        connections_per_chat=8,
    ),
    memory_cap_mb=4096,
    private_home=True,
    private_home_kept=True,
    private_home_per_instance=True,
    hooks={
        "probe": probe,
        "launched_files": launched_files,
        "models": list_models,
        "turn_refusal": turn_refusal,
    },
    release=RELEASE,
)
