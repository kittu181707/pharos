# Compare trusted offline bundles before an update

Use the trusted, separately recorded manifest checksums and matching lockfiles
for both the **currently approved bundle** and the **proposed bundle**. Do not
treat a checksum computed from an untrusted transfer as approval.

```sh
python scripts/offline_bundle.py compare /secure/current-bundle /secure/proposed-bundle \
  --current-manifest-sha "$TRUSTED_CURRENT_MANIFEST_SHA256" \
  --current-lock /secure/current-uv.lock \
  --candidate-manifest-sha "$TRUSTED_CANDIDATE_MANIFEST_SHA256" \
  --candidate-lock /secure/proposed-uv.lock
```

Each side must pass the [offline wheel preflight](OFFLINE_WHEEL_PREFLIGHT.md)
for the same supported target interpreter. If either side fails, the command
exits nonzero and withholds the delta. It uses temporary local `venv`/`ensurepip`
metadata verification as in normal preflight. It does not install/import bundle
wheels, contact package indexes, modify the bundle, touch the running
installation, apply a migration, or delete deployment state.

The JSON lists added, removed, version-changed, same-version artifact-changed,
and unchanged normalized distributions (including Pharos), plus both
manifests' hashes, lockfile hashes and target scope. A rebuild or different
wheel file can change hashes without changing its normalized package version;
review this separately rather than accepting it as unchanged. A reported
version delta is not a security recommendation. The comparison does not
determine that a candidate is newer, patched, safe, or compatible with live
state. Verify custody and separate upstream approval as appropriate.

For an actual rollout, retain the known-good bundle and follow your
operator-approved backup and isolated install procedure. Test the installed
candidate against a copy of application state before any production switch.
This comparison is neither a signature verifier nor an install or rollback
mechanism, and does not validate model or system-package updates.

The comparison tests use two synthetic trusted archives and invoke the
actual CLI. They check the delta classes, equivalent version spellings,
refused candidate hash/content changes, and unchanged input files.
