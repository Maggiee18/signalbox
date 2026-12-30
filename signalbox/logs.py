"""Logs that can't leak. Only the listed fields are ever written, so a message, a reply,
a key or an exception's own text has no way in."""

import json
import logging
import sys
import traceback
from datetime import UTC, datetime

FIELDS = ("request_id", "app", "model", "status", "http_status", "total_ms", "provider_ms", "method", "route",
          "error_type", "where", "limit", "count", "switched_from", "switch_reason")


class SafeFormatter(logging.Formatter):
    def format(self, record):
        line = {"time": datetime.now(UTC).isoformat(timespec="milliseconds"), "level": record.levelname,
                "logger": record.name,
                # msg, not getMessage(): values passed as arguments are never written. Libraries we don't
                # control could put values in the message itself, so theirs is left out.
                "event": str(record.msg) if record.name.startswith(("signalbox", "uvicorn")) else "library message"}
        line.update({k: getattr(record, k) for k in FIELDS if getattr(record, k, None) is not None})
        if record.exc_info and record.exc_info[1]:
            line.update(describe(record.exc_info[1]))
        return json.dumps(line, default=str)


def describe(exc):
    """What failed and where, without the exception's message, which could quote someone's text."""
    frames = traceback.extract_tb(exc.__traceback__)
    where = f"{frames[-1].filename.rsplit('/', 1)[-1]}:{frames[-1].lineno}" if frames else None
    return {"error_type": type(exc).__name__, "where": where}


def configure():
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(SafeFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.WARNING)
    logging.getLogger("signalbox").setLevel(logging.INFO)
    logging.getLogger("uvicorn.error").setLevel(logging.INFO)
