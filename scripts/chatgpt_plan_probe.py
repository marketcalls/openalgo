"""Opt-in check of a real ChatGPT plan sign-in: status, the live model list, one tiny turn.

Tests and CI never run this: everything else is tested against a synthetic
issuer on 127.0.0.1. Run it yourself on the machine running OpenAlgo, after
Sign in with ChatGPT in agent settings, to see whether a real account answers:

    uv run python scripts/chatgpt_plan_probe.py --use-my-chatgpt-plan
    uv run python scripts/chatgpt_plan_probe.py --use-my-chatgpt-plan --model gpt-5.4

It reads the saved sign-in, may renew its access token exactly as a chat turn
would, fetches ``/v1/models`` and sends one short streamed request to
``/v1/responses``, which spends a little of the plan's usage. It prints only
what is safe to share: whether the sign-in is usable, the listed model slugs,
whether the request completed and the first words of the answer. Never a
token, a code or the account's identifiers beyond the email.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PROMPT = "Reply with the single word: ready"


def _say(text: str) -> None:
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def _sign_in_usable() -> bool:
    from services.agent import chatgpt_oauth

    status = chatgpt_oauth.status()
    _say(f"Signed in:          {status['signed_in']}")
    _say(f"Plan usage allowed: {status['plan_usage_allowed']}")
    _say(f"Transferred:        {status['transferred']}")
    _say(f"Account:            {status['email'] or 'unknown'}")
    if not status["authorised"]:
        _say(f"Not usable: {status['message']}")
    return bool(status["authorised"])


def _live_models() -> list[str]:
    from services.agent import chatgpt_models, chatgpt_oauth

    try:
        models = chatgpt_models.live_models()
    except (chatgpt_oauth.ChatGptOAuthError, chatgpt_models.LiveListUnavailable) as exc:
        _say(f"Live model list:    failed ({exc})")
        return []
    _say(f"Live model list:    {len(models)} listed")
    for model in models:
        _say(f"  {model.slug}  ({model.display_name})")
    return [model.slug for model in models]


def _one_turn(slug: str) -> bool:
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
    except Exception as exc:
        detail = str(exc).replace(token, "[redacted]")[:300]
        _say(f"Responses request:  failed ({type(exc).__name__}: {detail})")
        return False
    answer = "".join(pieces).strip()
    _say(f"Responses request:  completed on {slug}, answer {answer[:60]!r}")
    return True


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

    if not _sign_in_usable():
        return 1
    slugs = _live_models()
    slug = args.model or (slugs[0] if slugs else None)
    if slug is None:
        _say("No model to try: give one with --model.")
        return 1
    return 0 if _one_turn(slug) else 1


if __name__ == "__main__":
    sys.exit(main())
