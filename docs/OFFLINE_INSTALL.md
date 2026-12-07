# Offline installation for a private deterministic deployment

This bundles **Python runtime wheels only**: Pharos and dependencies pinned in `uv.lock`. It omits local model files, OCR system packages, operating-system packages, browser assets, sample/evaluation documents and development tools. Artifact checks verify known hashes and inspect wheel archive structure without executing it; this is not a malware audit or a signature from a third party.

**Supported target:** CPython 3.12 with `venv`/local `ensurepip` on glibc Linux x86-64. Preparation and installation must have the same recorded platform and libc version. The live proof used CPython 3.12.16 and glibc 2.41. Build and verify a separate bundle to support another target; macOS, Windows, ARM64, Alpine/musl, other Python versions and other libc versions are unverified. Preparing needs Python/pip, uv (tested with 0.13.9), the source checkout and access to the two public PyPI hosts. Installing uses standard-library Python, bundled wheels and the target interpreter's own offline pip bootstrap, not uv.

## 1. Prepare on a connected build host

```sh
python scripts/offline_bundle.py prepare /secure/pharos-wheel-bundle
```

The destination must not exist. Preparation exports the unchanged lock without development packages, downloads only hash-pinned wheels from PyPI and builds Pharos with a hash-pinned setuptools 80.9.0 wheel. The builder stages the build outside your checkout, and sets a fixed source date and Python hash seed. Two builds from separate copies of the same source with the same toolchain produced byte-identical Pharos wheels; this does not establish cross-platform or cross-toolchain reproducibility. It writes the manifest last. Do not reuse a partial bundle; use a new destination after fixing a failure. Establish provenance by recording the source commit and saving the printed manifest SHA-256 **separately** over a trusted channel. The lock verifies third-party wheel pins; the independently trusted manifest authenticates the artifact inventory and the Pharos wheel. A checksum bundled beside untrusted files is not a trust anchor.

## 2. Verify and install on the target

Transfer the bundle, the matching trusted `uv.lock`, and this installation script through your approved transfer process. Use the trusted checksum recorded at build time:

```sh
python scripts/offline_bundle.py verify /secure/pharos-wheel-bundle \
  --manifest-sha "$TRUSTED_MANIFEST_SHA256" --lock /secure/uv.lock

python scripts/offline_bundle.py install /secure/pharos-wheel-bundle \
  --manifest-sha "$TRUSTED_MANIFEST_SHA256" --lock /secure/uv.lock \
  --venv /secure/pharos-venv
```

The installer creates a new virtual environment, uses only the verified local wheel paths (`pip --no-index --no-deps --require-hashes --only-binary=:all:`), runs `pip check`, imports the installed packages, and runs a deterministic procurement-network calculation. Neither a package index nor a source build is needed during installation. A proof run verified all 38 wheels, installed approximately 27 MiB of compressed artifacts into a fresh environment, and completed the smoke calculation. The proof was **no-index**, not OS-level network isolation: creating a network namespace was denied on that runner. If you require an air gap, disable networking at the OS or VM boundary under your deployment policy and rerun the same local verification and smoke procedure. Do not infer that features with public catalogue sources, a separately provisioned model server, or optional OS OCR packages are also available offline.

Keep private data and wheel bundles out of public Git and release assets unless separately reviewed. No model weights are downloaded or redistributed by this tool.
