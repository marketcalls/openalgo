---
name: version-bump
description: Bump a version in the OpenAlgo repo. Use when releasing a new OpenAlgo platform version, or when updating the pinned openalgo Python SDK or openscript engine dependency; it also points to the procedures for the openalgo-charts and openalgo-script frontend pins. The platform and SDK versions are independent numbers that live in different files and are frequently confused.
---

# Version bumping

There are **two independent versions** in this repo that people mean by "bump the version". Identify which one is being asked for before editing anything.

| Ask | Version | Source of truth |
| --- | --- | --- |
| "Release OpenAlgo 2.0.2", "bump the platform version" | Platform | `utils/version.py` |
| "Update the SDK", "new openalgo on PyPI", "bump openalgo to 1.0.50" | SDK pin | dependency lists |

They are unrelated and never move together. If the request is ambiguous, ask.

Three more pinned versions have their own procedures:

| Ask | Version | Where the procedure is |
| --- | --- | --- |
| "Bump the charts", "new openalgo-charts" | `openalgo-charts` in `frontend/package.json` | section 3 below (the `chart-indicator-skill` CI job fails on a stale skill) |
| "Bump the OpenScript compiler", "new openalgo-script" | `openalgo-script` in `frontend/package.json` | section 4 below (the `openscript-skill` CI job fails on a stale skill) |
| "Bump openscript", "new OpenScript engine" | the Python `openscript==X.Y.Z` pin | the same three files as the SDK: section 2's steps 1 to 4 and 7, with `openscript` in place of `openalgo`. It runs the programs the `openalgo-script` compiler builds, so read both changelogs when either moves |

## 1. Platform version (e.g. `2.0.1.0`)

OpenAlgo itself. Touches **two files** plus the lockfile. **Never** touch `requirements.txt` or `requirements-nginx.txt` for a platform bump - the platform version does not appear there.

1. `utils/version.py` - `VERSION = "x.y.z.w"` (runtime source of truth, read by `get_version()`)
2. `pyproject.toml` - `version = "x.y.z.w"` (line 4, package metadata)
3. `uv sync` to regenerate `uv.lock`

```bash
# Example: 2.0.1.0 -> 2.0.1.1
# 1. Edit utils/version.py      -> VERSION = "2.0.1.1"
# 2. Edit pyproject.toml line 4 -> version = "2.0.1.1"
uv sync

# Verify
uv run python -c "from utils.version import get_version; print(get_version())"
# -> 2.0.1.1
```

Both files must agree. `utils/version.py` is what the running app reports (`get_version()`); `pyproject.toml` and `uv.lock` carry the package metadata. No CI step reads either: the Docker image is tagged `latest` and with the commit SHA, never with the platform version.

The platform version surfaces in the UI footer / about page (via `get_version()`) and API responses carrying version metadata.

### Release notes are part of the bump, not a follow-up

A platform bump is only half a release. Every recent release commit also adds a
notes file and a changelog stanza, is titled
`chore(release): bump platform to <x.y.z.w> and add its release notes and changelog stanza`,
and touches five paths:

```
utils/version.py
pyproject.toml
uv.lock
docs/releases/version-<x.y.z.w>-released.md   <- the user-facing half
docs/CHANGELOG.md                              <- the Unreleased section becomes the stanza
```

Create `docs/releases/version-<x.y.z.w>-released.md` following the existing
files in that directory. The established structure:

1. `# Version <x.y.z.w> Released` and `**Date: <Nth Month Year>**`
2. A one-paragraph bold summary naming the release theme
3. A prose overview stating the commit count since the previous tag and what
   changed at a system level
4. `**Highlights**` - a bullet per significant change, **each citing its commit
   SHA** (and issue number where one exists), e.g.
   `**HDFC Sky broker integration (`cb4ec7d56` + 9 follow-up fixes)** - ...`
5. `**Dependencies**` - what moved, or an explicit "no dependencies changed"
6. `**Contributors**` - see below. Never optional.
7. `**Links**` - repository, docs, PyPI, Discord, YouTube, issue tracker

There are no version tags (releases carry descriptive tags, see the end of this
page), so count from the previous release commit, the last one that set
`VERSION` in `utils/version.py`:

