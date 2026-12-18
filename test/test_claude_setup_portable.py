import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = [ROOT / "scripts" / "check.sh", ROOT / ".claude" / "hooks" / "on-stop.sh"]

# macOS ships bash 3.2; these need bash 4 or later.
BASH_4_ONLY = {
    "mapfile": re.compile(r"\bmapfile\b"),
    "readarray": re.compile(r"\breadarray\b"),
    "associative array": re.compile(r"\b(declare|local|typeset)\s+-[a-zA-Z]*A"),
    "case conversion": re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*(,,|\^\^|,|\^)\}"),
    "coproc": re.compile(r"\bcoproc\b"),
    "|& pipe": re.compile(r"\|&"),
    "&>> redirect": re.compile(r"&>>"),
}


def code_lines(path: Path) -> list[tuple[int, str]]:
    return [
        (number, line)
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if not line.lstrip().startswith("#")
    ]


def test_the_check_scripts_run_on_the_bash_macos_ships():
    found = [
        f"{path.relative_to(ROOT)}:{number}: {name}"
        for path in SCRIPTS
        for number, line in code_lines(path)
        for name, pattern in BASH_4_ONLY.items()
        if pattern.search(line)
    ]
    assert found == []


def test_every_hook_is_one_command_line():
    # A hook given as "command": "bash" plus "args" is started by looking bash
    # up on the Windows PATH, where C:\Windows\System32\bash.exe (the WSL
    # launcher) comes before Git Bash, so the hook never runs. A command line
    # runs in Git Bash, as Claude Code requires on Windows.
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    hooks = [
        hook
        for groups in settings.get("hooks", {}).values()
        for group in groups
        for hook in group["hooks"]
    ]
    assert hooks
    for hook in hooks:
        assert "args" not in hook, hook
        assert hook["command"].startswith("bash "), hook


def test_claude_md_never_tells_claude_to_run_a_denied_restore():
    claude_md = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    line = next(text for text in claude_md.splitlines() if "git checkout -- frontend/dist" in text)
    assert "ask the person" in line
