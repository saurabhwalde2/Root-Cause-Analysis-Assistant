# syntax=docker/dockerfile:1@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183
# One image for api, ui and seed (different commands), plus a `test` stage with the dev tools.
# Images are named by digest, so a build changes only when we change it (README, section 10).
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS runtime

COPY --from=ghcr.io/astral-sh/uv:0.11.8@sha256:3b7b60a81d3c57ef471703e5c83fd4aaa33abcd403596fb22ab07db85ae91347 /uv /uvx /bin/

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
COPY .streamlit/config.toml ./.streamlit/config.toml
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

# docker compose --profile test run --rm test
# The runtime image plus pytest and Ruff. tests/, scripts/ and config/ are mounted read-only.
FROM runtime AS test
USER root
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-editable
USER app
CMD ["pytest", "-q", "-p", "no:cacheprovider"]
