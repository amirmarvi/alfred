FROM python:3.12-slim
RUN pip install --no-cache-dir "fastapi>=0.115" "uvicorn>=0.30" "python-multipart>=0.0.9" "cryptography>=42" "httpx>=0.27" "segno>=1.6" "websockets>=13"
WORKDIR /app
COPY hub.py billing.py i18n.py relay.py crew.py ./
COPY static ./static
ENV HUB_DATA=/data PYTHONUNBUFFERED=1
CMD ["uvicorn", "hub:app", "--host", "127.0.0.1", "--port", "8020", "--proxy-headers", "--forwarded-allow-ips", "*"]
