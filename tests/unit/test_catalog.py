"""The service catalog file: its checks, and the app started with a catalog of its own."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from rca.taxonomy import CatalogError, ServiceId, active_services, dependency_depth, load_catalog

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "config" / "examples" / "catalog.toml"
SERVICE = '[[services]]\nid = "a-service"\ntier = "core"\nowner_team = "team-a"\n'
CODE = '[[error_codes]]\ncode = "AB-1234"\nservice = "a-service"\nmeaning = "broken"\n'


def run_with_example(code: str) -> subprocess.CompletedProcess[str]:
    """Run `code` in a new process that uses the example catalog."""
    return subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "RCA_CATALOG": str(EXAMPLE)},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_the_demo_catalog_keeps_its_depths() -> None:
    assert len(ServiceId) == 28
    assert active_services() == tuple(ServiceId)
    assert dependency_depth(ServiceId.KAFKA_BROKER) == 2
    assert dependency_depth(ServiceId.NOTIFICATION_SERVICE) == 3  # one below the broker


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "lists no services"),
        ("not toml", "catalog"),
        (SERVICE + SERVICE, "listed twice"),
        (SERVICE.replace("core", "middle"), "tier must be one of"),
        (SERVICE.replace('owner_team = "team-a"\n', ""), "owner_team is missing"),
        (SERVICE.replace("a-service", "A Service"), "lower-case letters"),
        (SERVICE + 'depends_on = ["missing"]\n', "unknown service 'missing'"),
        (SERVICE + 'depends_on = "a-service"\n', "depends_on must be a list"),
        (SERVICE + 'owner = "x"\n', "unknown field 'owner'"),
        (SERVICE + CODE.replace("AB-1234", "E42"), "2 to 6 capitals"),
        (SERVICE + CODE + 'points_to = "missing"\n', "unknown service 'missing'"),
        (SERVICE + CODE + CODE, "listed twice"),
        (SERVICE + "[[error_code]]\n", "only [[services]] and [[error_codes]]"),
    ],
)
def test_a_wrong_catalog_is_refused_with_the_reason(
    tmp_path: Path, text: str, problem: str
) -> None:
    path = tmp_path / "catalog.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(CatalogError) as caught:
        load_catalog(path)
    assert problem in str(caught.value)


def test_the_app_runs_with_another_catalog() -> None:
    done = run_with_example(
        "import json, rca.api.main, rca.ui.paste_view, rca.ui.review_view, rca.importing.cli\n"
        "from rca.schemas.tools import QueryLogsArgs\n"
        "import rca.taxonomy as t\n"
        "print(json.dumps({'depths': {s: t.dependency_depth(s) for s in t.ServiceId},"
        " 'offered': rca.ui.paste_view.SERVICES,"
        " 'tool': QueryLogsArgs.model_json_schema()['$defs']['ServiceId']['enum']}))"
    )
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout.splitlines()[-1])
    assert seen["depths"] == {
        "web-shop": 0,
        "payment-api": 1,
        "payments-db": 2,
        "card-provider": 2,
        "night-reports": 0,  # no edge service leads to it
        "old-billing": 0,
        "unlisted-system": 0,
    }
    assert "old-billing" not in seen["offered"] and "old-billing" in seen["tool"]


def test_the_demo_generator_refuses_another_catalog() -> None:
    done = run_with_example("import rca.data_gen.cli")
    assert done.returncode != 0
    assert "the demo data needs the demo catalog" in done.stderr
