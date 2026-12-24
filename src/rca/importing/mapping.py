"""The mapping file: how one system's exports translate to this app's columns and names."""

import tomllib
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from rca.taxonomy import ERROR_CODES, ServiceId, Severity

Level = Literal["DEBUG", "INFO", "WARN", "ERROR", "FATAL"]
ChangeType = Literal["deploy", "config", "feature_flag", "key_rotation", "migration"]


class MappingError(ValueError):
    """The mapping file is missing or wrong, or does not fit the exported file."""


class _Strict(BaseModel):
    """Mapping sections reject unknown fields, so a typing mistake is not ignored."""

    model_config = ConfigDict(extra="forbid")


class CodeRule(_Strict):
    """Gives an error code to warning and error lines whose message contains some text."""

    contains: str = Field(min_length=3)
    code: str
    service: ServiceId | None = None  # only for this service's lines


class Export(_Strict):
    """What every exported file needs: its format, and which column holds what."""

    format: Literal["csv", "json", "jsonl"]
    delimiter: str = Field(default=",", min_length=1, max_length=1)  # csv only
    timezone: str | None = None  # for times that carry no zone
    time_format: str | None = None  # strptime format, for times that are not ISO 8601 or epoch
    columns: dict[str, str]
    services: dict[str, ServiceId] = Field(default_factory=dict)

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, name: str | None) -> str | None:
        """Reject a zone name the system does not know."""
        if name is not None:
            try:
                ZoneInfo(name)
            except (KeyError, ValueError, OSError):
                raise ValueError(f"unknown time zone {name!r}") from None
        return name

    def check_columns(self, required: set[str], optional: set[str]) -> None:
        """Raise ValueError if `columns` misses a required field or names an unknown one."""
        if missing := required - set(self.columns):
            raise ValueError(f"columns: missing {', '.join(sorted(missing))}")
        if unknown := set(self.columns) - required - optional:
            raise ValueError(f"columns: unknown {', '.join(sorted(unknown))}")


class LogExport(Export):
    """How to read exported log lines."""

    levels: dict[str, Level] = Field(default_factory=dict)
    codes: dict[str, str] = Field(default_factory=dict)  # the system's own code -> catalog code
    code_rules: list[CodeRule] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "LogExport":
        """Check the column names, and that every mapped code is in the catalog."""
        self.check_columns(
            {"ts", "service", "level", "message"},
            {
                "host",
                "error_code",
                "correlation_id",
                "span_id",
                "http_status",
                "latency_ms",
                "event_id",
            },
        )
        for code in [*self.codes.values(), *(rule.code for rule in self.code_rules)]:
            if code not in ERROR_CODES:
                raise ValueError(f"error code {code!r} is not in the catalog")
        return self


class ChangeExport(Export):
    """How to read exported deploys and configuration changes."""

    types: dict[str, ChangeType] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> "ChangeExport":
        """Check the column names."""
        self.check_columns({"id", "ts", "service", "type"}, {"version", "notes"})
        return self


class IncidentExport(Export):
    """How to read exported tickets."""

    severities: dict[str, Severity] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> "IncidentExport":
        """Check the column names."""
        self.check_columns({"id", "title", "symptom", "severity", "reported_at"}, {"services"})
        return self


class Mapping(_Strict):
    """A whole mapping file. `source` names the system; it keeps two systems' IDs apart."""

    source: str = Field(pattern=r"^[a-z][a-z0-9-]{1,39}$")
    logs: LogExport | None = None
    changes: ChangeExport | None = None
    incidents: IncidentExport | None = None


def load_mapping(path: Path) -> Mapping:
    """Read and check a mapping file; raise MappingError saying what is wrong."""
    try:
        return Mapping.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise MappingError(f"mapping {path}: {exc}") from None
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        raise MappingError(f"mapping {path}: {problems}") from None
