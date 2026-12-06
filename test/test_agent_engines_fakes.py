"""The offline CLI fakes' own logs, which the engine tests read back."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from agent_engines_harness import FIXTURES

WRITERS = 6
LINES = 150

APPEND = """
import sys
sys.path.insert(0, sys.argv[1])
import _fake_common as fake
for n in range(int(sys.argv[4])):
    fake.append_line(sys.argv[2], {"writer": sys.argv[3], "n": n, "pad": "x" * (50 + n % 200)})
"""


def test_fakes_appending_to_one_log_at_once_leave_every_line_whole(tmp_path: Path) -> None:
    log = tmp_path / "calls.jsonl"
    writers = [
        subprocess.Popen(
            [sys.executable, "-c", APPEND, str(FIXTURES), str(log), str(writer), str(LINES)]
        )
        for writer in range(WRITERS)
    ]

    assert [writer.wait(timeout=120) for writer in writers] == [0] * WRITERS
    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert sorted((line["writer"], line["n"]) for line in lines) == sorted(
        (str(writer), n) for writer in range(WRITERS) for n in range(LINES)
    )
