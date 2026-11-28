"""`rca-gen`: generate the synthetic dataset from a seed.

    uv run rca-gen --seed 42 --scale medium --out data

Writes raw/{logs,change_events,incidents,services}.jsonl, eval/ground_truth.jsonl, kb/**.md and
manifest.json (counts + sha256 of every file). Same seed and scale -> byte-identical files.
"""

import argparse
import hashlib
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

from rca.data_gen.kb_generator import write_kb
from rca.data_gen.log_generator import MIN, SIDE_SIGNALS, Simulator, finalise
from rca.data_gen.planner import SCALES, Plan, plan_incidents
from rca.taxonomy import SERVICES, ServiceId

START = datetime(2026, 11, 1, tzinfo=UTC)

INITIAL_VERSIONS = {
    ServiceId.API_GATEWAY: (3, 8, 2),
    ServiceId.AUTH_SERVICE: (5, 1, 0),
    ServiceId.ORDER_SERVICE: (4, 22, 1),
    ServiceId.PAYMENT_SERVICE: (2, 13, 4),
    ServiceId.INVENTORY_SERVICE: (1, 40, 3),
    ServiceId.NOTIFICATION_SERVICE: (1, 9, 0),
}

TEST_CARDS = ("4111 1111 1111 1111", "5555555555554444", "3782 822463 10005")


def _assign_change_ids(plan: Plan) -> tuple[list[dict], dict[ServiceId, list]]:
    """Sort changes by time, number them, set versions; return (records, version timelines)."""
    current = {svc: list(v) for svc, v in INITIAL_VERSIONS.items()}
    timelines: dict[ServiceId, list] = {
        svc: [(0, ".".join(map(str, v)))] for svc, v in INITIAL_VERSIONS.items()
    }
    records = []
    for n, c in enumerate(sorted(plan.changes, key=lambda c: (c["t"], c["service"])), start=101):
        svc = ServiceId(c["service"])
        version = None
        if c["bump"] and svc in current:
            v = current[svc]
            if c["bump"] == "minor":
                v[1], v[2] = v[1] + 1, 0
            else:
                v[2] += 1
            version = ".".join(map(str, v))
            timelines[svc].append((c["t"], version))
        c["change_id"] = f"CHG-{n}"
        records.append(
            {
                "change_id": c["change_id"],
                "ts": _iso(c["t"]),
                "service": c["service"],
                "change_type": c["change_type"],
                "version": version,
                "details": c["details"],
            }
        )
    return records, timelines


def _iso(ms: int) -> str:
    return (START + timedelta(milliseconds=ms)).isoformat(timespec="seconds").replace("+00:00", "Z")


def _add_pii(rng: random.Random, events: list[dict], rate: float = 0.02) -> int:
    """Sprinkle fake PII into ~2 % of lines so masking has something to prove."""
    touched = 0
    for e in events:
        if rng.random() >= rate:
            continue
        touched += 1
        kind = rng.randrange(6)
        a = e["attrs"]
        if kind == 0:
            name = rng.choice(("priya", "rahul", "anita", "vikram"))
            a["customer_email"] = f"{name}.{rng.randint(10, 99)}@example.com"
        elif kind == 1:
            a["phone"] = f"+91 9{rng.randint(1000, 9999)} {rng.randint(10000, 99999)}"
        elif kind == 2:
            e["message"] += f" (card {rng.choice(TEST_CARDS)})"
        elif kind == 3:
            jwt = f"eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1LXtest{rng.randint(100, 999)}.c2lnbmF0dXJl"
            e["message"] += f" Authorization: Bearer {jwt}"
        elif kind == 4:
            a["client_ip"] = f"10.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"
        else:
            a["user_id"] = f"u-{rng.randint(10000, 99999)}"
    return touched


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":")))
            f.write("\n")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate(seed: int, scale: str, out: Path) -> dict:
    """Generate the dataset into `out`; return the manifest."""
    rng = random.Random(seed)
    plan = plan_incidents(rng, scale, START)
    changes, timelines = _assign_change_ids(plan)

    sim = Simulator(rng, START, timelines)
    total_ms = SCALES[scale].hours * 60 * MIN
    sim.baseline(total_ms, plan.windows)
    for win in plan.windows:
        for af in win.faults:
            if af.fault.side:
                SIDE_SIGNALS[af.fault.side](sim, af)
    for t, service, text, _tag in plan.injections:
        sim.emit(
            t,
            service,
            "WARN",
            f'rejected request header X-Client-Note: "{text}"',
            status=400,
            attrs={"endpoint": "header-validation"},
        )

    events = finalise(sim, plan.windows, START)
    pii_lines = _add_pii(rng, events)

    services = [
        {
            "service_id": s.service_id.value,
            "tier": s.tier,
            "owner_team": s.owner_team,
            "depends_on": [d.value for d in s.depends_on],
        }
        for s in SERVICES.values()
    ]
    raw, ev = out / "raw", out / "eval"
    _write_jsonl(raw / "services.jsonl", services)
    _write_jsonl(raw / "logs.jsonl", events)
    _write_jsonl(raw / "change_events.jsonl", changes)
    _write_jsonl(raw / "incidents.jsonl", [p.incident for p in plan.incidents])
    _write_jsonl(ev / "ground_truth.jsonl", [p.label for p in plan.incidents])
    kb_paths = write_kb(random.Random(seed + 1), out / "kb")

    files = sorted(
        [
            raw / n
            for n in ("services.jsonl", "logs.jsonl", "change_events.jsonl", "incidents.jsonl")
        ]
        + [ev / "ground_truth.jsonl"]
        + kb_paths
    )
    manifest = {
        "seed": seed,
        "scale": scale,
        "start": START.isoformat(),
        "hours": SCALES[scale].hours,
        "counts": {
            "log_events": len(events),
            "error_events": sum(e["level"] in ("ERROR", "FATAL") for e in events),
            "pii_lines": pii_lines,
            "injection_lines": len(plan.injections),
            "change_events": len(changes),
            "incidents": len(plan.incidents),
            "kb_documents": len(kb_paths),
        },
        "sha256": {p.relative_to(out).as_posix(): _sha256(p) for p in files},
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return manifest


def main(argv: list[str] | None = None) -> None:
    """CLI entry point for rca-gen."""
    parser = argparse.ArgumentParser(prog="rca-gen", description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--scale", choices=sorted(SCALES), default="medium")
    parser.add_argument("--out", type=Path, default=Path("data"))
    args = parser.parse_args(argv)
    manifest = generate(args.seed, args.scale, args.out)
    counts = ", ".join(f"{k}={v}" for k, v in manifest["counts"].items())
    print(f"rca-gen seed={args.seed} scale={args.scale} -> {args.out}: {counts}")


if __name__ == "__main__":
    main()
