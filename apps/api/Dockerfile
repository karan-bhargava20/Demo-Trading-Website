FROM ghcr.io/astral-sh/uv:0.11.22 AS uv
FROM python:3.11-slim
COPY --from=uv /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev
COPY app ./app
COPY start.sh market-config.yaml ./
ENV MARKET_CONFIG_BUNDLE=/app/market-config.yaml
CMD ["sh", "/app/start.sh"]
