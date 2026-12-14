# TickTechTalk — 서버 하나(8000)가 화면·소리 분석·영상(YOLO) 분석을 모두 낸다.
# 빌드:  docker compose build      실행:  docker compose up -d      → http://localhost:8000
# 모델·녹음·영상·DB 는 이미지에 넣지 않고 docker-compose.yml 의 볼륨으로 연결한다(git 제외 파일, 용량).

# 서버 쪽 Python 판(개발 환경 ..\.venv 와 같음). 다른 판이 필요하면 --build-arg PYTHON_VERSION=3.13
ARG PYTHON_VERSION=3.14

# ---------- 1) 화면 빌드 ----------
FROM node:20-slim AS web
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- 2) 서버 ----------
FROM python:${PYTHON_VERSION}-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# opencv(ultralytics 가 쓰는 opencv-python)에 필요한 시스템 라이브러리, soundfile 용 libsndfile
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libsndfile1 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app

# torch 는 CPU 전용 판을 먼저(이미지가 수 GB 작아짐). 그 판이 없으면 일반 판으로
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch==2.15.0 torchvision==0.29.2 \
 || pip install torch==2.15.0 torchvision==0.29.2
COPY backend/requirements.txt backend/requirements.txt
COPY ai/requirements.txt ai/requirements.txt
RUN pip install -r backend/requirements.txt -r ai/requirements.txt

# 분석 엔진(shrimp_ai) → 서버 코드 → 빌드된 화면
COPY ai/pyproject.toml ai/README.md ai/
COPY ai/src ai/src
RUN pip install --no-deps ./ai
COPY backend/app backend/app
COPY --from=web /app/frontend/dist frontend/dist

# 경로는 개발 때와 같은 배치(/app/backend 기준 ../ai/artifacts, ../data_pipeline/data, ./data)라 설정을 바꿀 필요가 없다
WORKDIR /app/backend
ENV SHRIMP_YOLO_DEVICE=cpu SHRIMP_YOLO_WARMUP=true
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)" || exit 1
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
