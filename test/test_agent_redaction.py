"""The one redaction every agent surface shares: what it hides, what it keeps, and that
it reads any text in linear time.

Every key here is made up, and each key shape is put together from pieces, so no
whole key-shaped literal sits in the source.
"""

from __future__ import annotations

import base64
import time

import pytest

from services.agent.safety import audit
from services.agent.safety.audit import REDACTED, redact, redact_secrets

SECRET_SHAPES = {
    "jwt": ".".join(
        ["eyJ" + "hbGciOiJIUzI1NiJ9", "eyJ" + "zdWIiOiIxMjM0NTY3ODkwIn0", "dozjgN" * 4]
    ),
    "base64": "OTc4ZGM2YjEtNzQ4Ny00YzBk" + "LWE1YWYtNDM5ZjQwMDAx",
    "github": "gh" + "p_" + "16C7e42F292c6912E7710c838347Ae178B4a",
    "github_pat": "github" + "_pat_" + "11ABCDEFG0123456789_abcdefghijKLMNOP",
    "aws": "AK" + "IA" + "IOSFODNN7EXAMPLE",
    "slack": "xo" + "xb-" + "-".join(["1" * 12, "2" * 13, "AbCdEfGhIjKlMnOp"]),
    "google": "AI" + "za" + "SyD-9tSrke72PouQMnMX-a7eZSW0jkFMBWY",
    "gitlab": "gl" + "pat-" + "abcdefghij1234567890",
    "provider": "sk-" + "a1B2c3D4e5F6g7H8i9J0",
    "bearer": "Bearer " + "a1B2c3D4e5F6g7H8i9J0",
}
#: ``(text, the secret in it)``: OpenAlgo's own ``.env`` as a command shows it, and
#: secrets named in the other common ways.
NAMED_SHAPES = {
    "address password": ("https://trader:hunter2pass@broker.example.com/login", "hunter2pass"),
    "apikey in a query": (
        "https://data.example.com/feed?apikey=qwertyuiop123456&s=1",
        "qwertyuiop",
    ),
    "password": ("password: Hunter2Hunter2!", "Hunter2Hunter2"),
    "client secret in json": ('{"client_secret": "abcDEF123456"}', "abcDEF123456"),
    "pepper unquoted": ("API_KEY_PEPPER=Zq81Lx0pRt5f3c", "Zq81Lx0pRt5f3c"),
    "broker key quoted": ("BROKER_API_KEY = 'kite1234abcd'", "kite1234abcd"),
    "broker secret double quoted": ('BROKER_API_SECRET="s3cr3tvalue98765"', "s3cr3tvalue98765"),
    "market secret": ("BROKER_API_SECRET_MARKET=zxcvbnm123", "zxcvbnm123"),
    "app key": ("APP_KEY=9f8e7d6c5b4a3928", "9f8e7d6c5b4a3928"),
    "any upper-case key": ("STRIPE_KEY=rk_live_abc123", "rk_live_abc123"),
    "export": ("export SESSION_TOKEN=tok_abc123xyz", "tok_abc123xyz"),
    "powershell": ('$env:BROKER_API_SECRET = "s3cr3tvalue98765"', "s3cr3tvalue98765"),
    "json key": ('{"BROKER_API_KEY": "kite1234abcd", "port": 5000}', "kite1234abcd"),
    "yaml": ("db_password: Hunter2Hunter2!", "Hunter2Hunter2"),
    "header": ("-H 'X-Api-Key: abc123456789'", "abc123456789"),
    "after another name": ("url: api_key=secret123456&x=1", "secret123456"),
    "camel case": ("clientSecret: 'abcDEF123456'", "abcDEF123456"),
    "access token": ("access_token: abcdefgh", "abcdefgh"),
    "plain token": ("token=abc123def", "abc123def"),
    "an unclosed quote": ("API_KEY_PEPPER = 'a3f1c2d4e5f60718293a4b5c6d7e", "a3f1c2d4e5f6"),
}
#: Trading data and ordinary text a tool result, a note or a message holds.
KEPT = (
    "token: NSE_EQ|INE002A01018",
    '"instrument_token": "NSE_EQ|INE848E01016"',
    "instrument_token=256265",
    "symboltoken=99926000",
    "fytoken=10100000002885",
    "Upstox instrument_key NSE_FO|45450 token=NSE_FO|45450",
    "NSE:RELIANCE-EQ token 2885",
    "token: BANKNIFTY",
    "token budget: 120000 tokens",
    "max_tokens=4096",
    "next_page_token=CAEaBQoDMTIz",
    "secret_sauce: momentum2024",
    "secret sauce: momentum",
    "password reset link sent",
    "ISIN INE002A01018",
    "NIFTY24DEC24500CE BANKNIFTY2412452000PE",
    "orderid=24121400123456ABC",
    "order id 250114000123456",
    "client order id 5f3c9a2bE81d4c7aB9f0e1d2C3b4a5f6",
    "git 3f2b9c1e8d4a4f6b9a2c1e5d7b8c9a0f1e2d3c4b",
    "sha256 47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU=",
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg",
    "Use api_key=YOUR_KEY_HERE",
    "api_key=$BROKER_API_KEY",
    "primary_key: id",
    "time: 12:30:45",
    "https://example.com/path?symbol=SBIN",
    "Get-Content ..\\.env",
    "The NIFTY 50 rose 1.2% to 24310 today",
    "reliance_industries_quarterly_results_2026_Q3",
    "MyVeryLongClassNameForSomething1",
    "C:/Users/trader/AppData/Local/OpenAlgo/agent_workspaces/bot-3",
)
#: Texts that made the earlier patterns read each character many times over.
ADVERSARIAL = {
    "dashed": "abc-",
    "dotted": "ab.",
    "prose": "The trader bought NIFTY at 24500. ",
    "prose naming a token": "The trader's token is in the vault. ",
    "colons": "a:",
    "quoted colons": "'a:",
    "dashes": "-a",
    "one letter": "x",
    "names": "token:",
    "passwords": "password=",
    "a name in a run": "a_key:",
    "jwt starts": "eyJ-",
    "addresses": "://a:",
    "provider starts": "sk-",
    "bearers": "Bearer ",
}
#: Texts of many harmless names, each looked at on its own: slower, still linear.
DENSE = {"instrument numbers": "token: 1\n", "keys": "key=", "data tokens": "instrument_token=1 "}
MEGABYTE = 1_000_000


