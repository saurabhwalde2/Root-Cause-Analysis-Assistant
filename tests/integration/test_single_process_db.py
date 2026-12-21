"""Only one API process may use a database: its run and review locks live in memory."""

import pytest

from rca.config import Settings
from rca.db.pool import AlreadyRunning, claim_database

pytestmark = pytest.mark.integration


def test_a_second_api_process_is_refused_until_the_first_ends(
    settings: Settings, require_db: None
) -> None:
    first = claim_database(settings)
    try:
        with pytest.raises(AlreadyRunning, match="another API process"):
            claim_database(settings, wait_s=0.3)
    finally:
        first.close()
    claim_database(settings, wait_s=5).close()  # free again as soon as the first is gone
