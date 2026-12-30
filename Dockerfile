FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 CAREEROS_HOME=/data CAREEROS_HOST=0.0.0.0 CAREEROS_PORT=8765
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install . && useradd -m app && mkdir /data && chown app /data
USER app
VOLUME /data
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request as u;u.urlopen('http://127.0.0.1:8765/api/health',timeout=4)"
CMD ["python", "-m", "careeros", "serve"]
