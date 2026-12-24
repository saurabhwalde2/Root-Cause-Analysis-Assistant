"""`rca-user`: the account changes that need the owner's database password (runs as rca_owner).

uv run rca-user make-lead <username>          the first lead, after registering on the page
uv run rca-user reset-password <username>     asks for the new password without showing it
docker compose --profile seed run --rm seed rca-user make-lead <username>     (Docker)
"""

import argparse
import getpass
import sys

from pydantic import SecretStr, ValidationError

from rca.config import get_settings
from rca.db.pool import connect
from rca.db.repositories import Repository
from rca.schemas.api import Registration
from rca.services.accounts import Accounts, hash_password
from rca.services.rca_service import NotFound


def main(argv: list[str] | None = None) -> None:
    """Entry point for `rca-user`."""
    parser = argparse.ArgumentParser(prog="rca-user", description="Manage accounts.")
    parser.add_argument("action", choices=["make-lead", "reset-password"])
    parser.add_argument("username", type=lambda text: text.strip().lower())
    args = parser.parse_args(argv)
    repo = Repository(lambda: connect(get_settings(), "owner", autocommit=True))
    unknown = f"rca-user: there is no account called {args.username}; register on the page first"
    if args.action == "make-lead":
        try:
            Accounts(repo).change_user(args.username, "lead", True, "rca-user")
        except NotFound:
            sys.exit(unknown)
        print(f"rca-user: {args.username} is now a lead")
        return
    password = getpass.getpass("New password: ")
    if password != getpass.getpass("The same again: "):
        sys.exit("rca-user: the two passwords are different; nothing was changed")
    try:
        Registration(username=args.username, password=SecretStr(password))
    except ValidationError:
        sys.exit("rca-user: a password has 12 to 200 characters; nothing was changed")
    if not repo.set_password(args.username, hash_password(password)):
        sys.exit(unknown)
    print(f"rca-user: the password of {args.username} is changed, and they are signed out")


if __name__ == "__main__":
    main()
