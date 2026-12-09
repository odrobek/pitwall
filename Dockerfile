FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.3 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY pitwall ./pitwall
RUN uv sync --locked --no-dev --no-editable
ENV PATH="/app/.venv/bin:$PATH"
RUN useradd --uid 10001 --create-home pitwall && mkdir /data && chown pitwall:pitwall /data
USER pitwall
EXPOSE 8000
VOLUME /data
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"
CMD ["python", "-m", "pitwall.server", "--data-dir", "/data"]
