"""List and answer the cubic and Codex review threads on a pull request.

    uv run python scripts/review_threads.py 2645
    uv run python scripts/review_threads.py --answer PRRT_xxx --reply "Fixed in 1a2b3c4: ..."

The first form prints every open thread the review bots started, with its file,
line and finding, and exits 1 while any is open, so it can gate a merge. The
second replies on one thread and resolves it. Both need the GitHub CLI signed in
(`gh auth status`).
"""

from __future__ import annotations

import argparse
import io
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from typing import Any

REPOSITORY = "marketcalls/openalgo"
REVIEW_BOTS = frozenset({"cubic-dev-ai", "chatgpt-codex-connector"})
FINDING_CHARS = 1200

THREADS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id isResolved isOutdated path line
          comments(first: 1) { nodes { author { login } body } }
        }
      }
    }
  }
}
"""
REPLY_MUTATION = """
mutation($thread: ID!, $body: String!) {
  addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: $thread, body: $body}) {
    comment { id }
  }
}
"""
RESOLVE_MUTATION = """
mutation($thread: ID!) {
  resolveReviewThread(input: {threadId: $thread}) { thread { isResolved } }
}
"""


class GitHubError(RuntimeError):
    """The GitHub CLI failed; the message is its own."""


@dataclass(frozen=True)
class Thread:
    """One review thread a bot started."""

    thread_id: str
    bot: str
    path: str
    line: int | None
    outdated: bool
    finding: str


def graphql(query: str, **variables: str | int) -> dict[str, Any]:
    """Run a GraphQL query through `gh api graphql` and return its data."""
    command = ["gh", "api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        flag = "-F" if isinstance(value, int) else "-f"
        command += [flag, f"{key}={value}"]
    try:
        run = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False)
    except FileNotFoundError as exc:
        raise GitHubError("The GitHub CLI (gh) is not installed or not on PATH.") from exc
    if run.returncode != 0:
        raise GitHubError(run.stderr.strip() or "gh api graphql failed")
    payload: dict[str, Any] = json.loads(run.stdout)
    if payload.get("errors"):
        raise GitHubError(json.dumps(payload["errors"]))
    data: dict[str, Any] = payload["data"]
    return data


def readable(body: str) -> str:
    """A bot's comment without its markup, badges and feedback prompt."""
    text = re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL)
    text = re.sub(r"<details>.*?</details>", "", text, flags=re.DOTALL)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = "\n".join(line for line in text.splitlines() if not line.startswith("Useful? React"))
    return re.sub(r"\n{2,}", "\n", text).strip()


def bot_threads(repository: str, number: int) -> list[Thread]:
    """Every thread on pull request ``number`` that a review bot started."""
    owner, name = repository.split("/", 1)
    found: list[Thread] = []
    after = ""
    while True:
        variables: dict[str, str | int] = {"owner": owner, "name": name, "number": number}
        if after:
            variables["after"] = after
        page = graphql(THREADS_QUERY, **variables)["repository"]["pullRequest"]["reviewThreads"]
        for node in page["nodes"]:
            comments = node["comments"]["nodes"]
            author = (comments[0].get("author") or {}).get("login") if comments else None
            if author in REVIEW_BOTS and not node["isResolved"]:
                found.append(
                    Thread(
                        thread_id=node["id"],
                        bot=author,
                        path=node["path"],
                        line=node["line"],
                        outdated=bool(node["isOutdated"]),
                        finding=readable(comments[0]["body"])[:FINDING_CHARS],
                    )
                )
        if not page["pageInfo"]["hasNextPage"]:
            return found
        after = page["pageInfo"]["endCursor"]


def answer(thread_id: str, reply: str) -> None:
    """Reply on a thread, then resolve it."""
    graphql(REPLY_MUTATION, thread=thread_id, body=reply)
    graphql(RESOLVE_MUTATION, thread=thread_id)


def main(argv: list[str] | None = None) -> int:
    """List the open bot threads of a pull request, or answer one."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pr", nargs="?", type=int, help="pull request number to list")
    parser.add_argument("--repo", default=REPOSITORY, help="owner/name (default: %(default)s)")
    parser.add_argument("--answer", metavar="THREAD_ID", help="thread to reply on and resolve")
    parser.add_argument("--reply", help="the reply: the fixing commit, or why it is not a bug")
    args = parser.parse_args(argv)

    try:
        if args.answer:
            if not args.reply:
                parser.error("--answer needs --reply")
            answer(args.answer, args.reply)
            print(f"Answered and resolved {args.answer}.")
            return 0
        if args.pr is None:
            parser.error("give a pull request number, or --answer with --reply")
        threads = bot_threads(args.repo, args.pr)
    except GitHubError as exc:
        print(f"Could not reach GitHub: {exc}", file=sys.stderr)
        return 2

    for thread in threads:
        where = f"{thread.path}:{thread.line}" if thread.line else thread.path
        state = " (outdated)" if thread.outdated else ""
        print(f"--- {thread.thread_id} [{thread.bot}] {where}{state}")
        print(thread.finding)
    print(f"#{args.pr}: {len(threads)} open review-bot thread(s).")
    return 1 if threads else 0


if __name__ == "__main__":
    sys.exit(main())
