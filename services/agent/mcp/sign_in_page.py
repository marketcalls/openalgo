"""The pages a connector's sign-in returns to: the check before it is spent, and the outcome.

The authorization server sends the browser back with a code. Before OpenAlgo
spends it, the trader sees which OpenAlgo account, connector and sign-in
provider it is for, and presses Connect. A link someone else started, opened
in the trader's browser, would otherwise connect their account to the
trader's OpenAlgo.

Every page is rendered with autoescaping and carries no code, token, state
or text from the server. The check page's referrer policy is
:data:`CHECK_REFERRER_POLICY`: Flask-WTF refuses a form posted over https
without a same-origin ``Referer`` (``WTF_CSRF_SSL_STRICT``), and its address
holds only the sign-in's id. The only script is OpenAlgo's own, from
:data:`TOLD_SCRIPT_PATH`, which tells OpenAlgo's other tabs that the sign-in
finished.
"""

from __future__ import annotations

from flask import render_template_string

__all__ = [
    "CHECK_REFERRER_POLICY",
    "TOLD_CHANNEL",
    "TOLD_SCRIPT",
    "TOLD_SCRIPT_PATH",
    "check_page",
    "masked_account",
    "outcome_page",
]

TOLD_SCRIPT_PATH = "/agent/mcp/oauth/told.js"

CHECK_REFERRER_POLICY = "same-origin"

#: The ``BroadcastChannel`` the connectors page listens on.
TOLD_CHANNEL = "openalgo-mcp-sign-in"

TOLD_SCRIPT = f"""(function () {{
  var page = document.getElementById("sign-in-outcome");
  if (!page || typeof BroadcastChannel === "undefined") return;
  var channel = new BroadcastChannel("{TOLD_CHANNEL}");
  channel.postMessage({{ flowId: page.dataset.flowId, state: page.dataset.state }});
  channel.close();
}})();
"""

_STYLE = """
  body { font-family: system-ui, sans-serif; margin: 0; background: #f6f7f9; color: #111; }
  main { max-width: 32rem; margin: 4rem auto; background: #fff; border: 1px solid #ddd;
         border-radius: 8px; padding: 1.5rem; }
  h1 { font-size: 1.25rem; margin: 0 0 1rem; }
  table { border-collapse: collapse; width: 100%; margin: 0 0 1rem; }
  th, td { text-align: left; padding: 0.5rem; border-bottom: 1px solid #eee; font-size: 0.9rem; }
  th { color: #555; font-weight: 500; width: 40%; }
  p { font-size: 0.9rem; line-height: 1.4; }
  button { font: inherit; padding: 0.5rem 1rem; border-radius: 6px; border: 0;
           background: #111; color: #fff; cursor: pointer; }
"""

_CHECK = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="same-origin">
<title>One last check</title>
<style>{{ style }}</style>
</head>
<body>
<main>
  <h1>One last check</h1>
  <table>
    <tr><th scope="row">OpenAlgo account</th><td>{{ account }}</td></tr>
    <tr><th scope="row">Connector</th><td>{{ connector }}</td></tr>
    <tr><th scope="row">Sign-in provider</th><td>{{ provider }}</td></tr>
  </table>
  <p>Continue only if you started this sign-in in OpenAlgo and this OpenAlgo account is yours.
  Otherwise, close this tab.</p>
  <form method="post" action="{{ action }}">
    <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
    <button type="submit">Connect</button>
  </form>
</main>
</body>
</html>
"""

_OUTCOME = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>{{ heading }}</title>
<style>{{ style }}</style>
</head>
<body>
<main id="sign-in-outcome" data-flow-id="{{ flow_id }}" data-state="{{ state }}">
  <h1>{{ heading }}</h1>
  <p>{{ text }}</p>
</main>
{% if told %}<script src="{{ told }}"></script>{% endif %}
</body>
</html>
"""


def masked_account(user: str | None) -> str:
    """An OpenAlgo user name with all but its first character hidden."""
    name = str(user or "")
    if not name:
        return "(not signed in)"
    return name[0] + "*" * max(len(name) - 1, 3)


def check_page(
    *, user: str | None, connector: str, provider: str, action: str, csrf_token: str
) -> str:
    """The page that asks the trader to confirm a sign-in is theirs."""
    return render_template_string(
        _CHECK,
        style=_STYLE,
        account=masked_account(user),
        connector=connector,
        provider=provider or "(unknown)",
        action=action,
        csrf_token=csrf_token,
    )


def outcome_page(*, heading: str, text: str, flow_id: str = "", succeeded: bool = False) -> str:
    """The page a sign-in ends on; a finished one tells OpenAlgo's other tabs."""
    return render_template_string(
        _OUTCOME,
        style=_STYLE,
        heading=heading,
        text=text,
        flow_id=flow_id,
        state="succeeded" if succeeded else "ended",
        told=TOLD_SCRIPT_PATH if succeeded else "",
    )
