"""Migration file rules and the POST rate limiter's clock (no database)."""

from pathlib import Path

import pytest

from rca.api.main import PostRateLimiter
from rca.db.migrate import MIGRATIONS_DIR, MigrationError, find_migrations


def write(directory: Path, *names: str) -> None:
    """Create empty migration files with these names."""
    for name in names:
        (directory / name).write_text("SELECT 1;", encoding="utf-8")


def test_migrations_are_returned_in_version_order(tmp_path: Path) -> None:
    write(tmp_path, "0010_later.sql", "0002_first.sql", "0003_next.sql")
    assert [version for version, _ in find_migrations(tmp_path)] == [2, 3, 10]


@pytest.mark.parametrize(
    ("names", "message"),
    [
        (["2_short.sql"], "NNNN_short_name.sql"),
        (["0002_Has-Caps.sql"], "NNNN_short_name.sql"),
        (["0001_baseline.sql"], "version 1 is the baseline"),
        (["0002_one.sql", "0002_two.sql"], "version 2 is also"),
    ],
)
def test_badly_named_or_numbered_files_are_refused(
    tmp_path: Path, names: list[str], message: str
) -> None:
    write(tmp_path, *names)
    with pytest.raises(MigrationError, match=message):
        find_migrations(tmp_path)


def test_the_shipped_migrations_folder_follows_the_rules() -> None:
    find_migrations(MIGRATIONS_DIR)  # raises if a committed file breaks the rules


def test_rate_limiter_allows_the_limit_then_waits_for_the_oldest_to_expire() -> None:
    limiter = PostRateLimiter(per_minute=2)
    assert limiter.wait_s("client", now=0.0) == 0
    assert limiter.wait_s("client", now=10.0) == 0
    assert limiter.wait_s("client", now=20.0) == 40  # the first request leaves the window at 60
    assert limiter.wait_s("other", now=20.0) == 0  # counted per client
    assert limiter.wait_s("client", now=60.0) == 0


def test_rate_limiter_with_no_limit_never_waits() -> None:
    limiter = PostRateLimiter(per_minute=0)
    assert all(limiter.wait_s("client", now=0.0) == 0 for _ in range(1000))