def megabyte_of(unit: str) -> str:
    return (unit * (MEGABYTE // len(unit) + 1))[:MEGABYTE]


def fastest_seconds(text: str, runs: int = 3) -> float:
    best = float("inf")
    for _ in range(runs):
        started = time.perf_counter()
        redact_secrets(text)
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize("shape", sorted(SECRET_SHAPES))
def test_every_common_key_shape_is_hidden(shape: str) -> None:
    value = SECRET_SHAPES[shape]

    assert value not in redact_secrets(f"the key is {value} here")


@pytest.mark.parametrize("shape", sorted(NAMED_SHAPES))
def test_a_value_named_as_a_secret_is_hidden(shape: str) -> None:
    text, value = NAMED_SHAPES[shape]

    shown = redact_secrets(f"{text}\n")

    assert value not in shown and REDACTED in shown


@pytest.mark.parametrize("text", KEPT)
def test_trading_data_and_ordinary_text_are_kept(text: str) -> None:
    assert redact_secrets(text) == text


def test_a_tool_result_keeps_its_instrument_ids() -> None:
    result = {
        "token": "NSE_EQ|INE002A01018",
        "symbol": "RELIANCE",
        "note": "exchange_token=NSE_EQ|INE002A01018",
        "quote": '{"instrument_token": "NSE_EQ|INE848E01016", "ltp": 2450.5}',
    }

    assert redact(result) == result


def test_openalgo_s_own_secret_values_are_hidden_wherever_they_appear(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pepper = "5f3c" * 16
    monkeypatch.setenv("API_KEY_PEPPER", pepper)
    monkeypatch.setenv("BROKER_API_SECRET", "Lx0pRtYw")
    monkeypatch.setenv("APP_KEY", "short1")
    monkeypatch.setenv("REDIRECT_URL", "Pq72Mn9vWx3b")

    shown = redact_secrets(f"seen {pepper}, then Lx0pRtYw; short1 and Pq72Mn9vWx3b")

    assert pepper not in shown and "Lx0pRtYw;" not in shown
    assert "short1" in shown and "Pq72Mn9vWx3b" in shown


def test_a_long_text_cut_for_the_record_never_shows_part_of_a_secret() -> None:
    secret = "Zq81Lx0pRt" * 3
    text = "x" * (audit._MAX_STRING - 12) + f" api_key={secret} " + "y" * 50_000

    shown = redact(text)

    assert secret[:8] not in shown and "truncated" in shown


@pytest.mark.parametrize("shape", sorted(ADVERSARIAL))
def test_a_megabyte_of_an_awkward_text_is_read_in_a_tenth_of_a_second(shape: str) -> None:
    assert fastest_seconds(megabyte_of(ADVERSARIAL[shape])) < 0.1


def test_a_megabyte_of_random_base64url_is_read_in_a_tenth_of_a_second() -> None:
    noise = base64.urlsafe_b64encode(bytes(range(256)) * 3000).decode()[:MEGABYTE]

    assert fastest_seconds(noise) < 0.1


@pytest.mark.parametrize("shape", sorted(DENSE))
def test_a_megabyte_of_harmless_names_is_read_in_linear_time(shape: str) -> None:
    assert fastest_seconds(megabyte_of(DENSE[shape])) < 0.5
