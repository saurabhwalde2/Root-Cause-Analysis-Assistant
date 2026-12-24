"""Vocabularies shared by every layer: categories, services and error codes.

Categories are fixed here. Services and error codes come from a catalog file: the one the
environment variable RCA_CATALOG names, or the demo's (catalogs/demo.toml).
This module belongs to the contracts layer, so it imports nothing but the standard library.
"""

import os
import re
import tomllib
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any


class RootCauseCategory(StrEnum):
    """The root-cause categories a report may name (UNKNOWN when none fits)."""

    DB_POOL_EXHAUSTION = "DB_POOL_EXHAUSTION"
    CACHE_TIMEOUT = "CACHE_TIMEOUT"
    TLS_CERT_EXPIRED = "TLS_CERT_EXPIRED"
    BAD_CONFIG_DEPLOY = "BAD_CONFIG_DEPLOY"
    THIRD_PARTY_TIMEOUT = "THIRD_PARTY_TIMEOUT"
    MQ_CONSUMER_LAG = "MQ_CONSUMER_LAG"
    DISK_FULL = "DISK_FULL"
    MEMORY_LEAK_OOM = "MEMORY_LEAK_OOM"
    DNS_FAILURE = "DNS_FAILURE"
    UPSTREAM_RATE_LIMIT = "UPSTREAM_RATE_LIMIT"
    AUTH_KEY_MISMATCH = "AUTH_KEY_MISMATCH"
    DB_MIGRATION_LOCK = "DB_MIGRATION_LOCK"
    # Internal IT support (the "it" domain); the shop never uses these two.
    ADDRESS_POOL_EXHAUSTED = "ADDRESS_POOL_EXHAUSTED"
    CREDENTIAL_ATTACK = "CREDENTIAL_ATTACK"
    UNKNOWN = "UNKNOWN"


# --------------------------------------------------------------------------- catalog file
class CatalogError(ValueError):
    """The catalog file is missing or wrong, or does not match the database."""


TIERS = ("edge", "core", "data", "external")
_SERVICE_FIELDS = {
    "id": str,
    "tier": str,
    "owner_team": str,
    "depends_on": list,
    "emits_logs": bool,
    "domain": str,
    "one_below": str,
    "retired": bool,
}
_CODE_FIELDS = {"code": str, "service": str, "meaning": str, "points_to": str, "benign": bool}


def load_catalog(path: Path) -> dict[str, list[dict[str, Any]]]:
    """Read and check a catalog file; raise CatalogError naming the first mistake."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise CatalogError(f"catalog {path}: {exc}") from None

    def fail(message: str) -> None:
        raise CatalogError(f"catalog {path}: {message}")

    if set(data) - {"services", "error_codes"}:
        fail("only [[services]] and [[error_codes]] are allowed")
    services, codes = data.get("services", []), data.get("error_codes", [])
    if not services:
        fail("it lists no services")
    for entries, key, fields, required in (
        (services, "id", _SERVICE_FIELDS, ("id", "tier", "owner_team")),
        (codes, "code", _CODE_FIELDS, ("code", "service", "meaning")),
    ):
        seen: set[str] = set()
        for entry in entries:
            name = entry.get(key)
            for field, value in entry.items():
                if field not in fields:
                    fail(f"{name}: unknown field {field!r}")
                if not isinstance(value, fields[field]):
                    fail(f"{name}: {field} must be a {fields[field].__name__}")
            for field in required:
                if not entry.get(field):
                    fail(f"{name}: {field} is missing")
            if name in seen:
                fail(f"{name} is listed twice")
            seen.add(name)

    ids = {service["id"] for service in services}
    for service in services:
        name = service["id"]
        if not re.fullmatch(r"[a-z][a-z0-9-]{1,59}", name):
            fail(f"{name!r}: use lower-case letters, digits and hyphens")
        if service["tier"] not in TIERS:
            fail(f"{name}: tier must be one of {', '.join(TIERS)}")
        for other in [*service.get("depends_on", []), service.get("one_below", name)]:
            if other not in ids:
                fail(f"{name}: unknown service {other!r}")
    for code in codes:
        if not re.fullmatch(r"[A-Z]{2,6}-\d{4}", code["code"]):
            fail(f"{code['code']!r}: a code is 2 to 6 capitals, a hyphen and 4 digits")
        for other in (code["service"], code.get("points_to", code["service"])):
            if other not in ids:
                fail(f"{code['code']}: unknown service {other!r}")
    return {"services": services, "error_codes": codes}


USES_DEMO_CATALOG = not os.environ.get("RCA_CATALOG")
_CATALOG = load_catalog(
    Path(os.environ.get("RCA_CATALOG") or Path(__file__).with_name("catalogs") / "demo.toml")
)

# The catalog's services, external providers included, as an enum so every model and tool
# schema lists them. It has no docstring on purpose: one would go into the query_logs tool
# schema the model is shown. `module` lets saved checkpoints find the class again.
ServiceId = StrEnum(
    "ServiceId",
    {entry["id"].upper().replace("-", "_"): entry["id"] for entry in _CATALOG["services"]},
    module=__name__,
)


class Severity(StrEnum):
    """Incident severity, SEV1 the worst."""

    SEV1 = "SEV1"
    SEV2 = "SEV2"
    SEV3 = "SEV3"
    SEV4 = "SEV4"


class Difficulty(StrEnum):
    """How an evaluation incident was built."""

    KNOWN = "known"
    NOISY = "noisy"
    CASCADING = "cascading"
    AMBIGUOUS = "ambiguous"
    UNKNOWN = "unknown"


def parse_service(value: str | None) -> ServiceId | None:
    """Return the ServiceId for `value`, or None if it is not one of our services."""
    if value is None:
        return None
    try:
        return ServiceId(value.strip().lower())
    except ValueError:
        return None


def parse_category(value: str | None) -> RootCauseCategory:
    """Return the category for `value` (case-insensitive), or UNKNOWN if it is not one."""
    try:
        return RootCauseCategory((value or "").strip().upper())
    except ValueError:
        return RootCauseCategory.UNKNOWN


# --------------------------------------------------------------------------- services
@dataclass(frozen=True)
class ServiceInfo:
    """A service's tier, owning team and direct dependencies."""

    service_id: ServiceId
    tier: str  # edge | core | data | external
    owner_team: str
    depends_on: tuple[ServiceId, ...]
    emits_logs: bool = True
    domain: str = ""  # the demo's two simulated systems: "shop" or "it"
    one_below: ServiceId | None = None  # sits one hop below this one, whatever the calls say
    retired: bool = False  # old runs still name it; not offered for new work


