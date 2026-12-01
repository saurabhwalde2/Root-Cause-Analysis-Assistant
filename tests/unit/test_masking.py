"""Masking behaviour, including every case that broke the first version (REVIEW R104)."""

import random
import re

import pytest

from rca.privacy.masking import PLACEHOLDER, mask_json, mask_text, pseudonymize_user

SECRET = b"test-secret"


def m(text: str) -> str:
    """The masked text only."""
    return mask_text(text, SECRET)[0]


def test_same_value_gets_same_placeholder_within_a_line() -> None:
    out = m("from a@example.com to b@example.com cc a@example.com")
    tags = PLACEHOLDER.findall(out)
    assert len(tags) == 3
    assert tags[0] == tags[2] != tags[1]


def test_different_values_on_separate_lines_do_not_collide() -> None:
    assert m("user priya@example.com failed") != m("user rahul@example.com failed")


def test_same_value_is_stable_across_calls() -> None:
    assert m("x priya@example.com") == m("x priya@example.com")


def test_card_keeps_following_space() -> None:
    out = m("card 4111 1111 1111 1111 declined")
    assert out.startswith("card <CARD_") and out.endswith("> declined")


def test_luhn_failing_number_is_left_alone() -> None:
    assert m("card 4111 1111 1111 1112 declined") == "card 4111 1111 1111 1112 declined"


@pytest.mark.parametrize(
    "text",
    [
        "deployed payment-service 2.14.0.1",
        "version v2.14.0.1 rolled out",
        "order 9123456789 stuck",
        "see log:7012345678 and kb:KI-007#c2 and chg:CHG-311",
        "INC-2041 trace c-8f3a1d0c2b7e span s-91ab02ce",
        "error PAY-4012 after 5000ms (pool active=10/10, waiting=37)",
        "ts=2026-11-02T10:41:07.412Z latency_ms=5012",
    ],
)
def test_our_identifiers_and_ordinary_numbers_survive(text: str) -> None:
    assert m(text) == text


def test_epoch_millis_are_not_cards() -> None:
    rng = random.Random(1)
    nums = [str(rng.randrange(10**12, 10**13)) for _ in range(2000)]
    masked = [n for n in nums if m(f"ts_ms={n} done") != f"ts_ms={n} done"]
    assert masked == []


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("call +91 98765 43210 now", "PHONE"),
        ("phone=9876543210", "PHONE"),
        ("client 10.24.3.17 connected", "IP"),
        ("client fe80:0:0:0:200:f8ff:fe21:67cf connected", "IPV6"),
        ("Authorization: Bearer abcdefghijklmnop1234567890", "TOKEN"),
        ("token eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.SflKxwRJSMeKKF2QT4", "JWT"),
        ("key AIzaSyA1234567890abcdefghijklmnopqrstu leaked", "APIKEY"),
        ("from priya.sharma@example.com", "EMAIL"),
        ("card 4111-1111-1111-1111", "CARD"),
        ("key=AKIAIOSFODNN7EXAMPLE in env", "AWSKEY"),
        ("token ghp_abcdefghijklmnopqrstuvwxyz0123456789 pushed", "GHTOKEN"),
        ("sk-proj-abcdefghijklmnopqrstuvwxyz leaked", "APIKEY"),
        ("dsn postgres://admin:S3cretPass@db:5432/x", "URLCRED"),
        ("password=hunter2secret", "SECRET"),
        ("client 2001:db8::1 connected", "IPV6"),
        ("loopback ::1 refused", "IPV6"),
    ],
)
def test_each_pii_kind_is_caught(text: str, label: str) -> None:
    out, counts = mask_text(text, SECRET)
    assert counts[label] == 1, out
    assert re.search(rf"<{label}_[0-9a-f]{{6}}>", out)


def test_a_secret_keeps_its_key_and_url_keeps_its_host() -> None:
    assert m("retry with password=hunter2secret now").startswith("retry with password=<SECRET_")
    assert m("api_key: abc123def").startswith("api_key: <SECRET_")
    out = m("dsn postgres://admin:S3cretPass@db:5432/x")
    assert out.startswith("dsn postgres://<URLCRED_") and out.endswith(">@db:5432/x")


@pytest.mark.parametrize(
    "text",
    [
        "Could not verify the login token: it was signed with key k-17",  # generator wording
        "token: expired",  # "key: value" prose without a digit
        "the secret rotation job finished",
    ],
)
def test_prose_about_secrets_is_left_alone(text: str) -> None:
    assert m(text) == text


def test_an_address_right_after_an_evidence_prefix_is_masked() -> None:
    out = m("see log:alice@corp.com and log:88123")
    assert "alice@corp.com" not in out and "log:88123" in out


def test_public_ipv4_masked_only_after_an_ip_key() -> None:
    assert m("client=203.0.113.9 rejected").startswith("client=<IP_")
    assert m("release 3.12.0.4 is live") == "release 3.12.0.4 is live"


def test_masking_is_idempotent() -> None:
    once = m("mail x@example.com ip 10.1.2.3 card 4111 1111 1111 1111 +91 98765 43210")
    assert m(once) == once
    secrets = m("password=hunter2secret postgres://a:b1@db ::1 AKIAIOSFODNN7EXAMPLE")
    assert m(secrets) == secrets


def test_mask_json_walks_nested_values_and_pseudonymises_user_ids() -> None:
    data = {"customer_email": "a@example.com", "user_id": "u-123", "n": 5, "tags": ["10.0.0.1"]}
    out, counts = mask_json(data, SECRET)
    assert out["customer_email"].startswith("<EMAIL_")
    assert out["user_id"] == pseudonymize_user("u-123", SECRET)
    assert out["n"] == 5
    assert out["tags"][0].startswith("<IP_")
    assert counts["EMAIL"] == 1 and counts["IP"] == 1


def test_pseudonym_is_stable_and_idempotent() -> None:
    p = pseudonymize_user("u-123", SECRET)
    assert re.fullmatch(r"user_[0-9a-f]{8}", p)
    assert pseudonymize_user(p, SECRET) == p
