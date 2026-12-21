"""Masking behaviour, including every case that broke the first version (REVIEW R104)."""

import random
import re
import time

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
    assert m("user customer.one@example.com failed") != m("user customer.two@example.com failed")


def test_same_value_is_stable_across_calls() -> None:
    assert m("x customer.one@example.com") == m("x customer.one@example.com")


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
        ("from customer.one@example.com", "EMAIL"),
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
    out = m("see log:customer.one@example.com and log:88123")
    assert "customer.one@example.com" not in out and "log:88123" in out


def test_public_ipv4_masked_only_after_an_ip_key() -> None:
    assert m("client=203.0.113.9 rejected").startswith("client=<IP_")
    assert m("release 3.12.0.4 is live") == "release 3.12.0.4 is live"


# Built in two pieces, so the scan for real keys in test_secrets.py does not match this file.
PEM_START, PEM_END = "-----BEGIN RSA " + "PRIVATE KEY-----", "-----END RSA " + "PRIVATE KEY-----"
PEM_BODY = "A" * 64 + "\n" + "B" * 20 + "=="


@pytest.mark.parametrize(
    ("text", "label", "left"),
    [
        ("call (415) 555-0132 now", "PHONE", "call  now"),
        ("call 415-555-0132", "PHONE", "call "),
        ("call +1-415-555-0132 now", "PHONE", "call  now"),
        ("call +1 415 555 0132 now", "PHONE", "call  now"),
        ("bot " + "xox" + "b-123456789012-abcdefGHIJ left", "SLACK", "bot  left"),
        (f"key {PEM_START}\n{PEM_BODY}\n{PEM_END} done", "PRIVKEY", "key  done"),
        (f"key {PEM_START}\\n{'A' * 64} cut off here", "PRIVKEY", "key  cut off here"),
        ("password: correcthorse", "SECRET", "password: "),
        ('{"password": "correcthorse"}', "SECRET", '{"password": ""}'),
        ('password="hunter2secret"', "SECRET", 'password=""'),
        ("blocked 203.0.113.9 today", "IP", "blocked  today"),
        ("Connection to 52.12.40.8 port 443 denied", "IP", "Connection to  port 443 denied"),
        ("traffic to 52.12.40.8:443 dropped", "IP", "traffic to :443 dropped"),
        ("destination 52.12.40.8 refused", "IP", "destination  refused"),
        ('{"source_ip": "52.12.40.8"}', "IP", '{"source_ip": ""}'),
    ],
)
def test_private_values_the_first_patterns_missed(text: str, label: str, left: str) -> None:
    out, counts = mask_text(text, SECRET)
    assert counts[label] == 1, out
    assert PLACEHOLDER.sub("", out) == left
    assert m(out) == out


@pytest.mark.parametrize(
    "text",
    [
        "password: expired",
        "Password: must be changed",
        "password rotation job: finished",
        "upgraded the gateway to 2.14.0.1",
        "firmware 9.1.120.3 installed",
        "took 200 404 5012 ms",
        "ports 443-8443 and 5012-5090 open",
    ],
)
def test_ordinary_text_that_looks_private_is_left_alone(text: str) -> None:
    assert m(text) == text


@pytest.mark.parametrize("start", [PEM_START, "password:", "password", "+1"])
def test_long_runs_of_spaces_do_not_slow_masking(start: str) -> None:
    began = time.perf_counter()
    m(start + " " * 20_000)
    assert time.perf_counter() - began < 2  # milliseconds; overlapping spaces took over 10 s


def test_a_separate_field_is_masked_by_its_name() -> None:
    data = {
        "password": "correct horse",
        "db_password": ["old horse", "new horse"],
        "api_key": "abc",
        "source_ip": "52.12.40.8",
        "phone": "9876543210",
        "version": "2.14.0.1",
        "tokens": "12",
        "token": None,
    }
    out, counts = mask_json(data, SECRET)
    assert counts == {"SECRET": 4, "IP": 1, "PHONE": 1}
    assert PLACEHOLDER.fullmatch(out["password"]) and PLACEHOLDER.fullmatch(out["source_ip"])
    assert len(set(out["db_password"])) == 2
    assert (out["version"], out["tokens"], out["token"]) == ("2.14.0.1", "12", None)
    assert mask_json(out, SECRET)[0] == out
    # The same address gets the same placeholder in a field and in a message.
    assert out["source_ip"] in m("Connection to 52.12.40.8 port 443 denied")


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


@pytest.mark.parametrize("unit", ["a.", "a-", "-"])
def test_long_text_without_an_address_is_masked_quickly(unit: str) -> None:
    text = unit * (100_000 // len(unit))
    started = time.perf_counter()
    assert mask_text(text, SECRET)[0] == text
    assert time.perf_counter() - started < 2  # milliseconds now; over 10 s when quadratic


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("x" * 80 + "@example.com", ""),  # longer than the standard allows, still private
        ("cc: -customer.one@example.com", "cc: -"),
        ("user=...customer.one@example.com", "user=..."),
    ],
)
def test_unusual_addresses_are_masked_whole(text: str, kept: str) -> None:
    masked, counts = mask_text(text, SECRET)
    assert masked.startswith(f"{kept}<EMAIL_") and masked.endswith(">")
    assert counts["EMAIL"] == 1


def test_an_address_gets_one_placeholder_whatever_stands_before_it() -> None:
    plain = mask_text("customer.one@example.com", SECRET)[0]
    assert mask_text("-customer.one@example.com", SECRET)[0] == f"-{plain}"


HIDDEN = "Zx9kQ2mV7bT4nR8w"


