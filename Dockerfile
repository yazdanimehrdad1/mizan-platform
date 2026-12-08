# Mizan on Railway: one service runs the web app, the Telegram webhook and the
# minute scheduler (TELEGRAM_MODE=webhook). Built from uv.lock, so the server runs
# exactly the dependency versions that passed the tests.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11.15 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    MPLBACKEND=Agg

WORKDIR /srv

# Dependencies first (cached between builds while uv.lock is unchanged).
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project

COPY app ./app
COPY prompts ./prompts
RUN uv sync --locked --no-dev

# Not root inside the container.
RUN useradd --create-home mizan
USER mizan

# Railway sets $PORT.
CMD ["sh", "-c", "exec /srv/.venv/bin/uvicorn app.main:create_app --factory --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --no-access-log"]
