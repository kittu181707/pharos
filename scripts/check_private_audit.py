"""Read a closed private audit snapshot and report redacted event completeness."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import stat

MAX_BYTES = 32 * 1024 * 1024
MAX_LINE = 512
_HEX_32 = re.compile(r"[0-9a-f]{32}")
_HEX_64 = re.compile(r"[0-9a-f]{64}")
_KEYS = {"schema", "request", "principal_sha256", "method", "operation", "phase", "status", "at"}
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "OTHER"}
_OPS = {"cases", "tools", "planning", "upload", "samples", "other"}


def _unique_fields(pairs):
    record = {}
    for name, value in pairs:
        if name in record:
            raise ValueError("Duplicate audit field.")
        record[name] = value
    return record


def _decode(line: bytes) -> dict:
    try:
        record = json.loads(line, object_pairs_hook=_unique_fields)
        if set(record) != _KEYS or type(record["schema"]) is not int or record["schema"] != 1:
            raise ValueError
        if (not _HEX_32.fullmatch(record["request"]) or not _HEX_64.fullmatch(record["principal_sha256"])
                or record["method"] not in _METHODS or record["operation"] not in _OPS
                or record["phase"] not in {"admitted", "finished"}):
            raise ValueError
        if datetime.fromisoformat(record["at"]).utcoffset() != timedelta(0):
            raise ValueError
        status = record["status"]
        if status is not None and (record["phase"] != "finished" or type(status) is not int or not 100 <= status <= 599):
            raise ValueError
        return record
    except (KeyError, TypeError, ValueError, UnicodeError):
        raise ValueError("Snapshot contains an invalid audit event.") from None


def summarize(source: Path) -> dict:
    if source.is_symlink() or not source.is_file():
        raise ValueError("Provide one closed regular audit snapshot.")
    fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as handle:
        before = os.fstat(handle.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
            raise ValueError("Snapshot is not a supported regular audit file or exceeds the scan limit.")
        started = {}
        finished = set()
        statuses: Counter[int] = Counter()
        work: Counter[str] = Counter()
        no_status = 0
        total_bytes = 0
        while line := handle.readline(MAX_LINE + 1):
            total_bytes += len(line)
            if total_bytes > MAX_BYTES or len(line) > MAX_LINE or not line.endswith(b"\n"):
                raise ValueError("Snapshot contains an incomplete or oversized event.")
            row = _decode(line)
            request, phase = row["request"], row["phase"]
            identity = (row["principal_sha256"], row["method"], row["operation"])
            if phase == "admitted":
                if request in started:
                    raise ValueError("Snapshot contains a duplicate admission.")
                started[request] = identity
                work[row["operation"]] += 1
                continue
            if started.get(request) != identity or request in finished:
                raise ValueError("Snapshot contains an unmatched, mismatched, or duplicate outcome.")
            finished.add(request)
            if row["status"] is None:
                no_status += 1
            else:
                statuses[row["status"]] += 1
        after = os.fstat(handle.fileno())
        if (after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (
            before.st_size, before.st_mtime_ns, before.st_ctime_ns,
        ):
            raise ValueError("Snapshot changed during the scan; report withheld.")
    return {
        "admitted": len(started),
        "finished_with_status": len(finished) - no_status,
        "finished_without_status": no_status,
        "outcome_missing": len(started) - len(finished),
        "status_counts": dict(sorted(statuses.items())),
        "operation_counts": dict(sorted(work.items())),
        "limitations": [
            "Only local pair completeness was checked; this is not proof that records are authentic or complete.",
            "An absent or status-free outcome is not proof of success, failure, or rollback.",
        ],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args(argv)
    try:
        result = summarize(args.snapshot)
    except OSError:
        parser.error("Unable to read the requested local audit snapshot.")
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    return 1 if result["outcome_missing"] or result["finished_without_status"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