@pytest.mark.parametrize(
    "text",
    [
        # The key name has something in front of it, or is written another way.
        f"DB_PASSWORD={HIDDEN} set",
        f"POSTGRES_PASSWORD: {HIDDEN}",
        f"dbPassword={HIDDEN}",
        f"DB_PASSWORD_PROD={HIDDEN}",
        f"password2={HIDDEN}",
        f"AWS_SECRET_ACCESS_KEY={HIDDEN}",
        f"aws_secret_key={HIDDEN}",
        f"my_token={HIDDEN}",
        f"X-API-Key: {HIDDEN}",
        f"passphrase={HIDDEN}",
        f"AccountName=x;AccountKey={HIDDEN}==;EndpointSuffix=y",
        f"session_id={HIDDEN}",
        f"mysqldump --password {HIDDEN} --all",
        f"tool --db-password {HIDDEN}",
        f"password : {HIDDEN}",
        f"password => '{HIDDEN}'",
        f"<db:password>{HIDDEN}</db:password>",
        f"Authorization: AWS4-HMAC-SHA256 Credential=x/y, Signature={HIDDEN}",
        # Quoted, also as JSON written inside a log message.
        f'{{"dbPassword": "{HIDDEN}"}}',
        f'body={{\\"password\\":\\"{HIDDEN}\\"}}',
        f'password="two words, {HIDDEN}" rejected',
        # Headers, cookies and links.
        f"Authorization: Basic {HIDDEN}==",
        f'"authorization": "Basic {HIDDEN}"',
        f"Cookie: theme=dark; sid={HIDDEN}; lang=en",
        f"Set-Cookie: sid={HIDDEN}; Path=/; HttpOnly",
        f"GET https://files.example.com/a?sig={HIDDEN}&v=1",
        f"GET /a?X-Amz-Signature={HIDDEN}",
        f"redis://:{HIDDEN}@cache:6379/0",
        f"amqp://app:p@{HIDDEN}@queue:5672",
        # Key formats, in pieces so that no scanner takes them for real ones.
        "charge with sk_" + f"live_{HIDDEN}{HIDDEN}",
        "push with github_" + f"pat_{HIDDEN}_{HIDDEN}",
        "clone with gl" + f"pat-{HIDDEN}1234",
        "key sk-" + f"ant-api03-abcdefgh_{HIDDEN}",
        "oauth ya29" + f".{HIDDEN}{HIDDEN}",
        # A value that looks like one of our own codes is still a password.
        f"password=WINTER-2024{HIDDEN}",
    ],
)
def test_common_secret_formats_are_masked(text: str) -> None:
    out, counts = mask_text(text, SECRET)
    assert HIDDEN not in out and counts.total() >= 1, out
    assert m(out) == out


def test_a_password_written_like_an_error_code_is_masked() -> None:
    assert "WINTER-2024" not in m("password=WINTER-2024 rejected with VPN-4012")
    assert m("password=WINTER-2024 rejected with VPN-4012").endswith(" rejected with VPN-4012")


def test_only_the_secret_is_replaced() -> None:
    def left(text: str) -> str:
        """What stays readable."""
        return PLACEHOLDER.sub("<>", m(text))

    assert left(f"DB_PASSWORD={HIDDEN} for db-1") == "DB_PASSWORD=<> for db-1"
    assert left(f"redis://:{HIDDEN}@cache:6379/0") == "redis://<>@cache:6379/0"
    assert left(f"Authorization: Basic {HIDDEN} 401") == "Authorization: Basic <> 401"
    assert left(f"Cookie: a=b; sid={HIDDEN} status=401") == "Cookie: <> status=401"
    assert left(f"/a?sig={HIDDEN}&v=1") == "/a?sig=<>&v=1"
    assert left(f'{{"dbPassword": "{HIDDEN}", "n": 1}}') == '{"dbPassword": "<>", "n": 1}'


@pytest.mark.parametrize(
    "text",
    [
        "max_tokens=5000 token_count=4100 token_type=bearer",
        "password_length=12345 password_policy=strict1",
        "one-time-password expired for the VPN",
        "refresh token: expired",
        "basic authentication failed 3 times",
        "authorization: denied by policy 4012",
        "cookie: missing",
        "session 4417 closed after 5000 ms",
        "monkey=banana1 keyboard=qwerty1 hotkey=ctrl",
        "GET /search?q=signature&page=2",
        "http://proxy-01:8080/status 502",
        'config: {"password": "", "user": "svc-backup"}',
    ],
)
def test_ordinary_text_near_the_new_formats_is_left_alone(text: str) -> None:
    assert m(text) == text


def test_fields_are_masked_whatever_stands_before_the_key() -> None:
    names = ["dbPassword", "AWS_SECRET_ACCESS_KEY", "x-api-key", "sessionId", "DB_PASSWORD_PROD"]
    out, _ = mask_json(dict.fromkeys(names, "abc"), SECRET)
    assert all(PLACEHOLDER.fullmatch(value) for value in out.values()), out
    kept = {"token_type": "bearer", "password_policy": "strict"}
    assert mask_json(kept, SECRET)[0] == kept


@pytest.mark.parametrize(
    "unit",
    [
        "token:",
        "password",
        "secret_",
        "--",
        "--a-",
        "cookie:",
        "cookie:a=b;",
        "://",
        "://a:",
        "?sig=",
    ],
)
def test_repeated_keys_do_not_slow_masking(unit: str) -> None:
    text = unit * (40_000 // len(unit))
    started = time.perf_counter()
    m(text)
    assert time.perf_counter() - started < 2
