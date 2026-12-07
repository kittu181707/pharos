"""Vercel entrypoint for the Pharos workbench.

The workbench keeps SQLite state. Vercel Functions have an ephemeral filesystem,
so the hosted build writes to /tmp and can rebuild a sample case when a request
lands on a fresh instance. Persistent multi-user deployments should set
PHAROS_DB to a database-backed store instead; see docs/DEPLOY_VERCEL.md.
"""
from __future__ import annotations

import os

os.environ.setdefault("PHAROS_DB", "/tmp/pharos.sqlite")
os.environ.setdefault("PHAROS_DEMO_REHYDRATE", "1")

from pharos.api import app  # noqa: E402

__all__ = ["app"]
