"""Error Correlation (deterministic), including TC-02: the loudest service is not the origin."""

from datetime import UTC, datetime, timedelta

from tests.agent_fakes import FakeTools, make_ctx

from rca.agents import correlation
from rca.schemas.findings import ErrorCluster, LogFindings
from rca.schemas.incident import TimeWindow
from rca.taxonomy import ServiceId
from rca.tools.log_tools import FailingSpan, FailingSpans

T0 = datetime(2026, 11, 2, 10, 41, tzinfo=UTC)
W = TimeWindow(start=T0 - timedelta(minutes=20), end=T0 + timedelta(minutes=20))
FINDINGS = LogFindings(
    window_start=W.start, window_end=W.end, total_events=100, error_events=10, clusters=[]
)
_ids = iter(range(1, 10_000))


def span(
    corr: str,
    service: str,
    ms: int,
    code: str | None = None,
    level: str = "ERROR",
    latency: int | None = None,
    p95: float | None = None,
    msg: str = "",
) -> FailingSpan:
    """A failing span at `ms` milliseconds after T0."""
    return FailingSpan(
        log_id=next(_ids),
        ts=T0 + timedelta(milliseconds=ms),
        service=service,
        level=level,
        error_code=code,
        message=msg,
        correlation_id=corr,
        latency_ms=latency,
        baseline_p95_ms=p95,
    )


def run(spans: list[FailingSpan], untraced: dict | None = None, findings=FINDINGS):
    """Correlate `spans` with fake tools and return the report."""
    data = FailingSpans(spans=spans, untraced_signals=untraced or {})
    return correlation.run(
        findings, make_ctx(FakeTools({"get_failing_spans": data, "get_deploy_events": []}))
    )


def db_pool_cascade(n: int = 10, skew_gateway_ms: int = 0) -> list[FailingSpan]:
    """`n` traces where payment-service fails first and callers echo it."""
    out = []
    for i in range(n):
        c = f"c-{i:012x}"
        base = i * 60_000
        out += [
            span(c, "payment-service", base + 5000, "PAY-4012"),
            span(
                c,
                "order-service",
                base + 5012,
                "ORD-5003",
                msg="The call to payment-service timed out after 5000 ms",
            ),
            span(c, "api-gateway", base + 5025 + skew_gateway_ms, "GW-5020"),
        ]
    return out


def test_origin_is_first_failing_dependency_not_the_gateway() -> None:  # TC-02
    rep = run(db_pool_cascade())
    assert rep.origin_service == ServiceId.PAYMENT_SERVICE
    assert rep.origin_share == 1.0
    assert rep.pattern == "cascading"
    assert rep.timeline[0].service == ServiceId.PAYMENT_SERVICE
    assert rep.timeline[0].ref_id.startswith("log:")


def test_the_report_says_when_the_span_tool_cut_its_result() -> None:
    assert not run(db_pool_cascade()).truncated
    data = FailingSpans(spans=db_pool_cascade(), untraced_signals={}, truncated=True)
    tools = FakeTools({"get_failing_spans": data, "get_deploy_events": []})
    assert correlation.run(FINDINGS, make_ctx(tools)).truncated


def test_clock_skew_within_tolerance_goes_to_the_deeper_service() -> None:
    # gateway timestamp 40 ms *earlier* than payment's (host skew), within the 50 ms tolerance
    rep = run(db_pool_cascade(skew_gateway_ms=-65))
    assert rep.origin_service == ServiceId.PAYMENT_SERVICE


def test_hung_dependency_is_caught_by_latency_before_callers_time_out() -> None:
    spans = []
    for i in range(6):
        c = f"c-{i:012x}"
        b = i * 60_000
        spans += [
            # inventory finishes late (9 s) but should have finished at ~3 x 40 ms
            span(c, "inventory-service", b + 9000, None, level="WARN", latency=9000, p95=40),
            span(
                c,
                "order-service",
                b + 3010,
                "ORD-5003",
                msg="The call to inventory-service timed out after 3000 ms",
            ),
            span(c, "api-gateway", b + 3030, "GW-5020"),
        ]
    rep = run(spans)
    assert rep.origin_service == ServiceId.INVENTORY_SERVICE
    assert any(t.signal == "latency" for t in rep.timeline)


