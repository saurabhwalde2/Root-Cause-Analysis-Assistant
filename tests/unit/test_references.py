"""References named in plain words: documents, log lines and changes cited by a run."""

from datetime import UTC, datetime

from rca.agents import solution
from rca.schemas.findings import CorrelationReport, ErrorCluster, LogFindings, TimelineEntry
from rca.schemas.knowledge import ChangeCandidate, ChangeReport, KbHit, KnowledgeResult
from rca.services.references import citable_refs, describe, mentioned_refs
from rca.taxonomy import ServiceId

T0 = datetime(2026, 11, 1, 4, 12, tzinfo=UTC)

KNOWLEDGE = {
    "hits": [
        {
            "chunk_id": "KI-001#c1",
            "doc_id": "KI-001",
            "doc_type": "known_issue",
            "title": "401 spike after signing key rotation without overlap",
            "content": "[known_issue KI-001] 401 spike\nSymptoms: AUTH-4010 failures",
        }
    ],
    "resolution": {
        "chunk_id": "KI-001#c3",
        "doc_id": "KI-001",
        "doc_type": "known_issue",
        "title": "401 spike after signing key rotation without overlap",
        "content": "Resolution: 1. Restore the previous key to the key set.",
    },
}
RUN = {
    "status": "completed",
    "steps": [
        {"output": {"log_findings": {"clusters": [{"sample_log_ids": [5550]}]}}},
        {"output": {"correlation": {"timeline": [{"ref_id": "log:5551"}]}}},
        {
            "output": {
                "change": {
                    "candidates": [
                        {
                            "change_id": "CHG-108",
                            "service": "auth-service",
                            "change_type": "key_rotation",
                            "ts": "2026-11-01T04:10:00Z",
                            "summary": "key_rotation on auth-service",
                            "relevance": "high",
                        }
                    ]
                }
            }
        },
        {"output": {"knowledge": KNOWLEDGE}},
    ],
    "report": {
        "evidence_refs": ["kb:KI-001#c1"],
        "reasoning_steps": ["Rotation just before the errors [chg:CHG-108, log:5550]"],
        "alternative_hypotheses": [],
        "recommended_fix": [{"source_ref": "kb:KI-001#c3"}, {"source_ref": None}],
    },
}


def fake_log_lines(log_ids: list[int]) -> list[dict]:
    """Log rows as the repository returns them."""
    return [
        {
            "log_id": log_id,
            "ts": "2026-11-01T04:12:00Z",
            "service": "auth-service",
            "level": "ERROR",
            "error_code": "AUTH-4010",
            "message": "Could not verify the login token",
        }
        for log_id in log_ids
    ]


def test_every_reference_in_the_report_and_timeline_is_found_once() -> None:
    assert mentioned_refs(RUN) == [
        "kb:KI-001#c1",
        "chg:CHG-108",
        "log:5550",
        "kb:KI-001#c3",
        "log:5551",
    ]


def test_documents_are_named_by_type_title_and_section() -> None:
    described = describe(RUN, fake_log_lines)
    assert described["kb:KI-001#c1"]["doc_type"] == "Known issue"
    assert described["kb:KI-001#c1"]["section"] == "Symptoms"
    assert described["kb:KI-001#c3"]["section"] == "Resolution"  # the attached Resolution chunk
    assert described["kb:KI-001#c1"]["title"].startswith("401 spike")


def test_log_lines_and_changes_are_described() -> None:
    described = describe(RUN, fake_log_lines)
    assert described["log:5550"]["code"] == "AUTH-4010"
    assert described["log:5551"]["service"] == "auth-service"
    assert described["chg:CHG-108"]["change_type"] == "key_rotation"


def test_a_chunk_the_run_never_saw_is_not_described() -> None:
    run = {**RUN, "report": {**RUN["report"], "evidence_refs": ["kb:KI-001#c9"]}}
    assert "kb:KI-001#c9" not in describe(run, fake_log_lines)  # not even as its document


def test_a_log_line_the_model_made_up_is_not_looked_up() -> None:
    looked_up: list[int] = []

    def log_lines(log_ids: list[int]) -> list[dict]:
        """Record which lines were read."""
        looked_up.extend(log_ids)
        return fake_log_lines(log_ids)

    steps = [*RUN["report"]["reasoning_steps"], "Also seen in [log:9999]"]
    run = {**RUN, "report": {**RUN["report"], "reasoning_steps": steps}}
    assert "log:9999" not in describe(run, log_lines)
    assert 9999 not in looked_up


def test_citable_references_match_what_the_solution_agent_shows_the_model() -> None:
    hit = KbHit.model_validate(
        {
            **KNOWLEDGE["hits"][0],
            "category": None,
            "cosine": 0.9,
            "rrf": 0.03,
            "code_match": True,
            "doc_codes": [],
        }
    )
    resolution = hit.model_copy(update={"chunk_id": "KI-001#c3"})
    findings = LogFindings(
        window_start=T0,
        window_end=T0,
        total_events=1,
        error_events=1,
        clusters=[
            ErrorCluster(
                service=ServiceId.AUTH_SERVICE,
                error_code="AUTH-4010",
                count=5,
                first_seen=T0,
                last_seen=T0,
                sample_log_ids=[1, 2, 3, 4],
                sample_message="m",
            )
        ],
    )
    correlation = CorrelationReport(
        origin_service=ServiceId.AUTH_SERVICE,
        origin_share=1.0,
        pattern="single",
        first_error_at=T0,
        timeline=[
            TimelineEntry(ts=T0, service=ServiceId.AUTH_SERVICE, signal="AUTH-4010", ref_id="log:7")
        ],
    )
    knowledge = KnowledgeResult(
        query_text="q", query_codes=[], hits=[hit], resolution=resolution, relevant=True
    )
    candidate = {**RUN["steps"][2]["output"]["change"]["candidates"][0]}
    change = ChangeReport(
        candidates=[ChangeCandidate.model_validate({**candidate, "minutes_before_first_error": 2})]
    )
    models = {
        "log_findings": findings,
        "correlation": correlation,
        "knowledge": knowledge,
        "change": change,
    }
    outputs = {key: model.model_dump(mode="json") for key, model in models.items()}
    expected = solution.citable_refs(findings, correlation, knowledge, change)
    assert citable_refs(outputs) == set(expected)


def test_unknown_references_are_left_out() -> None:
    run = {**RUN, "report": {**RUN["report"], "evidence_refs": ["kb:KI-777#c1"]}}
    assert "kb:KI-777#c1" not in describe(run, fake_log_lines)