```bash
PREV=$(git log -n1 --format=%h -S 'VERSION = "<previous>"' -- utils/version.py)
git log --oneline $PREV..HEAD | wc -l        # commit count for the summary
git log --oneline $PREV..HEAD                # source material for highlights
```

The previous release's descriptive tag (`gh release list -L 1`) marks the same
point when the release was published from that commit.

### Always credit every contributor

**Every release credits everyone who contributed to it, with no exceptions.**
Contributors go in **all three** places, not just one:

1. the release notes file, as a `**Contributors**` section
2. the `docs/CHANGELOG.md` stanza, as a `### Contributors` section
3. the GitHub release body

Format is one bullet per person: `**@handle (Real Name)** - what they did, with
PR or issue numbers.` Use the real name only where the commit or profile gives
one; `**@handle**` alone is correct otherwise. Order by volume of work, with the
maintainer first. Do not silently fold a contributor's work into someone else's
bullet, and do not omit a docs-only or test-only contribution.

Collect the list from git rather than from memory:

```bash
git log --format='%an <%ae>' $PREV..HEAD | sort | uniq -c | sort -rn
git log --format='%b' $PREV..HEAD | grep -i '^Co-authored-by:' | sort -u
git log --format='%h|%an|%s' $PREV..HEAD | grep -vE 'github-actions'
```

Author names are not GitHub handles, and the credit needs the handle. Resolve
each one:

```bash
gh pr view <PR> --json author -q .author.login       # commits merged via a PR
gh api repos/marketcalls/openalgo/commits/<sha> -q .author.login   # direct pushes
```

Exclude `github-actions[bot]` (the `auto-build frontend dist` commits) and the
`Co-authored-by: Claude ...` trailers.

### `docs/CHANGELOG.md` gets a stanza per release

Changes land under `## [Unreleased]` at the top of `docs/CHANGELOG.md` as they
merge. A release turns that section into its stanza (as the 2.0.3.6 release
did): rename the heading to `## [x.y.z.w] - YYYY-MM-DD` and reshape its entries
into the form the existing stanzas use: a `### <Theme> Release` heading, the
commit count and a link to the full notes, then `### Highlights`, the grouped
fix sections that fit this release, `### Dependencies` and `### Contributors`.
Never add the stanza above `[Unreleased]`: that leaves the release's entries
under the wrong heading. Only when there is no `[Unreleased]` section does the
new stanza go on top, above the previous release. The stanza is a summary; the
release notes file is where the detail lives.

### Order of work

1. `utils/version.py` and `pyproject.toml`
2. `uv sync`
3. Collect the commit range and resolve every contributor's GitHub handle
4. Write `docs/releases/version-<x.y.z.w>-released.md`
5. Turn `## [Unreleased]` in `docs/CHANGELOG.md` into the release's stanza
6. Verify: `uv run python -c "from utils.version import get_version; print(get_version())"`
7. Commit all five paths together - a version bump without its notes leaves the release undocumented, and the notes are what users actually read.
8. If the user asked for a release: tag, push, and create the GitHub release with the contributors section included.

## 2. OpenAlgo Python SDK pin (e.g. `openalgo==1.0.49`)

