"""Another program installed under an engine's name: it answers ``--version`` as curl."""

from __future__ import annotations

import sys

import _fake_common as fake


def main(argv: list[str]) -> int:
    fake.record("wrong", argv)
    if argv == ["--version"]:
        fake.out("curl 8.4.0 (x86_64-pc-linux-gnu) libcurl/8.4.0 OpenSSL/3.0.13\n")
        return 0
    return fake.unsupported()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
