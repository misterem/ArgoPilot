# Stage 1: install the locked runtime packages. uv stays in this stage.
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.12.10 /uv /bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
WORKDIR /app
# Before the code, so a code change reuses the installed packages.
COPY pyproject.toml uv.lock ./
# --locked: the build fails when uv.lock does not match pyproject.toml.
RUN uv sync --locked --no-dev --no-cache

# Stage 2: the image that runs.
FROM python:3.12-slim
RUN useradd --no-create-home app
WORKDIR /app
COPY --from=build /app/.venv .venv
COPY . .
USER app
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
EXPOSE 8001
# 0.0.0.0: on 127.0.0.1 the service would be reachable only from inside its own container.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8001"]
