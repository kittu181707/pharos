# Locked runtime dependency inventories

The Verify Pharos workflow creates a CycloneDX 1.5 inventory for locked
Python runtime dependencies and a separate one for the UI's production npm
dependencies. Download the `pharos-runtime-inventory` artifact for the
same commit you are reviewing. It includes the SHA-256 fingerprints of the
two input lockfiles. The inventory step runs offline once the locked
toolchains are installed; it does not fetch metadata or change lockfiles.

```sh
mkdir -p /tmp/pharos-sbom
uv export --locked --offline --no-dev --format cyclonedx1.5 --output-file /tmp/pharos-sbom/python.cdx.json
npm --offline --prefix ui sbom --omit=dev --package-lock-only --sbom-format=cyclonedx > /tmp/pharos-sbom/ui.cdx.json
uv run --locked python scripts/verify_runtime_sbom.py --python /tmp/pharos-sbom/python.cdx.json --npm /tmp/pharos-sbom/ui.cdx.json
sha256sum uv.lock ui/package-lock.json > /tmp/pharos-sbom/lockfiles.sha256
```

The local lockfiles generated inventories of 38 Python and six npm
components. The check rejects duplicate, incomplete or dangling dependency
references and disallows embedded credentials and non-public distribution
references. The result is not a signed provenance attestation, independent
vulnerability assessment or license opinion. Optional platforms may be in
the Python lock, and these inventories do not cover operating-system
packages, container base images, the development toolchain, or third-party
model weights. The npm inventory describes locked runtime dependencies, not
the exact modules bundled by the frontend build.
