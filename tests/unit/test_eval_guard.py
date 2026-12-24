"""The held-out test split runs once with the model, from a clean commit (no database, no model)."""

import subprocess
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from tests.agent_fakes import make_settings

from rca.config import Settings
from rca.eval import planted, run_eval


def earlier_runs(monkeypatch, *names: str) -> None:
    """Make eval.results hold these test runs."""
    rows = SimpleNamespace(fetchall=lambda: [(name,) for name in names])
    conn = SimpleNamespace(execute=lambda query: rows)
    monkeypatch.setattr(run_eval, "connect", lambda settings, role: nullcontext(conn))


@pytest.mark.parametrize("commit", ["abc1234+dirty", "unknown"])
def test_the_test_split_needs_a_clean_commit_even_for_a_rerun(monkeypatch, commit: str) -> None:
    earlier_runs(monkeypatch)
    with pytest.raises(SystemExit, match="clean, committed tree"):
        run_eval._guard_test_run(make_settings(), commit, allow_rerun=True)


def test_a_second_test_run_needs_allow_rerun(monkeypatch) -> None:
    earlier_runs(monkeypatch, "test-20261201T100000Z-llm")
    with pytest.raises(SystemExit, match="already ran .test-20261201T100000Z-llm."):
        run_eval._guard_test_run(make_settings(), "abc1234", allow_rerun=False)
    run_eval._guard_test_run(make_settings(), "abc1234", allow_rerun=True)


def test_the_first_test_run_from_a_clean_commit_is_allowed(monkeypatch) -> None:
    earlier_runs(monkeypatch)
    run_eval._guard_test_run(make_settings(), "abc1234", allow_rerun=False)


@pytest.mark.parametrize(
    ("args", "guarded"),
    [
        (["--split", "test"], True),
        (["--split", "test", "--no-llm"], False),
        (["--split", "dev"], False),
    ],
)
def test_the_command_checks_before_it_reads_the_split(
    monkeypatch, args: list[str], guarded: bool
) -> None:
    steps: list[str] = []

    def load(settings, split) -> None:
        """Stop here: nothing may run in this test."""
        steps.append("load")
        raise SystemExit("stop")

    monkeypatch.setattr(run_eval, "get_settings", make_settings)
    monkeypatch.setattr(run_eval, "llm_configured", lambda settings: True)
    monkeypatch.setattr(run_eval, "_commit", lambda: "abc1234")
    monkeypatch.setattr(run_eval, "_guard_test_run", lambda *a: steps.append("guard"))
    monkeypatch.setattr(run_eval, "_load_split", load)
    with pytest.raises(SystemExit, match="stop"):
        run_eval.main(args)
    assert steps == (["guard", "load"] if guarded else ["load"])


@pytest.mark.parametrize("extra", [[], ["--no-llm"]])
def test_the_test_split_cannot_be_repeated(capsys, extra: list[str]) -> None:
    with pytest.raises(SystemExit):
        run_eval.main(["--split", "test", "--repeat", "2", "--allow-rerun", *extra])
    assert "the test split runs once" in capsys.readouterr().err


def test_planted_errors_refuse_held_out_reports(capsys) -> None:
    with pytest.raises(SystemExit):
        planted.main(["--eval-run", "test-20261201T100000Z-llm"])
    assert "held-out" in capsys.readouterr().err


@pytest.mark.parametrize(("changes", "expected"), [("", "abc1234"), (" M a.py", "abc1234+dirty")])
def test_uncommitted_changes_mark_the_commit_dirty(
    monkeypatch, changes: str, expected: str
) -> None:
    def git(command: list[str], **kwargs) -> SimpleNamespace:
        return SimpleNamespace(stdout="abc1234\n" if "rev-parse" in command else changes)

    monkeypatch.setattr(run_eval.shutil, "which", lambda name: "git")
    monkeypatch.setattr(run_eval.subprocess, "run", git)
    assert run_eval._commit() == expected


@pytest.mark.parametrize("command", [run_eval, planted])
def test_evaluations_never_use_the_backup_provider(monkeypatch, command) -> None:
    seen = []

    def stop(settings: Settings, **_: object) -> bool:
        """Keep the settings and end the command here."""
        seen.append(settings.llm_model_backup)
        return False

    monkeypatch.setattr(command, "get_settings", lambda: make_settings(llm_model_backup="m-3"))
    monkeypatch.setattr(command, "llm_configured", stop)
    with pytest.raises(SystemExit):
        command.main(["--split", "it"] if command is run_eval else ["--eval-run", "it-1"])
    assert seen == [""]


def test_a_failing_git_gives_an_unknown_commit(monkeypatch) -> None:
    def git(command: list[str], **kwargs) -> None:
        raise subprocess.CalledProcessError(128, command)

    monkeypatch.setattr(run_eval.shutil, "which", lambda name: "git")
    monkeypatch.setattr(run_eval.subprocess, "run", git)
    assert run_eval._commit() == "unknown"
