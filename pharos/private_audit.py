"""Optional payload-free local audit for authenticated API activity."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


class PrivateAudit:
    """Private POSIX append-only-by-application event file, not an immutable log."""

    def __init__(self, location: str, principal: str, method: str, path: str):
        self.location = Path(location)
        if os.name != "posix" or not self.location.is_absolute() or self.location.name in {"", ".", ".."}:
            raise ValueError("A private POSIX audit path is required.")
        self.base = {
            "schema": 1,
            "request": uuid4().hex,
            "principal_sha256": hashlib.sha256(principal.encode("ascii")).hexdigest(),
            "method": method if method in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"} else "OTHER",
            "operation": self._operation(path),
        }

    @staticmethod
    def _operation(path: str) -> str:
        for prefix, group in (("/api/cases", "cases"), ("/api/tools", "tools"),
                              ("/api/planning", "planning"), ("/api/upload", "upload"),
                              ("/api/samples", "samples")):
            if path == prefix or path.startswith(prefix + "/"):
                return group
        return "other"

    def append(self, phase: str, status: int | None = None) -> None:
        if phase not in {"admitted", "finished"} or (
            status is not None and (type(status) is not int or not 100 <= status <= 599)
        ):
            raise ValueError("Unexpected audit phase or status.")
        payload = (json.dumps({**self.base, "phase": phase, "status": status,
                               "at": datetime.now(timezone.utc).isoformat(timespec="milliseconds")},
                              separators=(",", ":")) + "\n").encode("ascii")
        assert len(payload) < 512
        parent = os.open(self.location.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            directory_info = os.fstat(parent)
            if directory_info.st_uid != os.geteuid() or directory_info.st_mode & 0o077:
                raise PermissionError("Audit directory must be private and owned by the service user.")
            fd = os.open(self.location.name, os.O_APPEND | os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                         0o600, dir_fd=parent)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    raise PermissionError("Audit file must be a private regular file owned by the service user.")
                if os.write(fd, payload) != len(payload):
                    raise OSError("Audit append did not write a complete event.")
                os.fsync(fd)
                # Persist the directory entry for a newly created or rotated file.
                os.fsync(parent)
            finally:
                os.close(fd)
        finally:
            os.close(parent)
