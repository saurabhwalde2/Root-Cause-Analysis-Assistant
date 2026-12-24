"""Accounts and sign-ins: who is asking, and whether they may see an incident.

A member sees the incidents they created or are assigned to; a lead sees all of them and is the
only one who assigns incidents, decides on learned fixes and manages accounts. Passwords are kept
as salted scrypt hashes and session tokens as SHA-256 hashes, so neither can be read back.
"""

import base64
import hashlib
import hmac
import logging
import os
import secrets
import threading
from dataclasses import dataclass

from rca.db.repositories import Repository
from rca.services.rca_service import Conflict, NotFound

log = logging.getLogger(__name__)
SESSION_HOURS = 12
# Names already in the history for something that is not a person.
RESERVED = {"local-user", "rca-eval", "rca-user", "rca-kb-learn"}
# scrypt cost: about 32 MB and under a second per password. Stored with each hash, so it can be
# raised later without breaking older ones.
_LOG_N, _R, _P = 15, 8, 3
# Each hash holds 32 MB, so a burst of sign-ins must not run them all at once.
_HASHING = threading.BoundedSemaphore(4)


class NotSignedIn(PermissionError):
    """No sign-in, one that has ended, or a wrong username or password."""


class NotAllowed(PermissionError):
    """Signed in, but not allowed: only a lead may do this, or the current password is wrong."""


@dataclass(frozen=True)
class User:
    """Whoever sent the request."""

    username: str
    role: str

    @property
    def is_lead(self) -> bool:
        """True for a lead, who may see and do everything."""
        return self.role == "lead"

    @property
    def viewer(self) -> str | None:
        """What the repository filters incidents by: the username, or None for a lead."""
        return None if self.is_lead else self.username


def _scrypt(password: str, salt: bytes, log_n: int, r: int, p: int) -> bytes:
    """The raw scrypt hash."""
    with _HASHING:
        return hashlib.scrypt(
            password.encode(), salt=salt, n=2**log_n, r=r, p=p, maxmem=256 * 2**log_n * r
        )


def hash_password(password: str) -> str:
    """A salted hash to store, with its cost settings: scrypt$log2(n)$r$p$salt$hash."""
    salt = os.urandom(16)
    digest = _scrypt(password, salt, _LOG_N, _R, _P)
    parts = (base64.b64encode(value).decode() for value in (salt, digest))
    return "$".join(["scrypt", str(_LOG_N), str(_R), str(_P), *parts])


def password_matches(password: str, stored: str) -> bool:
    """True if `password` is the one behind the `stored` hash."""
    _, log_n, r, p, salt, digest = stored.split("$")
    actual = _scrypt(password, base64.b64decode(salt), int(log_n), int(r), int(p))
    return hmac.compare_digest(actual, base64.b64decode(digest))


def _token_hash(token: str) -> str:
    """What the database keeps of a session token."""
    return hashlib.sha256(token.encode()).hexdigest()


class Accounts:
    """Registering, signing in and out, and what a lead may change about an account."""

    def __init__(self, repo: Repository) -> None:
        """Keep the repository, and a hash to compare with when a username is unknown."""
        self.repo = repo
        self._nobody = f"scrypt${_LOG_N}${_R}${_P}$" + "$".join(
            base64.b64encode(os.urandom(size)).decode() for size in (16, 64)
        )

    def register(self, username: str, password: str) -> dict:
        """Create a member account; raises Conflict if the username is taken."""
        if username in RESERVED or not self.repo.create_user(username, hash_password(password)):
            raise Conflict("that username is taken; please choose another one")
        log.info("account created")
        return {"username": username, "role": "member"}

    def sign_in(self, username: str, password: str) -> str:
        """Start a session and return its token.

        Raises NotSignedIn, with the same words and after the same work, whether the username or
        the password is wrong or the account is switched off.
        """
        stored = self.repo.password_hash(username)
        matches = password_matches(password, stored or self._nobody)
        token = secrets.token_urlsafe(32)
        if not (
            stored
            and matches
            and self.repo.start_session(_token_hash(token), username, SESSION_HOURS)
        ):
            # An unknown name is left out: it may be a password typed into the wrong field.
            log.warning("sign-in refused for %s", username if stored else "an unknown account")
            raise NotSignedIn("the username or password is not right")
        return token

    def user_for(self, token: str) -> User:
        """Who a session token belongs to; raises NotSignedIn if it is missing or has ended."""
        found = self.repo.session_user(_token_hash(token)) if token else None
        if found is None:
            raise NotSignedIn("please sign in")
        return User(**found)

    def sign_out(self, token: str) -> None:
        """End a session; an unknown token changes nothing."""
        self.repo.end_session(_token_hash(token))

    def change_password(self, username: str, token: str, current: str, new: str) -> None:
        """Set a new password and end the person's other sessions; `token` is this one.

        Raises NotAllowed if `current` is not the password.
        """
        if not password_matches(current, self.repo.password_hash(username) or self._nobody):
            log.warning("password change refused")
            raise NotAllowed("the current password is not right")
        self.repo.set_password(username, hash_password(new), keep=_token_hash(token))
        log.info("password changed")

    def list_users(self) -> list[dict]:
        """Every account, by name."""
        return self.repo.list_users()

    def change_user(self, username: str, role: str | None, active: bool | None, by: str) -> dict:
        """Change a role or switch an account on or off, recorded with `by`; return the account.

        Raises Conflict if no active lead would be left, and NotFound for an unknown account.
        """
        if not self.repo.change_user(username, role, active, by):
            raise Conflict("the last lead has to stay one; make someone else a lead first")
        for user in self.repo.list_users():
            if user["username"] == username:
                log.info("account changed")
                return user
        raise NotFound(f"there is no account called {username}")
