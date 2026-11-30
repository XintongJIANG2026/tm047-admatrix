FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY server ./server
COPY web/dist ./web/dist
COPY release-evidence/demo_metadata.json release-evidence/demo_weekly.tsv release-evidence/demo_materials.csv ./release-evidence/

RUN mkdir -p /data/private && chown -R 10001:10001 /data && chmod 700 /data/private
ENV ADMATRIX_PRIVATE_DIR=/data/private

USER 10001:10001
WORKDIR /app/server
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3).close()"

CMD ["python", "container_main.py"]
