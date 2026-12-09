"""Device sign-in: user codes, device codes, refresh tokens and keyed digests.

Design: docs/prd/device-auth.md, "Device authorization" and "Keyed digests and
key trust" (I-7).
"""

import hashlib
import re
from pathlib import Path

import pytest

from utils.device_auth import codes

ROOT = Path(__file__).resolve().parent.parent
USER_CODE_RE = re.compile(r"^[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}$")


@pytest.fixture(autouse=True)
def _pepper(monkeypatch):
    monkeypatch.setenv("API_KEY_PEPPER", "a" * 64)


def test_alphabet_is_the_rfc_8628_consonants():
    assert codes.USER_CODE_ALPHABET == "BCDFGHJKLMNPQRSTVWXZ"
    assert len(set(codes.USER_CODE_ALPHABET)) == 20


def test_every_user_code_matches_the_format():
    seen = set()
    for _ in range(10_000):
        code = codes.new_user_code()
        assert USER_CODE_RE.match(code), code
        seen.add(code)
    # 34.6 bits: 10,000 draws are all but certain to be distinct.
    assert len(seen) > 9_990


@pytest.mark.parametrize("raw", ["bdkf qrtw", "BDKF-QRTW", "bdkfqrtw", " B-D-K-F Q.R.T.W "])
def test_normalize_accepts_spacing_and_case(raw):
    assert codes.normalize_user_code(raw) == "BDKFQRTW"


@pytest.mark.parametrize(
    "raw",
    ["BDKF-QRTA", "BDKF-QRT1", "BDKF-QRT", "BDKF-QRTWX", "", "AEIOUAEI", None, 12345678],
)
def test_normalize_refuses_vowels_digits_and_wrong_lengths(raw):
    assert codes.normalize_user_code(raw) is None


def test_normalize_drops_vowels_and_digits_rather_than_mapping_them():
    # Dropping, not mapping, means an "O" never stands for a "0".
    assert codes.normalize_user_code("BDKF0QRTW") == "BDKFQRTW"
    assert codes.normalize_user_code("BDKFOQRTW") == "BDKFQRTW"


def test_format_user_code():
    assert codes.format_user_code("BDKFQRTW") == "BDKF-QRTW"


def test_generation_uses_secrets():
    text = (ROOT / "utils" / "device_auth" / "codes.py").read_text(encoding="utf-8")
    assert "secrets.choice" in text
    assert "secrets.token_urlsafe" in text
    assert "import random" not in text


def test_device_code_is_43_url_safe_characters():
    for _ in range(50):
        code = codes.new_device_code()
        assert len(code) == 43
        assert re.match(r"^[A-Za-z0-9_-]{43}$", code)


def test_refresh_token_has_its_prefix():
    token = codes.new_refresh_token()
    assert token.startswith("oadr_")
    assert re.match(r"^oadr_[A-Za-z0-9_-]{43}$", token)


def test_digest_is_stable_for_one_pepper():
    assert codes.digest("BDKFQRTW") == codes.digest("BDKFQRTW")
    assert re.match(r"^[0-9a-f]{64}$", codes.digest("BDKFQRTW"))
    assert codes.digest("BDKFQRTW") != codes.digest("BDKFQRTX")


def test_digest_differs_under_another_pepper(monkeypatch):
    first = codes.digest("oadr_value")
    monkeypatch.setenv("API_KEY_PEPPER", "b" * 64)
    assert codes.digest("oadr_value") != first


def test_digest_is_not_a_plain_sha256():
    value = "oadr_value"
    assert codes.digest(value) != hashlib.sha256(value.encode()).hexdigest()
    pepper = "a" * 64
    assert codes.digest(value) != hashlib.sha256((value + pepper).encode()).hexdigest()


def test_digest_refuses_without_a_long_pepper(monkeypatch):
    monkeypatch.setenv("API_KEY_PEPPER", "short")
    with pytest.raises(RuntimeError):
        codes.digest("x")
