"""TC-24: same seed -> byte-identical dataset, even across processes with different hash seeds."""

import json
import os
import subprocess
import sys
from pathlib import Path


def _generate(out: Path, hash_seed: str) -> dict:
    """Generate the small dataset in a fresh process with PYTHONHASHSEED set."""
    env = {**os.environ, "PYTHONHASHSEED": hash_seed}
    subprocess.run(
        [
            sys.executable,
            "-m",
            "rca.data_gen.cli",
            "--seed",
            "42",
            "--scale",
            "small",
            "--out",
            str(out),
        ],
        check=True,
        env=env,
        capture_output=True,
    )
    return json.loads((out / "manifest.json").read_text(encoding="utf-8"))


def test_same_seed_gives_identical_files(tmp_path: Path) -> None:
    a = _generate(tmp_path / "a", "1")
    b = _generate(tmp_path / "b", "987654")
    assert a["sha256"] == b["sha256"]
    assert a["counts"] == b["counts"]


def test_different_seed_gives_different_logs(tmp_path: Path, small_dataset: Path) -> None:
    env = {**os.environ, "PYTHONHASHSEED": "0"}
    out = tmp_path / "other"
    ours = json.loads((small_dataset / "manifest.json").read_text(encoding="utf-8"))
    subprocess.run(
        [
            sys.executable,
            "-m",
            "rca.data_gen.cli",
            "--seed",
            "7",
            "--scale",
            "small",
            "--domain",
            ours["domain"],
            "--out",
            str(out),
        ],
        check=True,
        env=env,
        capture_output=True,
    )
    other = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert ours["sha256"]["raw/logs.jsonl"] != other["sha256"]["raw/logs.jsonl"]
    # The KB depends only on seed + 1 and the templates, never on incident instances.
    expected = {"shop": 52, "it": 61}[ours["domain"]]
    assert ours["counts"]["kb_documents"] == other["counts"]["kb_documents"] == expected
