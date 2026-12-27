"""Line-feed copies of LiteLLM's bundled tiktoken encodings.

LiteLLM 1.112.2's Windows wheel ships ``litellm_core_utils/tokenizers`` with
CRLF line endings. tiktoken 0.14 checks each encoding's SHA-256 against the LF
original, deletes the bundled file on the mismatch and downloads it from
openaipublic.blob.core.windows.net. A ChatGPT plan turn loads cl100k_base on its
first call, so on Windows that turn needed the download and failed without it.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from types import ModuleType

from utils.logging import get_logger

logger = get_logger(__name__)

ENV_VAR = "CUSTOM_TIKTOKEN_CACHE_DIR"
CACHE_DIR = Path(__file__).resolve().parents[2] / "tmp" / "tiktoken"

_ENCODING_NAME = re.compile(r"[0-9a-f]{40}")
_SAMPLE_BYTES = 1 << 16


def _encodings(folder: Path) -> list[Path]:
    return [p for p in folder.iterdir() if p.is_file() and _ENCODING_NAME.fullmatch(p.name)]


def _has_crlf(path: Path) -> bool:
    with path.open("rb") as handle:
        return b"\r\n" in handle.read(_SAMPLE_BYTES)


def use_line_feed_copies(bundled: Path, target: Path) -> bool:
    """Point LiteLLM's tiktoken cache at LF copies when the bundle is CRLF.

    LiteLLM's ``default_encoding`` module reads ``CUSTOM_TIKTOKEN_CACHE_DIR``
    once, when it is first imported, which is the first time it counts tokens.

    Args:
        bundled: LiteLLM's ``litellm_core_utils/tokenizers`` folder.
        target: Where the copies go; created when needed.

    Returns:
        True when the cache now points at ``target``. False when the bundle is
        already LF, or the operator chose the cache folder.

    Raises:
        OSError: When a copy cannot be written.
    """
    if os.environ.get(ENV_VAR) or not bundled.is_dir():
        return False
    files = _encodings(bundled)
    if not any(_has_crlf(path) for path in files):
        return False
    target.mkdir(parents=True, exist_ok=True)
    for path in files:
        copy = target / path.name
        if copy.exists():
            continue
        temporary = copy.with_name(f"{copy.name}.{os.getpid()}.tmp")
        temporary.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
        os.replace(temporary, copy)
    os.environ[ENV_VAR] = str(target)
    return True


def install(litellm: ModuleType) -> None:
    """Use the copies for this process when LiteLLM's bundle needs them. Never raises.

    Args:
        litellm: The imported ``litellm`` package.
    """
    location = getattr(litellm, "__file__", None)
    if not isinstance(location, str):
        return
    try:
        use_line_feed_copies(Path(location).parent / "litellm_core_utils" / "tokenizers", CACHE_DIR)
    except OSError:
        logger.exception("Could not copy LiteLLM's tokenizers; tiktoken will download them")
