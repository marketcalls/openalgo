"""The one redaction every agent surface shares: what it hides, what it keeps, and that
it reads any text in linear time.

Every key here is made up, and each key shape is put together from pieces, so no
whole key-shaped literal sits in the source.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Callable
from typing import Any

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
    "upper-case access token": ("access_token: 9F86D081884C7D65", "9F86D081884C7D65"),
    "upper-case refresh token": ("refresh_token=ABCD1234EFGH5678", "ABCD1234EFGH5678"),
    "totp key": ("totp_key: JBSWY3DPEHPK3PXP", "JBSWY3DPEHPK3PXP"),
    "totp secret": ("totp_secret=JBSWY3DPEHPK3PXP", "JBSWY3DPEHPK3PXP"),
    "totp": ("TOTP=JBSWY3DPEHPK3PXP", "JBSWY3DPEHPK3PXP"),
    "basic authorization": ("Authorization: Basic dXNlcjpwYXNzd29yZA==", "dXNlcjpwYXNz"),
    "authorization in json": ('{"Authorization": "token Zx9kQ2mP"}', "Zx9kQ2mP"),
    "cookie": ("Cookie: sid=abc123def456; theme=dark", "abc123def456"),
    "shoonya user token": ("susertoken=" + "6b2f0c1e9a8d7c6b" * 4, "6b2f0c1e9a8d7c6b"),
    "jkey": ("jKey=a1b2c3d4e5f6", "a1b2c3d4e5f6"),
    "session token": ('{"session_token": "s3ss10nVal"}', "s3ss10nVal"),
    "auth token": ("auth_token=Au7hT0kenX", "Au7hT0kenX"),
    "user token": ("usertoken: U5erT0ken99", "U5erT0ken99"),
    "jwt token": ('"jwtToken": "Jw7T0kenValue"', "Jw7T0kenValue"),
    "feed token": ("feed_token=F33dT0ken12", "F33dT0ken12"),
    "zerodha enctoken": ("enctoken=En7T0kenValue", "En7T0kenValue"),
    "session token header": ("x-session-token: Xs3ss10nT0k", "Xs3ss10nT0k"),
    "a bare token alone": ("token: 99926000", "99926000"),
    "a symbol as a bare token alone": ("token: BANKNIFTY", "BANKNIFTY"),
    "pass": ("pass: hunter2hunter2", "hunter2hunter2"),
    "mpin": ("mpin=482916", "482916"),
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
    '{"token": "99926000", "symbol": "NIFTY"}',
    "token=99926000 exchange=NSE",
    '{"token": "99926000",\n  "tradingsymbol": "NIFTY"}',
    "exchangetoken=12345678",
    "nsesymboltoken=26000000",
    "SourceToken=99926000",
    "underlying_exchange_token=26000000",
    "token_type: Bearer",
    "SESSION_COOKIE_NAME=session",
    '{"Authorization": "Bearer {{api_token}}"}',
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
ADVERSARIAL: dict[str, str] = {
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
    "instrument numbers": "token: 1\n",
    "keys": "key=",
    "data tokens": "instrument_token=1 ",
    "hidden tokens": "token=abcDEF123456 ",
    "headers": "Authorization: Basic ",
    "bare tokens beside symbols": '{"token": "99926000", "symbol": "NIFTY"}\n',
}
MEGABYTE = 1_000_000
#: How much longer ten times the text may take, where reading it in linear time
#: takes ten times as long and reading it in quadratic time a hundred.
LINEAR_GROWTH = 30
#: The least time a tenth is taken to take, so the noise of a fast machine is not
#: read as growth.
FLOOR_SECONDS = 0.002
#: The longest a megabyte of any text may take on the slowest runner.
CEILING_SECONDS = 2.0


def sized(unit: str, size: int) -> str:
    return (unit * (size // len(unit) + 1))[:size]


def many_names(size: int) -> str:
    return "".join(f"k{number}_token=v{number}AbC123xyz " for number in range(size // 20 + 1))[
        :size
    ]


def noise(size: int) -> str:
    return base64.urlsafe_b64encode(bytes(range(256)) * (size // 192 + 1)).decode()[:size]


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


def test_a_bare_token_field_is_hidden_unless_it_is_an_instrument_s() -> None:
    assert redact({"token": "9F86D081884C7D65"}) == {"token": REDACTED}
    assert redact({"token": "99926000"}) == {"token": REDACTED}
    beside = {"token": "99926000", "exchange": "NSE", "tradingsymbol": "NIFTY"}
    assert redact(beside) == beside
    assert redact({"token": 99926000}) == {"token": 99926000}


PEPPER = "5f3c" * 16


@pytest.fixture
def loaded(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """OpenAlgo's environment holding a pepper, an app key and two values too plain to
    hide wherever they appear; what the redaction logged about them."""
    for name in list(audit.os.environ):
        if audit.secret_name_kind(name) is not None:
            monkeypatch.delenv(name)
    monkeypatch.setenv("API_KEY_PEPPER", PEPPER)
    monkeypatch.setenv("APP_KEY", "Lx0pRtYw9Qz2")
    monkeypatch.setenv("BROKER_API_SECRET", "12345678")
    monkeypatch.setenv("BROKER_API_KEY", "password")
    monkeypatch.setenv("REDIRECT_URL", "Pq72Mn9vWx3b")
    logged: list[tuple[Any, ...]] = []
    monkeypatch.setattr(audit.logger, "warning", lambda *args, **_: logged.append(args))
    audit._environment_forms.cache_clear()
    return logged


def test_openalgo_s_own_secret_values_are_hidden_wherever_they_appear(
    loaded: list[tuple[Any, ...]],
) -> None:
    shown = redact_secrets(f"seen {PEPPER}, then Lx0pRtYw9Qz2; and Pq72Mn9vWx3b")

    assert PEPPER not in shown and "Lx0pRtYw9Qz2" not in shown and "Pq72Mn9vWx3b" in shown


def test_a_short_or_plain_value_is_kept_in_ordinary_text_and_named_in_the_log(
    loaded: list[tuple[Any, ...]],
) -> None:
    text = "Order 12345678 placed. Type your password to log in."

    assert redact_secrets(text) == text
    (warning,) = loaded
    assert "BROKER_API_KEY, BROKER_API_SECRET" in warning[1]
    assert "API_KEY_PEPPER" not in warning[1] and "APP_KEY" not in warning[1]


@pytest.mark.parametrize(
    ("form", "text"),
    [
        ("hex", PEPPER.encode().hex()),
        ("upper-case hex", PEPPER.encode().hex().upper()),
        ("base64", base64.b64encode(PEPPER.encode()).decode()),
        ("base64url", base64.urlsafe_b64encode(PEPPER.encode()).decode()),
        ("base64 inside more", base64.b64encode(b'{"k": "' + PEPPER.encode() + b'"}').decode()),
        ("cut by line breaks", f"{PEPPER[:32]}\n{PEPPER[32:]}"),
        ("cut by a Windows line break", f"{PEPPER[:20]}\r\n{PEPPER[20:]}"),
    ],
)
def test_openalgo_s_own_secret_values_are_hidden_encoded_or_across_lines(
    loaded: list[tuple[Any, ...]], form: str, text: str
) -> None:
    shown = redact_secrets(f"out: {text} end").replace("\n", "").replace("\r", "")

    flat = text.replace("\n", "").replace("\r", "")
    middle = flat[len(flat) // 2 - 6 : len(flat) // 2 + 6]
    assert middle not in shown and REDACTED in shown, form


def test_a_long_text_cut_for_the_record_never_shows_part_of_a_secret() -> None:
    secret = "Zq81Lx0pRt" * 3
    text = "x" * (audit._MAX_STRING - 12) + f" api_key={secret} " + "y" * 50_000

    shown = redact(text)

    assert secret[:8] not in shown and "truncated" in shown


def grows_in_proportion(text_of: Callable[[int], str]) -> None:
    tenth = fastest_seconds(text_of(MEGABYTE // 10))
    whole = fastest_seconds(text_of(MEGABYTE))
    assert whole < CEILING_SECONDS, whole
    assert whole < max(tenth, FLOOR_SECONDS) * LINEAR_GROWTH, (tenth, whole)


@pytest.mark.parametrize("shape", sorted(ADVERSARIAL))
def test_ten_times_an_awkward_text_takes_about_ten_times_as_long(shape: str) -> None:
    grows_in_proportion(lambda size: sized(ADVERSARIAL[shape], size))


def test_ten_times_as_many_different_names_takes_about_ten_times_as_long() -> None:
    grows_in_proportion(many_names)


def test_ten_times_as_much_random_base64url_takes_about_ten_times_as_long() -> None:
    grows_in_proportion(noise)
