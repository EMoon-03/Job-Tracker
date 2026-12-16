# syntax=docker/dockerfile:1

# ---- build: install the app and its locked dependencies into /app/.venv
FROM python:3.13-slim AS build

COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /bin/uv

# Compile .pyc files now so the app starts faster, copy files out of the cache mount
# instead of linking to it, and use the image's Python rather than downloading one.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Dependencies first. This layer is reused until pyproject.toml or uv.lock changes,
# so editing the app's own code doesn't reinstall everything.
# Both AI clients are included, so "Fill from posting" works once a key is set, and so is the
# local embedding model's runtime for the resume match.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project --extra claude --extra openai --extra match

# Then the app itself, installed as a normal package (not a link back to /app/src).
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --extra claude --extra openai --extra match


# ---- runtime: the same base image plus the finished virtual environment, nothing else
FROM python:3.13-slim

# /cache holds the embedding model and the downloader's own files; compose.yaml mounts a volume
# there, because the rest of the container's filesystem is read-only.
RUN useradd --create-home --uid 10001 app && mkdir /cache && chown app:app /cache

COPY --from=build --chown=app:app /app/.venv /app/.venv

# Inside a container the app has to listen on every interface; which host
# addresses can reach it is decided by the port mapping (see compose.yaml).
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    JOBTRACKER_HOST=0.0.0.0 \
    JOBTRACKER_PORT=8765 \
    FASTEMBED_CACHE_PATH=/cache/fastembed \
    HF_HOME=/cache/huggingface

USER app
WORKDIR /home/app
EXPOSE 8765

HEALTHCHECK --interval=15s --timeout=3s --start-period=30s --start-interval=2s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=2)"]

CMD ["jobtracker", "serve"]
