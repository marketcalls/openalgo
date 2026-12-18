---
name: chatgpt-plan-models
description: Maintain the agent's ChatGPT plan provider (chatgpt/<slug> models run on the trader's ChatGPT plan through Sign in with ChatGPT). Use when updating the fallback model list after a LiteLLM bump, when a plan model is missing or shows the wrong context window or capabilities, when a plan request fails with subscription_sharing_unsupported_capability, when the usage badge shows a cost for a plan turn, or when a remote or Docker install cannot sign in to ChatGPT.
---

# ChatGPT plan models

A `chatgpt/<slug>` row runs on the trader's ChatGPT plan through OpenAI's
documented Sign in with ChatGPT (`services/agent/chatgpt_oauth.py`). The plan's
access token is the bearer for `https://api.openai.com/v1/responses`, and every
turn goes through LiteLLM as `openai/responses/<slug>`
(`services/agent/chatgpt_plan.py`), whatever LiteLLM's registry knows. Every
other provider's catalogue is read live from LiteLLM; this one is read live
from OpenAI, and OpenAlgo's own list is only the fallback.

## Where the list comes from

- **Live list first.** `GET https://api.openai.com/v1/models` with the plan's
  bearer answers `{"models": [{"slug", "display_name", "visibility", ...}]}`.
  `chatgpt_models.live_models()` keeps the entries whose `visibility` is
  `list`, in the server's order, for five minutes per token, so a new sign-in
  brings a new list. The model picker and `/agent/api/chatgpt/models` say which
  list they show (`source: "live"` or `"fallback"`, with a `message` when the
  live one failed).
- **Fallback.** With no sign-in, or when the live list fails or answers in
  another shape, OpenAlgo offers LiteLLM's `chatgpt/*` registry entries plus
  `SUPPLEMENTAL` in `services/agent/chatgpt_models.py`. It stays until a real
  account has proved the live list, and after that it is what an install with
  no sign-in shows.
- **Model details.** A live slug is the model id; its context window and
  capabilities (`supports_reasoning`, `supports_vision`) come from LiteLLM's
  `chatgpt/<slug>` entry. A slug with no such entry is offered with unknown
  capabilities, never with the priced `openai/` entry of the same name.
- **Availability is per plan.** The live list is per account, the fallback can
  offer a model this plan cannot use, and the model test answers for one
  account.

## Updating the fallback after a LiteLLM bump

On the machine running OpenAlgo, with a real account:

```
uv run python scripts/chatgpt_plan_probe.py --use-my-chatgpt-plan
```

It prints the live slugs and sends one short request, and nothing secret.

1. A slug the live list carries that LiteLLM's `chatgpt/*` entries lack goes
   into `SUPPLEMENTAL` with its context window.
2. A slug LiteLLM now ships comes out of `SUPPLEMENTAL`.
3. Never add a name because it appears upstream, only because a real plan
   listed it and answered.

Tests never touch a real account; they run against the synthetic issuer in
`test/chatgpt_siwc_fakes.py`.

## Rules for `chatgpt_models.py`

- **Never write cost keys.** A plan turn has no per-token price, and
  `catalog.estimate_cost` returning None is what makes the usage badge report
  tokens and no cost. `$0.00` would claim the turn was free when it consumed
  plan quota, and the API price would be worse.
- **Never overwrite a LiteLLM entry, and test the provider, not the name.**
  Several plan models share a bare name with an OpenAI API model, so
  `"<name>" in litellm.model_cost` is True because of OpenAI's entry, and a
  guard written that way skips every model it exists to add. Match on
  `litellm_provider == "chatgpt"`.
- **Fail quietly.** The fallback is a convenience: a LiteLLM whose registry has
  a different shape should cost these models, not a working agent.

## Request rules live in one place

`chatgpt_plan.enforce` holds every plan request to OpenAI's preview
limitations: `store` false, `stream` true, the system prompt as `instructions`
and no system-role item, no `previous_response_id`, none of the unsupported
fields (`temperature`, `top_p`, `max_output_tokens`, `metadata`,
`service_tier` and the rest), function tools only, and no audio. It runs in the
plan's LiteLLM HTTP handler, the last step before the bytes leave, and the
handler sends the bearer to the Responses endpoint only.

A field LiteLLM starts sending that the preview rejects comes back as
`subscription_sharing_unsupported_capability`: add it to `UNSUPPORTED_FIELDS`,
never work around it at a call site. The model test on the config page takes
the same path, and it streams because the preview answers only streamed
requests.

## Remote and Docker installs

The 127.0.0.1 sign-in callback reaches the computer running the browser, so
`/agent/api/chatgpt/login` refuses anything but a loopback peer with no
forwarding header. Those installs use `scripts/chatgpt_sign_in.py` (standard
library only, served from `/agent/api/chatgpt/sign-in-tool`) on the trader's
own computer. It runs the same documented sign-in with its own host id and
uploads the record to `/agent/api/chatgpt/import` with a single-use import code
that lives ten minutes and is made behind the admin login. The server verifies
the record, keeps it with its own host id and renews it from then on.
