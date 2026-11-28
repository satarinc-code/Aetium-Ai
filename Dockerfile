FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Asia/Bangkok DATA_DIR=/data
WORKDIR /app
COPY requirements*.txt .
RUN pip install --no-cache-dir -r requirements.txt -r requirements-mcp.txt pypdfium2
COPY . .
RUN useradd -u 1000 -m aetium && mkdir -p /data && chown -R aetium /data
USER aetium
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health')"
# 1 worker: ระบบล็อกบทสนทนาและนับโควตาในโปรเซสเดียว (รองรับหลายสิบคนพร้อมกันด้วย threads)
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
