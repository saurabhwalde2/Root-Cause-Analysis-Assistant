# syntax=docker/dockerfile:1
# One image for api, ui, seed and test (different commands).
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11.8 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first, so code changes don't invalidate this layer.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable

# Bake the embedding model into the image: no download at runtime, works offline, and
# `docker compose down -v` cannot remove it.
ENV EMBED_CACHE_DIR=/models
RUN python -c "from fastembed import TextEmbedding; \
TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/models')"

RUN useradd --create-home --uid 10001 app && chown -R app /models
USER app

EXPOSE 8000
CMD ["uvicorn", "rca.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
