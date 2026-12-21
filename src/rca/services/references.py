"""What each reference ID in a run means, so the UI can name it in plain words.

A report cites evidence by ID (`kb:KI-001#c3`, `log:5551`, `chg:CHG-108`). These functions turn
every ID a run mentions into the facts a reader needs: a document's title, type and section, a
log line's time, service and message, a change's service, type and summary. Everything comes
from the run's own step outputs, except log lines, which are read from the log table.

Only IDs the run showed the model are described (the set `agents.solution.citable_refs` builds).
An ID the model made up, or one the verifier rejected, stays a bare ID: looking it up would put
real but unrelated text next to it and make the citation look genuine.
"""

import re
from collections.abc import Callable, Iterable
from typing import Any

from rca.schemas.evidence import REF_ID

_REF = re.compile(rf"\b{REF_ID}")
DOC_TYPE_NAMES = {
    "known_issue": "Known issue",
    "postmortem": "Postmortem",
    "runbook": "Runbook",
    "other": "Document",
    "learned": "Learned fix",
}


def mentioned_refs(run: dict) -> list[str]:
    """Every reference the run's report and correlation mention, in first-seen order."""
    outputs = _outputs(run)
    report = run.get("report") or {}
    texts: list[str] = [*report.get("evidence_refs", []), *report.get("reasoning_steps", [])]
    for alternative in report.get("alternative_hypotheses", []):
        texts += alternative.get("supporting_refs", [])
    texts += [step.get("source_ref") or "" for step in report.get("recommended_fix", [])]
    correlation = outputs.get("correlation") or {}
    texts += [entry["ref_id"] for entry in correlation.get("timeline", [])]
    change = outputs.get("change") or {}  # every change the analyst listed is evidence too
    texts += [f"chg:{candidate['change_id']}" for candidate in change.get("candidates", [])]
    found: list[str] = []
    for text in texts:
        found += _REF.findall(text)
    return list(dict.fromkeys(found))


def describe(run: dict, log_lines: Callable[[list[int]], list[dict]]) -> dict[str, dict]:
    """A plain description for each reference the run could cite; other IDs are left out."""
    outputs = _outputs(run)
    citable = citable_refs(outputs)
    refs = [ref for ref in mentioned_refs(run) if ref in citable]
    described: dict[str, dict] = {}
    described |= _documents(refs, outputs.get("knowledge") or {})
    described |= _changes(refs, outputs.get("change") or {})
    log_ids = [int(ref.removeprefix("log:")) for ref in refs if ref.startswith("log:")]
    for line in log_lines(log_ids) if log_ids else []:
        described[f"log:{line['log_id']}"] = {
            "kind": "log",
            "ts": line["ts"],
            "service": line["service"],
            "level": line["level"],
            "code": line["error_code"],
            "message": line["message"],
        }
    return {ref: described[ref] for ref in refs if ref in described}


def citable_refs(outputs: dict[str, Any]) -> set[str]:
    """The IDs shown to the model in this run, from its step outputs.

    The same set as `agents.solution.citable_refs`, read from stored outputs: the knowledge
    hits and attached Resolution chunk, the correlation timeline, up to three sample lines per
    log cluster, and the change candidates. A step that never ran adds nothing.
    """
    knowledge = outputs.get("knowledge") or {}
    hits = [
        *knowledge.get("hits", []),
        *([knowledge["resolution"]] if knowledge.get("resolution") else []),
    ]
    refs = {f"kb:{hit['chunk_id']}" for hit in hits}
    refs |= {entry["ref_id"] for entry in (outputs.get("correlation") or {}).get("timeline", [])}
    for cluster in (outputs.get("log_findings") or {}).get("clusters", []):
        refs |= {f"log:{log_id}" for log_id in cluster.get("sample_log_ids", [])[:3]}
    refs |= {f"chg:{c['change_id']}" for c in (outputs.get("change") or {}).get("candidates", [])}
    return refs


def _outputs(run: dict) -> dict[str, Any]:
    """The latest output of each kind across the run's steps (a re-run search replaces one)."""
    merged: dict[str, Any] = {}
    for step in run.get("steps", []):
        merged |= step.get("output") or {}
    return merged


def _documents(refs: Iterable[str], knowledge: dict) -> dict[str, dict]:
    """Knowledge-base chunks: document ID, type, title and the section the chunk belongs to."""
    hits = [*knowledge.get("hits", [])]
    if knowledge.get("resolution"):
        hits.append(knowledge["resolution"])
    by_chunk = {hit["chunk_id"]: hit for hit in hits}
    described = {}
    for ref in refs:
        hit = by_chunk.get(ref.removeprefix("kb:")) if ref.startswith("kb:") else None
        if hit is None:
            continue
        described[ref] = {
            "kind": "document",
            "doc_id": hit["doc_id"],
            "doc_type": DOC_TYPE_NAMES.get(hit.get("doc_type", ""), "Document"),
            "title": hit.get("title", hit["doc_id"]),
            "section": _section(hit.get("content", "")),
            "text": _body(hit.get("content", "")),
        }
    return described


def _changes(refs: Iterable[str], change: dict) -> dict[str, dict]:
    """Change events the change analyser listed: service, type, time and summary."""
    by_ref = {f"chg:{c['change_id']}": c for c in change.get("candidates", [])}
    return {
        ref: {
            "kind": "change",
            "change_id": by_ref[ref]["change_id"],
            "service": by_ref[ref]["service"],
            "change_type": by_ref[ref]["change_type"],
            "ts": by_ref[ref]["ts"],
            "summary": by_ref[ref]["summary"],
            "relevance": by_ref[ref]["relevance"],
        }
        for ref in refs
        if ref in by_ref
    }


def _section(content: str) -> str | None:
    """A chunk's section heading: chunks read "[context] title\\nSection: text"."""
    heading, colon, _ = _body(content).partition(":")
    return heading.strip() if colon and len(heading) <= 40 else None


def _body(content: str) -> str:
    """A chunk's text without its context line (an attached Resolution chunk has none)."""
    return content.partition("\n")[2] if "\n" in content else content
