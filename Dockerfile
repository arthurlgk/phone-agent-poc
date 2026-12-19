FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY phone_agent ./phone_agent
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 LOG_SCREENS=0
USER nobody
ENV HOME=/tmp
CMD ["python", "-m", "phone_agent.worker", "start"]
