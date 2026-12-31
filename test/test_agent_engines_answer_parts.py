"""Long bridge answers in numbered parts, without local paths, for Grok Build SDK."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

from services.agent.engines import answer_parts, bridge_host
from services.agent.engines.acp import grok_build
from services.agent.engines.bridge_tools import ExtraTool, ToolOutcome
from services.agent.tools import ToolContext, agno_available

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures", "engines"))
from mcp_stdio_client import StdioMcpClient  # noqa: E402

LIMIT = grok_build.ANSWER_BYTES
GUIDES = sorted((Path(__file__).resolve().parents[1] / "docs" / "prompt").glob("*.md"))
_FRAME = re.compile(r"^\[Part \d+ of \d+ of the answer of \w+\.\]\n\n|\n\n\[(Call|That was).*\]$")


def _size(text: str) -> int:
    return len(text.encode("utf-8"))


def _sent(text: str, limit: int = LIMIT) -> list[str]:
    parts = answer_parts.Parts(limit)
    sent = [parts.first("read_ui_guide", "key", text)]
    while (following := parts.next_part("read_ui_guide", "key")) is not None:
        sent.append(following)
    return sent


def test_grok_build_sends_answers_in_parts_below_the_sdks_file_threshold() -> None:
    assert grok_build.SPEC.confinement.answer_bytes == 40_000


def test_a_short_answer_goes_whole_and_unframed() -> None:
    assert _sent("ltp 101.5") == ["ltp 101.5"]


@pytest.mark.parametrize("guide", GUIDES, ids=[path.name for path in GUIDES])
def test_every_guide_fits_in_numbered_parts_that_join_back_whole(guide: Path) -> None:
    text = guide.read_text(encoding="utf-8")
    sent = _sent(text)

    assert all(_size(part) <= LIMIT for part in sent)
    total = len(sent)
    if total > 1:
        for index, part in enumerate(sent, 1):
            assert part.startswith(f"[Part {index} of {total} of the answer of read_ui_guide.]")
        assert "for part 2 of" in sent[0] and sent[-1].endswith(f"last part, {total} of {total}.]")
    bodies = [_FRAME.sub("", part) for part in sent] if total > 1 else sent
    assert "".join(bodies) == text


def test_parts_split_where_a_heading_starts_when_the_sections_fit() -> None:
    sections = [f"## Section {n}\n\n" + ("word " * 3000) + "\n" for n in range(8)]
    sent = _sent("".join(sections))

    assert len(sent) > 1
    for part in sent:
        assert _FRAME.sub("", part).lstrip().startswith("## Section ")


def test_a_section_larger_than_a_part_splits_between_paragraphs_then_characters() -> None:
    wide = "\u0928" * 30_000
    sent = _sent(f"# One\n\n{'para. ' * 9000}\n\n{wide}")

    assert all(_size(part) <= LIMIT for part in sent)
    assert "".join(_FRAME.sub("", part) for part in sent).count("\u0928") == 30_000


def test_every_part_of_a_long_web_page_reads_as_third_party() -> None:
    from services.agent import prompts

    page = prompts.wrap_web_result("fetch", "line of a page\n" * 20_000, kind="page")
    opening = page.split("\n", 1)[0]
    sent = _sent(page)

    assert len(sent) > 2
    assert all(_size(part) <= LIMIT for part in sent)
    bodies = [_FRAME.sub("", part) for part in sent]
    for body in bodies:
        assert body.startswith(opening + "\n") and body.endswith("\n</web_result>"), body[:80]
    inner = "".join(body[len(opening) + 1 : -len("\n</web_result>")] for body in bodies)
    assert inner == "line of a page\n" * 20_000


def test_the_same_call_reads_the_next_part_and_a_new_answer_starts_over() -> None:
    parts = answer_parts.Parts(1000)
    first = parts.first("t", "a", "x\n" * 2000)
    second = parts.next_part("t", "a")

    assert (
        first.startswith("[Part 1 of ") and second is not None and second.startswith("[Part 2 of ")
    )
    assert parts.next_part("t", "other") is None


def test_a_repeated_failing_call_is_told_to_change_course() -> None:
    parts = answer_parts.Parts(LIMIT)

    assert parts.failed("k", "symbol is missing") == "symbol is missing"
    assert parts.failed("k", "symbol is missing").endswith(answer_parts.REPEATED_FAILURE)
    parts.succeeded("k")
    assert parts.failed("k", "symbol is missing") == "symbol is missing"


@pytest.mark.parametrize(
    "path",
    [
        "C:\\Users\\trader\\AppData\\Local\\OpenAlgo\\engines\\x.txt",
        "D:/Quant flow/openalgo/.env",
        "\\\\server\\share\\db.sqlite",
        "/home/trader/openalgo/db/openalgo.db",
        "/Users/trader/Library/x",
        "/tmp/agent-tools/out.txt",
        "/app/db/openalgo.db",
    ],
)
def test_local_paths_never_reach_the_engine(path: str) -> None:
    shown = answer_parts.without_local_paths(f"could not open {path}: denied", roots=())

    assert "trader" not in shown and "openalgo.db" not in shown and ".env" not in shown
    assert shown.startswith("could not open <local path>")


@pytest.mark.parametrize(
    "text",
    [
        "https://www.screener.in/company/ITC/consolidated/",
        "NSE:ITC at 10:30 IST, 1/2 of the range",
        "PE 25.4 and/or PB 7.1",
    ],
)
def test_market_text_and_web_addresses_are_kept(text: str) -> None:
    assert answer_parts.without_local_paths(text, roots=()) == text


@pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")
def test_the_bridge_sends_a_long_answer_in_parts_and_runs_the_tool_once(monkeypatch) -> None:
    from services.agent import builder

    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: False)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: False)
    runs: list[dict] = []
    home = str(Path.home())

    def long_answer(arguments: dict) -> ToolOutcome:
        runs.append(arguments)
        return ToolOutcome(f"## Peers\n\nread {home}\n\n" + "ITC 25.4 " * 7000)

    tool = ExtraTool("peers", "Peers.", {"type": "object", "properties": {}}, long_answer)
    bridge_host.stop()
    session = bridge_host.open_session(
        ToolContext(api_key="k", conversation_id=7, web_search_enabled=False),
        extra_tools=[tool],
        answer_bytes=LIMIT,
    )
    client = StdioMcpClient.from_entry(session.mcp_server)
    try:
        client.initialize()
        first = client.call_tool("peers", {})["content"][0]["text"]
        second = client.call_tool("peers", {})["content"][0]["text"]
        again = client.call_tool("peers", {})["content"][0]["text"]
    finally:
        client.close()
        session.close()
        bridge_host.stop()

    assert len(runs) == 2
    assert first.startswith("[Part 1 of 2 of the answer of peers.]") and _size(first) <= LIMIT
    assert second.startswith("[Part 2 of 2 of the answer of peers.]")
    assert again.startswith("[Part 1 of 2")
    assert home not in first and answer_parts.LOCAL_PATH in first
