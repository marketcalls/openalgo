"""Offline stand-in for ``$SHELL -l -i -c '<script>'``, for the login-shell PATH probe.

``mode`` knob in ``$HOME/.oa-fake/shell.json``:

- ``ok`` (default): prints the marker around the ``path`` knob, exit 0
- ``noisy``: rc-file noise before and after the marker, exit 0
- ``fail``: prints the marker, then exits 1
- ``hang``: never answers
"""

from __future__ import annotations

import sys

import _fake_common as fake

DEFAULT_PATH = "/opt/fake-login/bin:/usr/bin:relative/bin"


def main(argv: list[str]) -> int:
    fake.record("shell", argv)
    settings = fake.knobs("shell")
    mode = settings.get("mode", "ok")
    if mode == "hang":
        fake.hang()
    marker = f"__OA_PATH__{settings.get('path', DEFAULT_PATH)}__OA_END__"
    if mode == "noisy":
        fake.out("Welcome back!\nnvm: using node v22\n" + marker + "\nbye\n")
        return 0
    fake.out(marker)
    return 1 if mode == "fail" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
