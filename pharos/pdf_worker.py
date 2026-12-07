"""Optional POSIX process boundary for PDF and OCR resource use, not an OS sandbox."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

MAX_OUTPUT_BYTES = 32 * 1024 * 1024
MAX_RESIDENT_ADDRESS_SPACE = 768 * 1024 * 1024
MAX_CPU_SECONDS = 24
MAX_WALL_SECONDS = 40
CAP_ENV = ("PATH", "LANG", "LC_ALL", "TESSDATA_PREFIX", "PHAROS_OCR_EXECUTABLE", "PHAROS_OCR_ROTATION_REVIEW")


class PDFWorkerError(ValueError):
    """PDF parsing did not complete within the configured separate process boundary."""


def _stop_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def parse_in_worker(data):
    from .ingest import DocumentLimitError, MAX_DOCUMENT_PAGES, Page

    if os.name != "posix":
        raise PDFWorkerError("The private PDF worker requires a POSIX host.")
    clean_env = {key: os.environ[key] for key in CAP_ENV if key in os.environ}
    clean_env.update(PYTHONNOUSERSITE="1", PYTHONUTF8="1")
    with TemporaryDirectory(prefix="pharos-pdf-") as work:
        directory = Path(work)
        src = directory / "input.pdf"
        src.write_bytes(data)
        clean_env["TMPDIR"] = work
        with src.open("rb") as input_stream, (directory / "result.json").open("w+b") as output:
            with subprocess.Popen(
                [sys.executable, "-m", "pharos.pdf_worker"], cwd=work,
                stdin=input_stream, stdout=output, stderr=subprocess.DEVNULL,
                env=clean_env, start_new_session=True,
            ) as worker:
                try:
                    code = worker.wait(timeout=MAX_WALL_SECONDS)
                except subprocess.TimeoutExpired as exc:
                    _stop_group(worker.pid)
                    worker.wait()
                    raise PDFWorkerError("PDF processing exceeded its wall-time budget.") from exc
                if code != 0:
                    _stop_group(worker.pid)
            if code == 10:
                raise DocumentLimitError(f"PDF exceeds the {MAX_DOCUMENT_PAGES}-page limit.")
            if code != 0:
                raise PDFWorkerError("PDF worker could not return a result within its limits.")
            output.seek(0)
            raw = output.read(MAX_OUTPUT_BYTES + 1)
    if len(raw) > MAX_OUTPUT_BYTES:
        raise PDFWorkerError("PDF worker result exceeds its byte budget.")
    try:
        result = json.loads(raw)
        if not isinstance(result, list) or len(result) > MAX_DOCUMENT_PAGES:
            raise ValueError("Invalid PDF worker output.")
        return [Page.model_validate(item) for item in result]
    except (ValueError, RecursionError) as exc:
        raise PDFWorkerError("PDF worker returned an invalid result.") from exc


def main() -> int:
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (MAX_RESIDENT_ADDRESS_SPACE, MAX_RESIDENT_ADDRESS_SPACE))
    resource.setrlimit(resource.RLIMIT_CPU, (MAX_CPU_SECONDS, MAX_CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT_BYTES, MAX_OUTPUT_BYTES))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    from .ingest import DocumentLimitError, MAX_DOCUMENT_BYTES, _parse_pdf

    data = sys.stdin.buffer.read(MAX_DOCUMENT_BYTES + 1)
    if len(data) > MAX_DOCUMENT_BYTES:
        return 11
    try:
        pages = _parse_pdf(data)
    except DocumentLimitError:
        return 10
    except Exception:
        return 11
    json.dump([page.model_dump(mode="json") for page in pages], sys.stdout, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
