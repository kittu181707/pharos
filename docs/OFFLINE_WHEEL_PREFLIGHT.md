# Offline wheel readiness checks

The existing [offline installation workflow](OFFLINE_INSTALL.md) now checks
runtime compatibility and dependency closure during both preparation and
target verification. A verified manifest checksum by itself does not establish
that the authenticated wheel list can run on the target.

Before reporting verified, Pharos checks the trusted manifest bytes, exact
platform scope, inventory, per-wheel bytes and third-party lock pins.
It then uses a fresh temporary virtual environment bootstrapped from the
target interpreter's own local `ensurepip`. This supplies pip's vendored
standards parsers without fetching dependencies. No bundle wheel is installed,
executed, or imported in this preflight. For each authenticated wheel it checks:

- At least one compatible Python/ABI/platform tag for this interpreter, and
  consistent archive and filename tags.
- Distribution identity and version (filename, metadata directory and metadata
  headers), plus `Requires-Python`.
- Runtime dependency closure for Pharos under the current Python/platform
  markers and requested extras: matching versions and no missing, duplicate,
  unrelated or direct-reference distributions.

A missing transitive dependency now fails `verify` and fails `install` **before**
creating the destination environment. `install` still runs its separate
no-index, require-hashes install, `pip check` and import/schedule smoke. This is
not a substitute for an actual install. Native libraries, runtime data,
performance, OCR and model dependencies can still require separate checks.
The allowed target remains CPython 3.12 on glibc Linux x86-64 with local
`venv`/`ensurepip`; no new target compatibility is claimed.

The CLI tests use authenticated, wholly synthetic ZIP fixtures and execute
the real `verify` and rejection path of `install`. In a separate no-download
check, the 38 installed metadata records matching the active locked runtime
list passed the same target/dependency routine. That metadata-only check
did **not** verify original wheel archive bytes or recreate the earlier
38-wheel no-index installation.
