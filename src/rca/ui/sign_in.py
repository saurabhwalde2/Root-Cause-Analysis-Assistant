"""The sign-in and register pages, and the cookie that keeps a person signed in.

Plain HTML pages, because Streamlit itself cannot set a cookie that scripts are unable to read.
The API checks the password and hands out the session token; this module only moves the token
into the cookie. Every page after that sends it to the API, which checks it on each request.
"""

import html
import re
from urllib.parse import parse_qs, quote, urlsplit

import httpx
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from rca.ui.api_client import API, COOKIE, TIMEOUT_S
from rca.ui.style import INK, LINE, LOGO, MUTED, TEAL

MAX_FORM_BYTES = 10_000
USERNAME = re.compile(r"^[A-Za-z0-9._-]{3,40}$")  # as the API checks it (schemas/api.py)
MIN_PASSWORD, MAX_PASSWORD = 12, 200
UNREACHABLE = "The app's server is not answering. Please try again in a minute."
NOT_CONFIRMED = (
    "You are signed out in this browser, but the app's server did not confirm it. "
    "Your session may still be open there until it expires."
)
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
        "frame-ancestors 'none'; base-uri 'none'"
    ),
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
}
# On every other page and file. Streamlit needs its own scripts and styles, so only framing is
# restricted there; untrusted text is shown as plain text in any case.
PAGE_HEADERS = {
    "Content-Security-Policy": "frame-ancestors 'none'",
    "Referrer-Policy": HEADERS["Referrer-Policy"],
    "X-Content-Type-Options": HEADERS["X-Content-Type-Options"],
}
_CSS = f"""
body {{margin: 0; min-height: 100vh; display: grid; place-items: center; background: #F6F7F9;
  color: {INK}; font: 1rem/1.5 "Segoe UI", system-ui, sans-serif;}}
main {{width: min(22rem, 88vw); padding: 2rem 0;}}
h1 {{font: 600 1.6rem/1.25 Georgia, serif; margin: 1.6rem 0 1rem;}}
label {{display: block; margin: 0 0 1rem;}}
input {{display: block; box-sizing: border-box; width: 100%; margin-top: .25rem; padding: .6rem;
  font: inherit; color: inherit; background: #fff; border: 1px solid {MUTED}; border-radius: 4px;}}
input:focus-visible, button:focus-visible, a:focus-visible {{outline: 3px solid {TEAL};
  outline-offset: 2px;}}
button {{width: 100%; padding: .65rem; font: inherit; font-weight: 600; color: #fff;
  background: {TEAL}; border: 0; border-radius: 4px; cursor: pointer;}}
small {{display: block; color: {MUTED};}}
p {{color: {MUTED};}} a {{color: {TEAL};}}
.problem {{color: #A32020; background: #fff; border: 1px solid {LINE};
  border-left: 4px solid #A32020; padding: .6rem .8rem;}}
"""


def _next_page(value: str) -> str:
    """Where to go after signing in: a page of this app, never another site."""
    safe = value.startswith("/") and not value.startswith("//")
    return value if safe and not re.search(r"[\\\x00-\x20]", value) else "/"


def _page(
    register: bool, then: str, username: str = "", problem: str = "", status: int = 200
) -> HTMLResponse:
    """The sign-in or register form; everything typed is escaped."""
    title = "Register" if register else "Sign in"
    here, other = ("/register", "/sign-in") if register else ("/sign-in", "/register")
    query = "?next=" + quote(then, safe="")
    alert = f'<p class="problem" role="alert">{html.escape(problem)}</p>' if problem else ""
    if register:
        kind, again = (
            "new-password",
            '<label>Password again<input type="password" name="again" required '
            'autocomplete="new-password"></label>',
        )
        name_hint = "<small>3 to 40 letters, numbers, dots, dashes or underscores</small>"
        hint = f"<small>At least {MIN_PASSWORD} characters</small>"
        footer = f'Already registered? <a href="{other}{query}">Sign in</a>'
    else:
        kind, again, name_hint, hint = "current-password", "", "", ""
        footer = (
            f'New here? <a href="{other}{query}">Register</a><br>'
            "Forgot your password? Ask whoever runs the app to reset it."
        )
    body = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{title} · RCA Assistant</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><style>{_CSS}</style></head>
<body><main>{LOGO}<h1>{title}</h1>{alert}
<form method="post" action="{here}{query}">
<label>Username<input name="username" value="{html.escape(username)}" required autofocus
 autocapitalize="none" spellcheck="false" autocomplete="username">{name_hint}</label>
<label>Password<input type="password" name="password" required autocomplete="{kind}">{hint}</label>
{again}<button>{title}</button></form>
<p>{footer}</p></main></body></html>"""
    return HTMLResponse(body, status_code=status, headers=HEADERS)


async def _ask_api(path: str, body: dict | None = None, token: str = "") -> httpx.Response | None:
    """POST to the API; None if it cannot be reached."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
            return await client.post(f"{API}{path}", json=body, headers=headers)
    except httpx.HTTPError:
        return None


