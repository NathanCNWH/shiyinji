FROM python:3.12-slim-trixie
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Asia/Shanghai DATA_DIR=/data
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt THIRD_PARTY_NOTICES.md ./
RUN pip install --no-cache-dir -r requirements.txt
# Keep inference dependencies isolated. Operators mount their own model weights.
RUN python -m venv /opt/asr/qwen/.venv \
    && /opt/asr/qwen/.venv/bin/python -m pip install --no-cache-dir \
        numpy==2.6.0 sherpa-onnx==2.0.4 sherpa-onnx-core==2.0.4 \
    && mkdir -p /opt/asr/qwen/models /opt/asr/qwen/cache /opt/asr/qwen/tmp /opt/asr/speakers /updates
ENV DIARY_LOCAL_ASR_ROOT=/opt/asr
COPY app ./app
EXPOSE 8000
HEALTHCHECK --interval=30s --start-period=15s --timeout=5s CMD python -c "import urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:8000/api/health',timeout=4).read()"
CMD ["python","-m","uvicorn","app.main:app","--host","0.0.0.0","--port","8000","--no-access-log"]
