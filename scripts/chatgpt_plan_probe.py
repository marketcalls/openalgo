"""Opt-in check of a real ChatGPT plan sign-in: status, the live model list, one tiny turn.

Tests and CI never run this: everything else is tested against a synthetic
issuer on 127.0.0.1. Run it yourself on the machine running OpenAlgo, after
Sign in with ChatGPT in agent settings, to see whether a real account answers:

    uv run python scripts/chatgpt_plan_probe.py --use-my-chatgpt-plan
    uv run python scripts/chatgpt_plan_probe.py --use-my-chatgpt-plan --model gpt-5.4

It reads the saved sign-in, fetches ``/v1/models`` and sends one short
streamed request to ``/v1/responses``, which spends a little of the plan's
usage. It never renews the sign-in: ChatGPT rotates the refresh token on every
renewal, and a renewal here would race the OpenAlgo server's own. So it stops
when less than ten minutes of the access token remain, and asks for one chat
message first, which lets the server renew it. It prints only what is safe to
share: whether the sign-in is usable, the listed model slugs, whether the
request completed and the first words of the answer. Never a token, a code or
the account's identifiers beyond the email.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PROMPT = "Reply with the single word: ready"
MIN_ACCESS_SECONDS = 600
RENEW_FIRST = (
    "The saved access token has less than ten minutes left, and this check never renews it. "
    "Send one message to a chatgpt/ model in OpenAlgo, then run this again."
)


def _say(text: str) -> None:
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def _sign_in_usable(say: Callable[[str], None]) -> bool:
    from services.agent import chatgpt_oauth

    status = chatgpt_oauth.status()
    say(f"Signed in:          {status['signed_in']}")
    say(f"Plan usage allowed: {status['plan_usage_allowed']}")
    say(f"Transferred:        {status['transferred']}")
    say(f"Account:            {status['email'] or 'unknown'}")
    if not status["authorised"]:
        say(f"Not usable: {status['message']}")
        return False
    expires_at = status["access_token_expires_at"]
    if expires_at is None or expires_at - time.time() < MIN_ACCESS_SECONDS:
        say(RENEW_FIRST)
        return False
    return True


def _live_models(say: Callable[[str], None]) -> list[str]:
    from services.agent import chatgpt_models, chatgpt_oauth

    try:
        models = chatgpt_models.live_models()
    except (chatgpt_oauth.ChatGptOAuthError, chatgpt_models.LiveListUnavailable) as exc:
        say(f"Live model list:    failed ({exc})")
        return []
    say(f"Live model list:    {len(models)} listed")
    for model in models:
        say(f"  {model.slug}  ({model.display_name})")
    return [model.slug for model in models]


def _one_turn(slug: str, say: Callable[[str], None]) -> bool:
    import httpx
    import openai

    from services.agent import chatgpt_plan, litellm_loader

    litellm = litellm_loader.load()
    target = chatgpt_plan.completion_kwargs(f"chatgpt/{slug}")
    token = str(target["api_key"])
    try:
        stream = litellm.completion(
            messages=[{"role": "user", "content": PROMPT}],
            stream=True,
            num_retries=0,
            timeout=120,
            **target,
        )
        pieces = []
        for chunk in stream:
            for choice in getattr(chunk, "choices", None) or []:
                delta = getattr(choice, "delta", None)
                if delta is not None and getattr(delta, "content", None):
                    pieces.append(delta.content)
    except (openai.OpenAIError, httpx.HTTPError, OSError, ValueError) as exc:
        detail = str(exc).replace(token, "[redacted]")[:300]
        say(f"Responses request:  failed ({type(exc).__name__}: {detail})")
        return False
    answer = "".join(pieces).strip()
    say(f"Responses request:  completed on {slug}, answer {answer[:60]!r}")
    return True


def probe(model: str | None = None, say: Callable[[str], None] = _say) -> int:
    """Check the saved sign-in, the live model list and one turn, without renewing.

    Args:
        model: The slug to send the request to; the first listed when None.
        say: Where each line goes.

    Returns:
        The exit status: 0 when the turn completed.
    """
    if not _sign_in_usable(say):
        return 1
    slugs = _live_models(say)
    slug = model or (slugs[0] if slugs else None)
    if slug is None:
        say("No model to try: give one with --model.")
        return 1
    return 0 if _one_turn(slug, say) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--use-my-chatgpt-plan",
        action="store_true",
        help="confirm this may use the saved ChatGPT sign-in and a little of the plan's usage",
    )
    parser.add_argument("--model", help="the slug to send the request to; default the first listed")
    args = parser.parse_args(argv)
    if not args.use_my_chatgpt_plan:
        parser.error("this uses your real ChatGPT plan; pass --use-my-chatgpt-plan to go ahead")

    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    return probe(args.model)


if __name__ == "__main__":
    sys.exit(main())
