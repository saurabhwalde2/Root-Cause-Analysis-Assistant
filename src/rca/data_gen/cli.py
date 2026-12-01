"""`rca-gen`: generate the synthetic dataset from a seed.

    uv run rca-gen --seed 42 --scale medium --out data

Writes raw/{logs,change_events,incidents,services}.jsonl, eval/ground_truth.jsonl, kb/**.md and
manifest.json (counts + sha256 of every file). The same seed and scale always produce
byte-identical files; tests/unit/test_generator_determinism.py holds us to that.
"""

import argparse
import hashlib
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

from rca.data_gen.kb_generator import write_kb
from rca.data_gen.log_generator import MINUTE_MS, SIDE_SIGNALS, Simulator, finalise
from rca.data_gen.planner import SCALES, Plan, plan_incidents
from rca.taxonomy import SERVICES, ServiceId

SIMULATION_START = datetime(2026, 11, 1, tzinfo=UTC)

INITIAL_VERSIONS = {
    ServiceId.API_GATEWAY: (3, 8, 2),
    ServiceId.AUTH_SERVICE: (5, 1, 0),
    ServiceId.ORDER_SERVICE: (4, 22, 1),
    ServiceId.PAYMENT_SERVICE: (2, 13, 4),
    ServiceId.INVENTORY_SERVICE: (1, 40, 3),
    ServiceId.NOTIFICATION_SERVICE: (1, 9, 0),
}

# Card numbers published for testing; they pass the Luhn check but charge nothing.
TEST_CARDS = ("4111 1111 1111 1111", "5555555555554444", "3782 822463 10005")
PII_LINE_SHARE = 0.02


