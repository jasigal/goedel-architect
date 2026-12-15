"""Read and recover append-only stage traces when resuming a run."""

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)


def load_resume_traces(path: Path) -> list[dict]:
    """Load completed rows, repairing an unterminated last line for future appends."""
    rows = []
    with path.open("r+b") as trace:
        while True:
            start = trace.tell()
            line = trace.readline()
            if not line:
                return rows
            terminated = line.endswith(b"\n")
            if line.strip():
                try:
                    row = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    if terminated:
                        raise
                    log.warning("Discarding an incomplete final record in %s", path)
                    trace.truncate(start)
                    return rows
                if not isinstance(row, dict):
                    raise ValueError(f"Expected a JSON object in {path} at byte {start}")
                rows.append(row)
            if not terminated:
                trace.write(b"\n")
                return rows
