"""Log lines as JSON (RULES 23): one object per line with time, level, logger, message and run.

Code logs with the standard `logging` module and passes the run as `extra={"run_id": ...}`.
An event with details adds them as `extra={"fields": {...}}`.
Never log secrets or unmasked text.
"""

import json
import logging
from datetime import UTC, datetime


class JsonFormatter(logging.Formatter):
    """Formats a record as one JSON object; adds `run_id` and the traceback when present."""

    def format(self, record: logging.LogRecord) -> str:
        """The record as a single line of JSON."""
        line = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        run_id = getattr(record, "run_id", None)
        if run_id:
            line["run_id"] = run_id
        line |= getattr(record, "fields", {})
        if record.exc_info:
            line["error"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False)


def configure_logging(level: str) -> None:
    """Send everything logged under `rca.*` to stderr as JSON lines at `level`."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("rca")
    logger.handlers[:] = [handler]
    logger.setLevel(level.upper())
    logger.propagate = False
