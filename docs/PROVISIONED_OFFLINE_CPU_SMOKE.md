# Pharos API and model inside an offline Linux namespace

**Measured December 7, 2026:** with all dependencies and the pinned model already installed, one command brought up the real Pharos HTTP API and llama.cpp CPU model server, then ran synthetic document review with no external network route. This proves one provisioned offline review workflow, not air-gapped installation, production hardening, cloud/local accuracy parity, hosted performance, or all local capabilities.

## Reproduce

Use Linux with user/network namespaces enabled, a provisioned Pharos Python environment, and the two previously verified assets below. Place the shell and Python companion files together. Extract the runtime only from the verified archive before running; paths may be absolute or relative to the launch directory. No internet fetch or unbundled server is required by this command.

```sh
bash examples/offline_cpu/run_offline_smoke.sh /path/to/pharos-source /path/to/venv/bin/python \
  /path/to/llama-b13044 /path/to/llama-b13044-bin-ubuntu-x64.tar.gz \
  /path/to/Ministral-3-3B-Instruct-2512-Q4_K_M.gguf
```

- [Mistral AI Ministral-3-3B-Instruct-2512-GGUF](https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512-GGUF/tree/eb599d408350ea2bb60452cb86be7c7b2fc28227), Apache-2.0. Q4_K_M payload SHA-256 `9ed150d4367e68df0ac8e1540f6ddc65b42d0ee26378329d1ecbca60f93fc5f8`, 2,147,023,008 bytes.
- [llama.cpp b13044 Linux x86-64 CPU release](https://github.com/ggml-org/llama.cpp/releases/expanded_assets/b13044), [MIT](https://github.com/ggml-org/llama.cpp/blob/d9fdc03b8/LICENSE). Archive SHA-256 `b4f4c9a1b3150917a5d2c4b2242bd6ae89f2f64723cf43eb738623b0fa685562`, 23,820,682 bytes.
- Both archives/weights were rehashed without new downloads. The test used Python 3.12.16, Linux 6.18.64, x86-64 AMD EPYC 9V74. The Pharos source inventory SHA-256 (sorted relative files with SHA-256, Python and JSON under the package) was `aebfa59a2fb197e60e110d8279afe76f5d831b8277f074088d1bebb1396c77bd`. Synthetic request SHA-256 `f3a54698a1eb555529edf5aeaf1a8f0e1806f15dafa9bcf87b9818174290ad8b`.

The harness uses a distinct kernel user/network namespace and an empty inherited app environment, temporary SQLite, and loopback-only endpoints. It asserts a sole loopback interface, no usable default or non-loopback routes, a local TCP round trip, and kernel ENETUNREACH for a reserved TEST-NET-1 address. Both running service processes must share the verified namespace. It stops rather than silently falling back to ordinary localhost if isolation fails. The runner's netlink route was not permitted; raising only loopback with the Linux ioctl worked. No auth secrets are needed for this isolated test, which does not demonstrate production API authentication or hardening. The model is bounded to one inference slot, two generation and two batch threads with four-core affinity, and a 5,800,000 KiB virtual-address-space ceiling. Runtime and application files are not bundled.

## What happened

The [result](../eval/results/provisioned-offline-cpu-smoke.json) records both servers healthy at 6,019 ms and the API request completed in 16,595 ms. Sampled peak model-process resident memory was 4,065,372 KiB. The real model handled one schema-configured request with 330 reported tokens. It abstained once and the verifier rejected two evidence proposals; no new review candidate was accepted. The documented 1,600 kVA stayed authoritative, and absent authoritative dispatch/thermal fields stayed unset. This demonstrates isolated inference and fail-closed review handling, not a score from a holdout. Model API fees were **$0**; electricity, hardware, and operating costs were not measured.