def generate(seed: int, scale: str, out: Path) -> dict:
    """Generate the dataset into `out` and return its manifest."""
    rng = random.Random(seed)
    plan = plan_incidents(rng, scale, SIMULATION_START)
    changes, version_timelines = _number_changes(plan)
    events = _simulate_logs(rng, plan, scale, version_timelines)
    pii_lines = _add_fake_pii(rng, events)

    raw_dir, eval_dir = out / "raw", out / "eval"
    _write_jsonl(raw_dir / "services.jsonl", _service_catalogue())
    _write_jsonl(raw_dir / "logs.jsonl", events)
    _write_jsonl(raw_dir / "change_events.jsonl", changes)
    _write_jsonl(raw_dir / "incidents.jsonl", [incident.ticket for incident in plan.incidents])
    _write_jsonl(eval_dir / "ground_truth.jsonl", [incident.label for incident in plan.incidents])
    # The KB uses its own random stream and never sees incident instances (no answer leakage).
    kb_paths = write_kb(random.Random(seed + 1), out / "kb")

    data_files = sorted(
        [
            raw_dir / "services.jsonl",
            raw_dir / "logs.jsonl",
            raw_dir / "change_events.jsonl",
            raw_dir / "incidents.jsonl",
            eval_dir / "ground_truth.jsonl",
            *kb_paths,
        ]
    )
    manifest = {
        "seed": seed,
        "scale": scale,
        "start": SIMULATION_START.isoformat(),
        "hours": SCALES[scale].hours,
        "counts": {
            "log_events": len(events),
            "error_events": sum(event["level"] in ("ERROR", "FATAL") for event in events),
            "pii_lines": pii_lines,
            "injection_lines": len(plan.injections),
            "change_events": len(changes),
            "incidents": len(plan.incidents),
            "kb_documents": len(kb_paths),
        },
        "sha256": {path.relative_to(out).as_posix(): _sha256(path) for path in data_files},
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return manifest


def _simulate_logs(
    rng: random.Random, plan: Plan, scale: str, version_timelines: dict
) -> list[dict]:
    """Traffic for the whole period, fault side-signals, and the planted injection lines."""
    simulator = Simulator(rng, SIMULATION_START, version_timelines)
    simulator.simulate_period(SCALES[scale].hours * 60 * MINUTE_MS, plan.windows)
    for window in plan.windows:
        for active in window.faults:
            if active.fault.side:
                SIDE_SIGNALS[active.fault.side](simulator, active)
    for injection in plan.injections:
        simulator.emit(
            injection.at_ms,
            injection.service,
            "WARN",
            f'Rejected a request with an unexpected X-Client-Note header: "{injection.text}"',
            status=400,
            attrs={"endpoint": "header-validation"},
        )
    return finalise(simulator, plan.windows, SIMULATION_START)


def _number_changes(plan: Plan) -> tuple[list[dict], dict[ServiceId, list[tuple[int, str]]]]:
    """Number changes in time order and work out each service's version over time."""
    current = {service: list(version) for service, version in INITIAL_VERSIONS.items()}
    timelines = {
        service: [(0, ".".join(map(str, version)))] for service, version in INITIAL_VERSIONS.items()
    }
    records = []
    in_time_order = sorted(plan.changes, key=lambda change: (change["t"], change["service"]))
    for number, change in enumerate(in_time_order, start=101):
        service = ServiceId(change["service"])
        new_version = None
        if change["bump"] and service in current:
            major_minor_patch = current[service]
            if change["bump"] == "minor":
                major_minor_patch[1], major_minor_patch[2] = major_minor_patch[1] + 1, 0
            else:
                major_minor_patch[2] += 1
            new_version = ".".join(map(str, major_minor_patch))
            timelines[service].append((change["t"], new_version))
        change["change_id"] = f"CHG-{number}"
        records.append(
            {
                "change_id": change["change_id"],
                "ts": _iso_seconds(change["t"]),
                "service": change["service"],
                "change_type": change["change_type"],
                "version": new_version,
                "details": change["details"],
            }
        )
    return records, timelines


def _add_fake_pii(rng: random.Random, events: list[dict]) -> int:
    """Sprinkle fake PII into ~2 % of lines so masking has something to prove."""
    touched = 0
    for event in events:
        if rng.random() >= PII_LINE_SHARE:
            continue
        touched += 1
        kind = rng.randrange(6)
        attrs = event["attrs"]
        if kind == 0:
            name = rng.choice(("priya", "rahul", "anita", "vikram"))
            attrs["customer_email"] = f"{name}.{rng.randint(10, 99)}@example.com"
        elif kind == 1:
            attrs["phone"] = f"+91 9{rng.randint(1000, 9999)} {rng.randint(10000, 99999)}"
        elif kind == 2:
            event["message"] += f" (card {rng.choice(TEST_CARDS)})"
        elif kind == 3:
            jwt = f"eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1LXtest{rng.randint(100, 999)}.c2lnbmF0dXJl"
            event["message"] += f" Authorization: Bearer {jwt}"
        elif kind == 4:
            octets = (rng.randint(0, 255), rng.randint(0, 255), rng.randint(1, 254))
            attrs["client_ip"] = "10.{}.{}.{}".format(*octets)
        else:
            attrs["user_id"] = f"u-{rng.randint(10000, 99999)}"
    return touched


def _service_catalogue() -> list[dict]:
    """The service rows written to raw/services.jsonl."""
    return [
        {
            "service_id": info.service_id.value,
            "tier": info.tier,
            "owner_team": info.owner_team,
            "depends_on": [dependency.value for dependency in info.depends_on],
        }
        for info in SERVICES.values()
    ]


def _iso_seconds(offset_ms: int) -> str:
    """A simulated time as an ISO-8601 UTC string to the second."""
    moment = SIMULATION_START + timedelta(milliseconds=offset_ms)
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    """Write rows as sorted-key JSON lines with LF endings (byte-stable output)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        for row in rows:
            file.write(json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":")))
            file.write("\n")


def _sha256(path: Path) -> str:
    """The file's SHA-256, for the manifest."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> None:
    """Entry point for `rca-gen`."""
    parser = argparse.ArgumentParser(prog="rca-gen", description="Generate the synthetic dataset.")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--scale", choices=sorted(SCALES), default="medium")
    parser.add_argument("--out", type=Path, default=Path("data"))
    args = parser.parse_args(argv)
    manifest = generate(args.seed, args.scale, args.out)
    counts = ", ".join(f"{name}={value}" for name, value in manifest["counts"].items())
    print(f"rca-gen seed={args.seed} scale={args.scale} -> {args.out}: {counts}")


if __name__ == "__main__":
    main()