def test_blame_moves_to_a_dependency_that_cannot_log() -> None:
    spans = []
    for i in range(5):
        c = f"c-{i:012x}"
        spans += [
            span(
                c,
                "order-service",
                i * 1000,
                "ORD-5003",
                msg="The call to inventory-service failed: connection refused",
            ),
            span(c, "api-gateway", i * 1000 + 20, "GW-5030"),
        ]
    rep = run(spans, untraced={"inventory-service": 4})  # OOM kills, logged without a trace
    assert rep.origin_service == ServiceId.INVENTORY_SERVICE


def test_external_provider_is_named_via_the_code_that_blames_it() -> None:
    spans = [span(f"c-{i:012x}", "payment-service", i * 1000, "PAY-5041") for i in range(4)]
    assert run(spans).origin_service == ServiceId.EXT_PAYMENT_PROVIDER


def test_two_unrelated_origins_are_multiple_independent() -> None:
    spans = [span(f"c-{i:012x}", "payment-service", i * 1000, "PAY-4012") for i in range(6)]
    spans += [span(f"c-a{i:011x}", "auth-service", i * 1000, "AUTH-4010") for i in range(4)]
    assert run(spans).pattern == "multiple_independent"


def test_no_failing_requests_falls_back_to_loudest_cluster() -> None:
    f = FINDINGS.model_copy(
        update={
            "clusters": [
                ErrorCluster(
                    service=ServiceId.NOTIFICATION_SERVICE,
                    error_code="NOTIF-4301",
                    count=12,
                    first_seen=T0,
                    last_seen=T0,
                    sample_log_ids=[7],
                    sample_message="consumer lag",
                )
            ]
        }
    )
    rep = run([], findings=f)
    assert rep.origin_service == ServiceId.NOTIFICATION_SERVICE
    assert rep.traces_examined == 0 and rep.pattern == "single"


def _quiet(*clusters: tuple[str, str | None, int]) -> LogFindings:
    """Findings with only these (service, code, count) clusters and no failing requests."""
    return FINDINGS.model_copy(
        update={
            "clusters": [
                ErrorCluster(
                    service=ServiceId(service),
                    error_code=code,
                    count=count,
                    first_seen=T0,
                    last_seen=T0,
                    sample_log_ids=[next(_ids)],
                    sample_message="Request to inventory-service succeeded on retry",
                )
                for service, code, count in clusters
            ]
        }
    )


def test_a_quiet_window_with_only_uncoded_warnings_names_no_origin() -> None:
    rep = run([], findings=_quiet(("order-service", None, 9), ("api-gateway", None, 2)))
    assert rep.origin_service is None and rep.pattern == "unclear"
    assert rep.failure_share() == "no request failed and no error code was logged in the window"


def test_benign_codes_alone_name_no_origin() -> None:
    rep = run(
        [], findings=_quiet(("order-service", "ORD-4040", 30), ("auth-service", "AUTH-4012", 5))
    )
    assert rep.origin_service is None


def test_a_coded_fault_wins_over_louder_uncoded_warnings() -> None:
    rep = run(
        [], findings=_quiet(("order-service", None, 40), ("notification-service", "NOTIF-4301", 3))
    )
    assert rep.origin_service == ServiceId.NOTIFICATION_SERVICE
    assert "no user request failed" in rep.failure_share()


def test_failure_share_with_failing_requests_states_the_share() -> None:
    assert run(db_pool_cascade()).failure_share() == "fails first in 100% of 10 failing requests"


def test_hypotheses_carry_no_category_yet() -> None:
    rep = run(db_pool_cascade())
    assert rep.hypotheses and all(h.category.value == "UNKNOWN" for h in rep.hypotheses)
