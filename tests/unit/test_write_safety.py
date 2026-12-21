"""Writes that must land together: Repository.transaction and the nodes that use it, with fake
connections (no database)."""

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from tests.agent_fakes import make_settings

from rca.db.repositories import Repository
from rca.orchestration import nodes

RUN_ID = "00000000-0000-4000-8000-000000000001"


class FakeConnection:
    """Records each statement with the connection that ran it, and transaction boundaries."""

    def __init__(self, number: int, log: list[tuple[int, str]]) -> None:
        """Connection `number`, writing to the shared `log`."""
        self.number = number
        self.log = log

    def execute(self, sql: str, params: Any = None) -> SimpleNamespace:
        """Record the statement; return a cursor with no rows."""
        self.log.append((self.number, sql.split()[0]))
        return SimpleNamespace(description=None, fetchall=list)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Record BEGIN, then COMMIT or ROLLBACK."""
        self.log.append((self.number, "BEGIN"))
        try:
            yield
        except BaseException:
            self.log.append((self.number, "ROLLBACK"))
            raise
        self.log.append((self.number, "COMMIT"))


@pytest.fixture
def repo_and_log() -> tuple[Repository, list[tuple[int, str]]]:
    """A Repository over a factory that opens a new numbered connection per call."""
    log: list[tuple[int, str]] = []
    opened = iter(range(1, 100))

    @contextmanager
    def connect() -> Iterator[FakeConnection]:
        yield FakeConnection(next(opened), log)

    return Repository(connect), log


def review(repo: Repository) -> None:
    """Store a plain approval; it opens its own transaction (review and step verdicts)."""
    repo.insert_review(RUN_ID, "approved", None, None, None, "local-user")


def test_writes_outside_a_transaction_each_get_their_own_connection(repo_and_log) -> None:
    repo, log = repo_and_log
    review(repo)
    review(repo)
    assert log == [
        (1, "BEGIN"),
        (1, "INSERT"),
        (1, "COMMIT"),
        (2, "BEGIN"),
        (2, "INSERT"),
        (2, "COMMIT"),
    ]


def test_writes_inside_a_transaction_share_one_connection_and_commit_once(repo_and_log) -> None:
    repo, log = repo_and_log
    with repo.transaction():
        review(repo)
        with repo.transaction():  # nested: joins the open transaction
            repo.finish_run(RUN_ID, "completed", "fallback", deterministic=False)
    review(repo)
    first = [(1, "BEGIN"), (1, "INSERT"), (1, "UPDATE"), (1, "COMMIT")]
    assert log == [*first, (2, "BEGIN"), (2, "INSERT"), (2, "COMMIT")]


def test_a_failure_inside_a_transaction_rolls_back_and_frees_the_connection(
    repo_and_log,
) -> None:
    repo, log = repo_and_log
    with pytest.raises(RuntimeError), repo.transaction():
        review(repo)
        raise RuntimeError("crash between the two writes")
    review(repo)
    assert log == [
        (1, "BEGIN"),
        (1, "INSERT"),
        (1, "ROLLBACK"),
        (2, "BEGIN"),
        (2, "INSERT"),
        (2, "COMMIT"),
    ]


class NodeRepo:
    """Records the node's repository calls, marking transaction boundaries."""

    def __init__(self, review_stored: bool = False) -> None:
        """`review_stored` says whether the human_review step is already in the database."""
        self.calls: list[str] = []
        self.review_stored = review_stored

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Mark the start and end of the transaction."""
        self.calls.append("begin")
        yield
        self.calls.append("commit")

    def save_report(self, *args: Any) -> None:
        """Record the call."""
        self.calls.append("save_report")

    def finish_run(self, *args: Any, **kwargs: Any) -> None:
        """Record the call."""
        self.calls.append("finish_run")

    def has_review_step(self, run_id: str) -> bool:
        """Whether the review was stored by an earlier attempt."""
        return self.review_stored

    def insert_review(self, *args: Any) -> None:
        """Record the call."""
        self.calls.append("insert_review")

    def start_step(self, *args: Any) -> int:
        """Record the call."""
        self.calls.append("start_step")
        return 1

    def finish_step(self, *args: Any, **kwargs: Any) -> None:
        """Record the call."""
        self.calls.append("finish_step")


@pytest.fixture
def node_deps(monkeypatch) -> SimpleNamespace:
    """Deps over a NodeRepo; the report and review reasons are stubbed out."""
    report = SimpleNamespace(model_dump=lambda mode: {}, deterministic=False)
    monkeypatch.setattr(nodes, "final_report", lambda state: report)
    monkeypatch.setattr(nodes, "review_reasons", lambda state, threshold: ["low confidence"])
    monkeypatch.setattr(nodes, "interrupt", lambda payload: {"decision": "approved"})
    return SimpleNamespace(repo=NodeRepo(), settings=make_settings())


def test_finalize_saves_the_report_and_closes_the_run_in_one_transaction(node_deps) -> None:
    nodes.finalize_node(SimpleNamespace(run_id=RUN_ID), node_deps)
    assert node_deps.repo.calls == ["begin", "save_report", "finish_run", "commit"]


def test_review_is_stored_with_its_step_in_one_transaction(node_deps) -> None:
    nodes.human_review_node(SimpleNamespace(run_id=RUN_ID), node_deps)
    assert node_deps.repo.calls == [
        "save_report",
        "begin",
        "insert_review",
        "start_step",
        "finish_step",
        "commit",
    ]


def test_review_node_run_again_after_a_crash_does_not_store_the_review_twice(node_deps) -> None:
    node_deps.repo.review_stored = True
    result = nodes.human_review_node(SimpleNamespace(run_id=RUN_ID), node_deps)
    assert node_deps.repo.calls == ["save_report", "begin", "commit"]
    assert result["review"].decision == "approved"  # the graph still gets the decision
