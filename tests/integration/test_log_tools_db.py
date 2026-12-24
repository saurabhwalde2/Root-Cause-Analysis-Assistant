"""The log tools' row caps against the seeded database: a cut result says so."""

from datetime import UTC, datetime, timedelta

import pytest

from rca.schemas.tools import DeployEventsArgs, ErrorSummaryArgs, FailingSpansArgs
from rca.tools import log_tools

pytestmark = pytest.mark.integration


@pytest.fixture
def busy_window(connect_as):
    """A read-only connection and a 3-hour window around the first coded error."""
    conn = connect_as("agent_ro")
    first = conn.execute(
        "SELECT min(ts) FROM app.log_events WHERE level = 'ERROR' AND error_code IS NOT NULL"
    ).fetchone()[0]
    if first is None:
        pytest.skip("no dataset loaded (run rca-seed)")
    return conn, {"start": first - timedelta(minutes=30), "end": first + timedelta(hours=2)}


def test_error_summary_is_marked_truncated_only_when_its_cap_is_hit(busy_window, monkeypatch):
    conn, window = busy_window
    args = ErrorSummaryArgs(**window)
    full = log_tools.get_error_summary(args, conn, baseline_min=120)
    relevant = [cluster for cluster in full.clusters if not cluster.benign]
    assert not full.truncated and len(relevant) >= 2

    monkeypatch.setattr(log_tools, "CLUSTER_LIMIT", 1)
    cut = log_tools.get_error_summary(args, conn, baseline_min=120)
    assert cut.truncated and len(cut.clusters) == 1
    assert not cut.clusters[0].benign  # benign noise is the first to be dropped


def test_a_cut_error_summary_keeps_the_earliest_and_the_loudest_group(connect_as, monkeypatch):
    conn = connect_as("owner", autocommit=False)  # rolled back below
    service = conn.execute("SELECT min(service_id) FROM app.services").fetchone()[0]
    start = datetime(2001, 1, 1, tzinfo=UTC)  # no dataset reaches back this far
    groups = [("ORD-7001", 2, 0), ("ORD-7002", 3, 60), ("ORD-7003", 4, 120), ("PAY-7004", 50, 180)]
    monkeypatch.setattr(log_tools, "CLUSTER_LIMIT", 2)
    try:
        for code, count, offset in groups:
            conn.execute(
                "INSERT INTO app.log_events (ts, service_id, level, error_code, message) "
                "SELECT %s, %s, 'ERROR', %s, 'failed' FROM generate_series(1, %s)",
                (start + timedelta(seconds=offset), service, code, count),
            )
        args = ErrorSummaryArgs(start=start, end=start + timedelta(hours=1))
        cut = log_tools.get_error_summary(args, conn, baseline_min=120)
    finally:
        conn.rollback()
    assert cut.truncated
    assert [cluster.error_code for cluster in cut.clusters] == ["ORD-7001", "PAY-7004"]


def test_failing_spans_are_marked_truncated_when_their_cap_is_hit(busy_window, monkeypatch):
    conn, window = busy_window
    args = FailingSpansArgs(**window)
    full = log_tools.get_failing_spans(args, conn, latency_k=3.0, baseline_min=120)
    assert not full.truncated and len(full.spans) >= 2
    assert not any(log_tools.ERROR_CODES[s.error_code].benign for s in full.spans if s.error_code)

    monkeypatch.setattr(log_tools, "SPAN_LIMIT", 1)
    cut = log_tools.get_failing_spans(args, conn, latency_k=3.0, baseline_min=120)
    assert cut.truncated and [s.log_id for s in cut.spans] == [full.spans[0].log_id]


def test_deploy_events_keep_the_latest_when_capped(connect_as, monkeypatch):
    conn = connect_as("agent_ro")
    span = conn.execute("SELECT min(ts), max(ts) FROM app.change_events").fetchone()
    if span[0] is None or span[0] == span[1]:
        pytest.skip("not enough change events loaded")
    end = min(span[1], span[0] + timedelta(hours=6))
    args = DeployEventsArgs(start=span[0], end=end)
    full = log_tools.get_deploy_events(args, conn)
    if len(full) < 2:
        pytest.skip("fewer than two changes in one 6-hour window")
    monkeypatch.setattr(log_tools, "DEPLOY_LIMIT", 1)
    assert log_tools.get_deploy_events(args, conn) == full[-1:]
