"""The offline CLI fakes' own logs, which the engine tests read back."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from agent_engines_harness import FIXTURES, finished_lines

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


FETCH = """
import sys
sys.path.insert(0, sys.argv[1])
import fake_claude
print(fake_claude.fetch_through_proxy(sys.argv[2]))
"""


def test_the_claude_fake_fetches_an_https_page_over_tls_inside_the_tunnel() -> None:
    proxy = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    proxy.bind(("127.0.0.1", 0))
    proxy.listen(1)
    seen: dict[str, bytes] = {}

    def tunnel() -> None:
        conn, _ = proxy.accept()
        with conn:
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                head += chunk
            seen["connect"] = head
            conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            seen["tunnel"] = conn.recv(5)

    server = threading.Thread(target=tunnel, daemon=True)
    server.start()
    env = {k: v for k, v in os.environ.items() if k.lower() not in {"https_proxy", "no_proxy"}}
    env["HTTPS_PROXY"] = f"http://127.0.0.1:{proxy.getsockname()[1]}"

    subprocess.run(
        [sys.executable, "-c", FETCH, str(FIXTURES), "https://example.invalid/page"],
        env=env,
        capture_output=True,
        timeout=60,
    )
    server.join(timeout=30)
    proxy.close()

    assert seen["connect"].startswith(b"CONNECT example.invalid:443 ")
    # 0x16 opens a TLS handshake record; a plaintext request would start "GET ".
    assert seen["tunnel"][:1] == b"\x16"


def test_a_line_still_being_written_waits_and_a_finished_broken_one_raises(tmp_path: Path) -> None:
    log = tmp_path / "turns.jsonl"
    assert finished_lines(log) == []
    whole = json.dumps({"n": 1, "text": "\u20ac" * 3000}, ensure_ascii=False).encode() + b"\n"
    log.write_bytes(whole[:4093])
    assert finished_lines(log) == []
    log.write_bytes(whole + b'{"n": 2, "text": "\xe2\x82')
    assert finished_lines(log) == [{"n": 1, "text": "\u20ac" * 3000}]
    log.write_bytes(whole + b'{"n": 2}\n')
    assert [line["n"] for line in finished_lines(log)] == [1, 2]
    log.write_bytes(whole + b'{"n": 3\n')
    with pytest.raises(json.JSONDecodeError):
        finished_lines(log)