A **separate** client library published on PyPI (https://pypi.org/project/openalgo/) that the platform consumes internally. It has its own release cycle. Touches the dependency lists, **not** `utils/version.py`.

1. `pyproject.toml` - the `openalgo==X.Y.Z` entry in the `dependencies` list
2. `requirements.txt` - the `openalgo==X.Y.Z` line
3. `requirements-nginx.txt` - the `openalgo==X.Y.Z` line
4. `uv sync` to regenerate `uv.lock`
5. `docs/prompt/openalgo python sdk.md` - the sentence naming the pinned version
6. `services/agent/indicators/registry.py` - the pinned build its docstrings
   name. It also asserts at import that its table matches `dir(ta)`, so a new
   `ta` name breaks the agent's indicator and chart toolkits until the registry
   gains the entry. Compare `dir(ta)` between the old and the new SDK; if the
   names changed, add the entries, update the count wherever it is written
   (grep for it), and run `test/test_agent_viz_tool_arguments.py` and
   `test/test_agent_chart_surface.py`.
7. Add or update the SDK entry under `## [Unreleased]` in `docs/CHANGELOG.md`:
   what changed for a user and what breaks. Nothing is published without its
   changelog entry, a dependency bump included.

The three dependency lists must be updated together. Missing one means a deploy path installs a different SDK version than the others - `requirements-nginx.txt` is the one most often forgotten. Commit every path above in one change.

## 3. openalgo-charts pin (frontend)

The `chart-indicator` skill documents a specific build: `reference/api.md`
carries the full export index and `pitfalls.md` the built-in ids a custom
module can shadow. Upgrading the pin and updating the skill are one change,
because a bump that touches neither leaves the skill describing a library that
is no longer installed.

```sh
cd frontend && npm install openalgo-charts@<version> --save-exact
node .claude/skills/chart-indicator/generate-api-index.mjs   # regenerates the index
node .claude/skills/chart-indicator/coverage.mjs             # must print COVERAGE COMPLETE
node scripts/generate-drawing-tools.mjs                       # rail glyphs and names, from the installed draw tier
node scripts/generate-chrome-icons.mjs                        # toolbar and rail chrome glyphs
```

- The two generators write `src/lib/trading/drawingToolMetadata.ts` and
  `src/lib/trading/chromeIcons.ts`; CI runs both with `--check`. Never edit
  either file by hand or run a formatter over it (`frontend/biome.json` leaves
  them out), because the check compares the generator's exact output.
- A bump that changes what /trading loads also runs the browser harness in the
  openalgo-charts repo: `node scripts/check-openalgo-compat.mjs --frontend
  <worktree>/frontend --browser <chromium|firefox|webkit> --navigation true`.
  It needs a linked `git worktree` of this repo with `node_modules` copied, not
  linked. On Windows copy it with `robocopy <src> <dst> /E /XJ`: without `/XJ`
  robocopy follows the junctions inside `node_modules` and copies the same trees
  over and over (9 GB instead of 730 MB), enough to fill the system drive.
- Then read the upstream changelog for the range you skipped and update the
  prose by hand: "Recent changes worth knowing" in `SKILL.md`, the "What arrived
  after" table in `api.md`, and the id-collision list in `pitfalls.md` if the
  registry grew. The generator owns only the export index; nothing generates
  the teaching.

The `chart-indicator-skill` CI job runs the generator check and the coverage
check, so a stale skill fails the build.

## 4. openalgo-script pin (frontend)

The same rule, for the same reason: the `openscript` skill's
`reference/library.md` carries every name with its warmup and marks the ones
that are planned and not implemented. The marking matters most, because a
planned name is refused at the call with `OS2020` and nothing warns first.

```sh
cd frontend && npm install openalgo-script@<version> --save-exact
node .claude/skills/openscript/generate-reference.mjs    # rewrites the name table
node .claude/skills/openscript/coverage.mjs              # must print COVERAGE COMPLETE
node .claude/skills/openscript/check-pitfalls.mjs        # must print PITFALLS VERIFIED
```

- `check-pitfalls.mjs` compiles both halves of every entry in
  `reference/pitfalls.md`: the wrong spelling must still produce the code named
  and the fix offered must still compile clean, because an author trusts a
  diagnostic code. It also holds the page and the script to the same set of
  codes.
- The generator owns the name table only. After a bump, read the upstream
  changelog and update the prose in `SKILL.md`, `pitfalls.md` and
  `strategies.md` by hand, particularly wherever they say a name is planned: a
  version that implements one turns three pages stale at once.

The `openscript-skill` CI job runs all three.

## Committing

Use a Conventional Commit. No emojis or icons anywhere in the message.

```
chore(release): bump platform to 2.0.1.1 and add its release notes and changelog stanza
```
```
chore(deps): bump openalgo SDK to 1.0.50
```

Do not commit or push unless the user asked for it.

## Publishing the GitHub release

Releases are titled `v<x.y.z.w>` and carry a **descriptive tag**, not a version
tag: `v2.0.2.1` was published on the tag `openalgo-flow-upgrade`. Check what the
last few used before picking one.

```bash
gh release list -L 5                      # TITLE, TYPE, TAG NAME, PUBLISHED
gh release create <descriptive-tag> --title "v<x.y.z.w>" --notes-file <file>
```

The body is the release notes, and **it must carry the contributors section**.
A release that thanks nobody is not finished.