def _from_another_site(request: Request) -> bool:
    """True if a page of another site sent this form."""
    origin = request.headers.get("origin")
    return origin is not None and urlsplit(origin).netloc != request.headers.get("host")


async def _form(request: Request) -> dict[str, str] | None:
    """The form's fields, or None if it is too large or not from this site."""
    length = request.headers.get("content-length", "")
    if _from_another_site(request) or not length.isdigit() or int(length) > MAX_FORM_BYTES:
        return None
    fields = parse_qs((await request.body()).decode("utf-8", "replace"), keep_blank_values=True)
    return {name: values[0] for name, values in fields.items()}


def _registration_problem(username: str, password: str, again: str) -> str:
    """What to correct before registering, or an empty string. The API checks the same."""
    if not USERNAME.match(username):
        return "A username has 3 to 40 letters, numbers, dots, dashes or underscores."
    return password_problem(password, again)


def password_problem(password: str, again: str) -> str:
    """What to correct in a new password, or an empty string. The API checks the length too."""
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        return f"A password has {MIN_PASSWORD} to {MAX_PASSWORD} characters."
    return "" if password == again else "The two passwords are different."


def _api_problem(response: httpx.Response | None) -> str:
    """The API's refusal in words for the form."""
    if response is None:
        return UNREACHABLE
    if response.status_code == 422:  # its message names fields, not what to do
        return "The username or password is not right."
    try:
        message = str(response.json()["error"])
    except (ValueError, KeyError):
        return UNREACHABLE
    return message[:1].upper() + message[1:] + "."


async def _enter(request: Request) -> Response:
    """Show the form, or sign in (registering first on /register) and set the cookie."""
    register = request.url.path == "/register"
    then = _next_page(request.query_params.get("next", "/"))
    if request.method != "POST":
        return _page(register, then)
    form = await _form(request)
    if form is None:
        return _page(register, then, problem="Please fill in the form here.", status=400)
    username, password = form.get("username", "").strip(), form.get("password", "")
    credentials = {"username": username, "password": password}
    if register:
        problem = _registration_problem(username, password, form.get("again", ""))
        if problem:
            return _page(register, then, username, problem, 422)
        response = await _ask_api("/register", credentials)
        if response is None or response.status_code != 201:
            return _page(register, then, username, _api_problem(response), 409)
    response = await _ask_api("/sign-in", credentials)
    if response is None or response.status_code != 200:
        return _page(False, then, username, _api_problem(response), 401)
    session = response.json()
    entered = RedirectResponse(then, status_code=303, headers=HEADERS)
    entered.set_cookie(
        COOKIE,
        session["token"],
        max_age=session["expires_in_s"],
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
    )
    return entered


async def _leave(request: Request) -> Response:
    """End the session in the API, drop the cookie and show the sign-in page.

    A link, or a form of another site, ends nothing and leads back to the app.
    """
    if request.method != "POST" or _from_another_site(request):
        return RedirectResponse("/", status_code=303, headers=HEADERS)
    left: Response = RedirectResponse("/sign-in", status_code=303, headers=HEADERS)
    token = request.cookies.get(COOKIE)
    if token:
        response = await _ask_api("/sign-out", token=token)
        if response is None or response.status_code not in (204, 401):  # 401: already ended
            left = _page(False, "/", problem=NOT_CONFIRMED, status=503)
    left.delete_cookie(COOKIE, httponly=True, samesite="lax")
    return left


ROUTES = [
    Route("/sign-in", _enter, methods=["GET", "POST"]),
    Route("/register", _enter, methods=["GET", "POST"]),
    Route("/sign-out", _leave, methods=["GET", "POST"]),
]


class SendToSignIn:
    """Sends a browser that opens any page without the cookie to the sign-in page.

    Also adds PAGE_HEADERS to every answer that does not set its own.

    The redirect is only a convenience: a made-up cookie gets past it, and the API then refuses
    every request.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Wrap the Streamlit app."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Redirect, or pass the request on."""

        async def send_protected(message: Message) -> None:
            """Send, adding the headers the answer lacks."""
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in PAGE_HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        if scope["type"] == "http" and "text/html" in Headers(scope=scope).get("accept", ""):
            request = Request(scope)
            own_pages = {route.path for route in ROUTES}
            if request.url.path not in own_pages and not request.cookies.get(COOKIE):
                here = request.url.path + (f"?{request.url.query}" if request.url.query else "")
                target = "/sign-in?next=" + quote(_next_page(here), safe="")
                await RedirectResponse(target, status_code=303)(scope, receive, send_protected)
                return
        await self.app(scope, receive, send_protected)
