"""The sign-in and register pages and their cookie, over a fake API."""

import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from rca.ui import sign_in

PASSWORD = "a long test password"
FORM = {"username": "ops-1", "password": PASSWORD}
HTML = {"accept": "text/html"}


class Answer:
    """One API answer."""

    def __init__(self, status_code: int, body: dict) -> None:
        """A status and a JSON body."""
        self.status_code = status_code
        self._body = body

    def json(self) -> dict:
        """The body."""
        return self._body


@pytest.fixture
def pages(monkeypatch) -> tuple[TestClient, dict, list]:
    """The pages in front of a stand-in for the app, the API's answers, and what it was sent."""
    answers = {
        "/register": Answer(201, {}),
        "/sign-in": Answer(200, {"token": "tok", "expires_in_s": 60}),
        "/sign-out": Answer(204, {}),
    }
    sent: list[tuple[str, dict | None, str]] = []

    async def ask(path: str, body: dict | None = None, token: str = "") -> Answer | None:
        sent.append((path, body, token))
        return answers[path]

    monkeypatch.setattr(sign_in, "_ask_api", ask)
    inside = Route("/{rest:path}", lambda request: PlainTextResponse("inside"))
    app = Starlette(routes=[*sign_in.ROUTES, inside], middleware=[Middleware(sign_in.SendToSignIn)])
    return TestClient(app, follow_redirects=False), answers, sent


def test_a_page_without_the_cookie_leads_to_sign_in_and_back(pages) -> None:
    client, _, _ = pages
    away = client.get("/dashboard?incident=INC-5001", headers=HTML)
    assert away.status_code == 303
    assert away.headers["location"] == "/sign-in?next=%2Fdashboard%3Fincident%3DINC-5001"
    back = client.post(away.headers["location"], data=FORM)
    assert back.status_code == 303
    assert back.headers["location"] == "/dashboard?incident=INC-5001"
    cookie = back.headers["set-cookie"].lower()
    assert "rca_session=tok" in cookie and "httponly" in cookie and "samesite=lax" in cookie
    assert client.get("/dashboard", headers=HTML).text == "inside"


def test_every_page_refuses_framing_and_the_forms_keep_their_stricter_policy(pages) -> None:
    client, _, _ = pages
    redirect = client.get("/", headers=HTML)
    form = client.get("/sign-in", headers=HTML)
    client.cookies.set("rca_session", "tok")
    for answer in (redirect, form, client.get("/", headers=HTML), client.get("/static/app.js")):
        assert answer.headers["x-content-type-options"] == "nosniff"
        assert answer.headers["referrer-policy"] == "same-origin"
        assert answer.headers.get_list("content-security-policy") == [
            sign_in.HEADERS["Content-Security-Policy"]
            if answer is form
            else "frame-ancestors 'none'"
        ]


@pytest.mark.parametrize(
    "target", ["https://evil.example", "//evil.example", "/\\evil.example", "/a\nb", ""]
)
def test_signing_in_never_leads_to_another_site(pages, target) -> None:
    client, _, _ = pages
    answer = client.post("/sign-in", params={"next": target}, data=FORM)
    assert answer.headers["location"] == "/"


def test_registering_checks_the_form_then_signs_in(pages) -> None:
    client, _, sent = pages
    good = FORM | {"again": PASSWORD}
    for change, words in (
        ({"username": "a b"}, "3 to 40"),
        ({"password": "short", "again": "short"}, "12 to 200"),
        ({"again": "something else"}, "different"),
    ):
        refused = client.post("/register", data=good | change)
        assert refused.status_code == 422 and words in refused.text
        assert PASSWORD not in refused.text
    assert sent == []
    assert client.post("/register", data=good).status_code == 303
    assert [path for path, _, _ in sent] == ["/register", "/sign-in"]


def test_a_refusal_is_shown_with_the_typed_name_escaped(pages) -> None:
    client, answers, _ = pages
    answers["/sign-in"] = Answer(401, {"error": "the username or password is not right"})
    refused = client.post("/sign-in", data=FORM | {"username": '"><b>x'})
    assert "The username or password is not right." in refused.text
    assert "<b>x" not in refused.text and "set-cookie" not in refused.headers
    answers["/sign-in"] = None
    assert "not answering" in client.post("/sign-in", data=FORM).text


def test_a_form_from_another_site_or_too_large_is_refused(pages) -> None:
    client, _, sent = pages
    own = {"origin": "http://testserver"}
    foreign = client.post("/sign-in", data=FORM, headers={"origin": "https://evil.example"})
    large = client.post("/sign-in", data=FORM | {"x": "y" * 20_000}, headers=own)
    assert foreign.status_code == large.status_code == 400 and sent == []
    assert client.post("/sign-in", data=FORM, headers=own).status_code == 303


def test_signing_out_ends_the_session_and_drops_the_cookie(pages) -> None:
    client, _, sent = pages
    client.cookies.set("rca_session", "tok")
    left = client.post("/sign-out", headers={"origin": "http://testserver"})
    assert left.status_code == 303 and left.headers["location"] == "/sign-in"
    assert "max-age=0" in left.headers["set-cookie"].lower()
    assert sent == [("/sign-out", None, "tok")]


def test_a_link_or_a_form_of_another_site_does_not_sign_out(pages) -> None:
    client, _, sent = pages
    client.cookies.set("rca_session", "tok")
    link = client.get("/sign-out", headers=HTML)
    form = client.post("/sign-out", headers={"origin": "https://evil.example"})
    for answer in (link, form):
        assert answer.status_code == 303 and answer.headers["location"] == "/"
        assert "set-cookie" not in answer.headers
    assert sent == []


@pytest.mark.parametrize("answer", [None, Answer(429, {}), Answer(500, {})], ids=["down", 429, 500])
def test_a_sign_out_the_api_did_not_confirm_says_so(pages, answer) -> None:
    client, answers, _ = pages
    client.cookies.set("rca_session", "tok")
    answers["/sign-out"] = answer
    left = client.post("/sign-out")
    assert left.status_code == 503 and "may still be open" in left.text
    assert "max-age=0" in left.headers["set-cookie"].lower()


def test_signing_out_of_a_session_that_has_ended_is_no_problem(pages) -> None:
    client, answers, _ = pages
    client.cookies.set("rca_session", "tok")
    answers["/sign-out"] = Answer(401, {})
    assert client.post("/sign-out").headers["location"] == "/sign-in"