_SERVICE_LIST = tuple(
    ServiceInfo(
        service_id=ServiceId(entry["id"]),
        tier=entry["tier"],
        owner_team=entry["owner_team"],
        depends_on=tuple(ServiceId(name) for name in entry.get("depends_on", [])),
        emits_logs=entry.get("emits_logs", True),
        domain=entry.get("domain", ""),
        one_below=ServiceId(entry["one_below"]) if "one_below" in entry else None,
        retired=entry.get("retired", False),
    )
    for entry in _CATALOG["services"]
)

SERVICES: dict[ServiceId, ServiceInfo] = {info.service_id: info for info in _SERVICE_LIST}
# Stands for any system the catalog does not have; None if the catalog leaves it out.
UNLISTED = parse_service("unlisted-system")


def services_in(domain: str) -> tuple[ServiceId, ...]:
    """The services of one simulated system ("shop" or "it"), in catalogue order."""
    return tuple(info.service_id for info in _SERVICE_LIST if info.domain == domain)


def active_services() -> tuple[ServiceId, ...]:
    """The services offered for new work: all but the retired ones, in catalogue order."""
    return tuple(info.service_id for info in _SERVICE_LIST if not info.retired)


def _compute_depths() -> dict[ServiceId, int]:
    """Hops below the nearest edge service (edge = 0), by breadth-first search.

    Services no edge leads to are counted from the ones nothing depends on.
    """
    called = {name for info in _SERVICE_LIST for name in info.depends_on}
    edges = [info.service_id for info in _SERVICE_LIST if info.tier == "edge"]
    uncalled = [info.service_id for info in _SERVICE_LIST if info.service_id not in called]
    depths: dict[ServiceId, int] = {}
    for roots in (edges, uncalled):
        frontier = [service for service in roots if service not in depths]
        depths.update(dict.fromkeys(frontier, 0))
        while frontier:
            next_frontier = []
            for parent in frontier:
                for child in SERVICES[parent].depends_on:
                    if child not in depths:
                        depths[child] = depths[parent] + 1
                        next_frontier.append(child)
            frontier = next_frontier
    for info in _SERVICE_LIST:
        depths.setdefault(info.service_id, 0)  # only services that call each other in a ring
        if info.one_below:
            depths[info.service_id] = depths.get(info.one_below, 0) + 1
    return depths


_DEPTHS = _compute_depths()


def dependency_depth(service: ServiceId) -> int:
    """How many hops `service` sits below the nearest edge service (edge = 0)."""
    return _DEPTHS[service]


def dependencies_of(service: ServiceId) -> set[ServiceId]:
    """Every service `service` depends on, directly or through others."""
    found: set[ServiceId] = set()
    to_visit = list(SERVICES[service].depends_on)
    while to_visit:
        dependency = to_visit.pop()
        if dependency not in found:
            found.add(dependency)
            to_visit.extend(SERVICES[dependency].depends_on)
    return found


def callers_of(service: ServiceId) -> set[ServiceId]:
    """Every service that depends on `service`, directly or through others (its blast radius)."""
    callers: set[ServiceId] = set()
    frontier = [service]
    while frontier:
        target = frontier.pop()
        for info in _SERVICE_LIST:
            if target in info.depends_on and info.service_id not in callers:
                callers.add(info.service_id)
                frontier.append(info.service_id)
    return callers


# --------------------------------------------------------------------------- error codes
@dataclass(frozen=True)
class ErrorCode:
    """An error code: who logs it, what it means, and what it blames."""

    code: str
    service: ServiceId
    meaning: str
    points_to: ServiceId | None = None  # the dependency this error blames, if any
    benign: bool = False  # normal background noise (client errors, slow-query warnings)


_ERROR_CODE_LIST = tuple(
    ErrorCode(
        code=entry["code"],
        service=ServiceId(entry["service"]),
        meaning=entry["meaning"],
        points_to=ServiceId(entry["points_to"]) if "points_to" in entry else None,
        benign=entry.get("benign", False),
    )
    for entry in _CATALOG["error_codes"]
)

ERROR_CODES: dict[str, ErrorCode] = {entry.code: entry for entry in _ERROR_CODE_LIST}


def is_benign(code: str | None) -> bool:
    """True for codes that are normal background noise rather than a sign of failure."""
    return code is not None and code in ERROR_CODES and ERROR_CODES[code].benign


def blamed_dependency(code: str | None) -> ServiceId | None:
    """The dependency an error code blames (e.g. PAY-5041 -> ext-payment-provider), if any."""
    if code is None or code not in ERROR_CODES:
        return None
    return ERROR_CODES[code].points_to
