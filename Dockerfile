FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY haiku ./haiku
RUN uv sync --frozen --no-default-groups
EXPOSE 8000
# Compose mounts haiku.love.yaml into /app.
CMD ["uv", "run", "--no-sync", "python", "-m", "haiku.love.server", "--host", "0.0.0.0"]
