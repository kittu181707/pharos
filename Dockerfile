FROM ghcr.io/astral-sh/uv:0.9.18 AS uv
FROM python:3.12-slim-trixie AS runtime

COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --create-home pharos \
    && mkdir /state && chown pharos:pharos /state
WORKDIR /app
ENV UV_NO_DEV=1 UV_PYTHON_DOWNLOADS=never PATH="/app/.venv/bin:${PATH}" \
    PHAROS_DB=/state/pharos.sqlite PHAROS_OCR_EXECUTABLE=/usr/bin/tesseract
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-install-project
COPY pharos ./pharos
COPY samples ./samples
COPY ui/dist ./ui/dist
RUN uv sync --locked
USER pharos
EXPOSE 8000 8808
CMD ["pharos-api", "--host", "0.0.0.0", "--port", "8000"]

FROM runtime AS native-media
USER root
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg util-linux libgl1 libglib2.0-0t64 libportaudio2 \
    && rm -rf /var/lib/apt/lists/* \
    && uv sync --locked --extra media --extra media-vision
USER pharos

FROM runtime AS default
