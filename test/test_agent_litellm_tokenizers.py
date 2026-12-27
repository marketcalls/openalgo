"""LiteLLM's bundled tiktoken encodings load without a download on every platform."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import os
import shutil
from pathlib import Path
from types import ModuleType

import pytest

from services.agent import litellm_tokenizers

CL100K = "9b5ad71b2ce5302211f9c61530b329a4922fc6a4"
O200K = "fb374d419588a4632f3f557e76b4b70aebbca790"
#: The cache folder this test run's LiteLLM reads, as test/conftest.py left it.
RUN_CACHE = os.environ.get(litellm_tokenizers.ENV_VAR)


@pytest.fixture(autouse=True)
def _no_operator_choice(monkeypatch):
    # setenv first so the teardown restores the variable the code under test sets.
    monkeypatch.setenv(litellm_tokenizers.ENV_VAR, "")
    monkeypatch.delenv(litellm_tokenizers.ENV_VAR)


def _bundle(folder: Path, newline: bytes) -> Path:
    folder.mkdir()
    for name in (CL100K, O200K):
        (folder / name).write_bytes(newline.join([b"IQ== 0", b"Ig== 1", b""]))
    (folder / "anthropic_tokenizer.json").write_bytes(b"{}\r\n")
    return folder


def test_a_crlf_bundle_is_read_from_line_feed_copies(tmp_path, monkeypatch):
    bundled = _bundle(tmp_path / "bundled", b"\r\n")
    target = tmp_path / "cache"

    assert litellm_tokenizers.use_line_feed_copies(bundled, target)

    assert sorted(p.name for p in target.iterdir()) == sorted([CL100K, O200K])
    assert (target / CL100K).read_bytes() == b"IQ== 0\nIg== 1\n"
    assert (bundled / CL100K).read_bytes() == b"IQ== 0\r\nIg== 1\r\n"
    assert litellm_tokenizers.os.environ[litellm_tokenizers.ENV_VAR] == str(target)


def test_a_line_feed_bundle_is_used_as_it_is(tmp_path):
    bundled = _bundle(tmp_path / "bundled", b"\n")
    target = tmp_path / "cache"

    assert not litellm_tokenizers.use_line_feed_copies(bundled, target)

    assert not target.exists()
    assert litellm_tokenizers.ENV_VAR not in litellm_tokenizers.os.environ


def test_the_operators_cache_folder_is_kept(tmp_path, monkeypatch):
    bundled = _bundle(tmp_path / "bundled", b"\r\n")
    monkeypatch.setenv(litellm_tokenizers.ENV_VAR, str(tmp_path / "theirs"))

    assert not litellm_tokenizers.use_line_feed_copies(bundled, tmp_path / "cache")

    assert litellm_tokenizers.os.environ[litellm_tokenizers.ENV_VAR] == str(tmp_path / "theirs")


def test_a_copy_already_made_is_not_rewritten(tmp_path):
    bundled = _bundle(tmp_path / "bundled", b"\r\n")
    target = tmp_path / "cache"
    target.mkdir()
    (target / CL100K).write_bytes(b"kept\n")

    assert litellm_tokenizers.use_line_feed_copies(bundled, target)

    assert (target / CL100K).read_bytes() == b"kept\n"
    assert (target / O200K).read_bytes() == b"IQ== 0\nIg== 1\n"


def test_a_copy_that_cannot_be_written_leaves_litellm_working(tmp_path, monkeypatch, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("")
    monkeypatch.setattr(litellm_tokenizers, "CACHE_DIR", blocker / "cache")
    package = tmp_path / "litellm"
    tokenizers = package / "litellm_core_utils" / "tokenizers"
    tokenizers.parent.mkdir(parents=True)
    _bundle(tokenizers, b"\r\n")
    fake = ModuleType("litellm")
    fake.__file__ = str(package / "__init__.py")

    litellm_tokenizers.install(fake)

    assert litellm_tokenizers.ENV_VAR not in litellm_tokenizers.os.environ
    assert "Could not copy LiteLLM's tokenizers" in caplog.text


def test_the_installed_bundle_matches_what_tiktoken_expects(tmp_path):
    """The shipped cl100k_base, read with LF endings, is the file tiktoken checks for."""
    openai_public = importlib.import_module("tiktoken_ext.openai_public")
    litellm = importlib.import_module("litellm")
    bundled = Path(str(litellm.__file__)).parent / "litellm_core_utils" / "tokenizers"
    if not (bundled / CL100K).exists():
        pytest.skip("this install no longer has the bundled cl100k_base")

    litellm_tokenizers.use_line_feed_copies(bundled, tmp_path)
    folder = tmp_path if (tmp_path / CL100K).exists() else bundled

    digest = hashlib.sha256((folder / CL100K).read_bytes()).hexdigest()
    assert digest in Path(str(openai_public.__file__)).read_text(encoding="utf-8")


@pytest.mark.usefixtures("offline")
@pytest.mark.parametrize("name", ["p50k_base", "cl100k_base", "o200k_base"])
def test_a_test_run_reads_each_bundled_encoding_without_the_network(name, tmp_path, monkeypatch):
    openai_public = importlib.import_module("tiktoken_ext.openai_public")
    spec = importlib.util.find_spec("litellm")
    assert spec is not None and spec.submodule_search_locations
    bundled = Path(spec.submodule_search_locations[0]) / "litellm_core_utils" / "tokenizers"
    source = Path(RUN_CACHE) if RUN_CACHE else bundled
    # tiktoken 0.14 deletes a cached file that fails its hash check, so it reads a copy.
    cache = tmp_path / "cache"
    cache.mkdir()
    for path in source.iterdir():
        if len(path.name) == len(CL100K):
            shutil.copy2(path, cache / path.name)
    monkeypatch.setenv("TIKTOKEN_CACHE_DIR", str(cache))

    assert getattr(openai_public, name)()["mergeable_ranks"]
