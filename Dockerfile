FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 CAREEROS_HOME=/data CAREEROS_HOST=0.0.0.0
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install . && useradd -m app && mkdir /data && chown app /data
COPY deploy/container-entrypoint.sh /usr/local/bin/careeros-entrypoint
RUN chmod 755 /usr/local/bin/careeros-entrypoint
USER root
VOLUME /data
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import os,urllib.request; p=os.getenv('CAREEROS_PORT') or os.getenv('PORT','8765'); urllib.request.urlopen(f'http://127.0.0.1:{p}/api/health',timeout=4)"
ENTRYPOINT ["/usr/local/bin/careeros-entrypoint"]
CMD ["python", "-m", "careeros", "serve"]
