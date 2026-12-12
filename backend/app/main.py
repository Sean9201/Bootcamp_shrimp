"""FastAPI 진입점. 실행: uvicorn app.main:app (backend 폴더에서)"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.api.v1 import router as v1
from app.api.video import router as video
from app.core import errors
from app.core.errors import ApiError
from app.core.config import Settings, get_settings
from app.db.session import init_db, make_engine
from app.services.ai_resources import AIResources
from app.services.events import EventBus
from app.services.runner import Runner

log = logging.getLogger(__name__)


def make_video_service(s: Settings):
    """영상 분석 서비스. opencv·ultralytics 가 없으면 (None, 이유) — 음향 분석은 그대로 돈다."""
    try:
        from app.services.video import VideoService
        return VideoService(s), None
    except ImportError as e:
        log.warning("영상 분석 비활성: %s (pip install -r ai/requirements.txt)", e)
        return None, f"{type(e).__name__}: {e}"


def mount_frontend(app: FastAPI, s: Settings) -> None:
    """빌드된 화면(frontend/dist)을 / 에서 낸다. 화면 주소(/analyze 등)는 index.html 로 보낸다."""
    dist = s.frontend_dist.resolve()
    index = dist / "index.html"
    if not (s.serve_frontend and index.is_file()):
        return

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith(("api/", "health")):
            raise ApiError(404, "http_404", "요청한 주소가 없습니다.")
        f = (dist / path).resolve()
        if path and f.is_file() and dist in f.parents:
            return FileResponse(f)
        return FileResponse(index)


def create_app(settings: Settings | None = None) -> FastAPI:
    """설정으로 앱 생성(테스트는 별도 설정을 넘긴다)."""
    s = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = make_engine(s)
        app.state.settings = s
        app.state.sessions = init_db(engine)
        app.state.ai = AIResources(s.ai_artifacts_dir)
        app.state.bus = EventBus()
        app.state.runner = Runner(s, app.state.sessions, app.state.ai, app.state.bus)
        app.state.video, app.state.video_error = make_video_service(s)
        if app.state.video is not None and s.yolo_warmup:
            app.state.video.start_warmup()
        yield
        if app.state.video is not None:
            app.state.video.shutdown()
        app.state.runner.shutdown()
        engine.dispose()

    app = FastAPI(title=s.app_name, version="0.2.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins,
                       allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_headers=["Content-Type"])
    errors.install(app)
    app.include_router(v1)
    app.include_router(video)

    @app.get("/health")
    def health(request: Request):
        """서버 상태 + 분석 엔진·LLM 준비 여부."""
        st = request.app.state
        vision = st.video.status() if st.video is not None else {"model": False, "error": st.video_error}
        return {"status": "ok", "ai": st.ai.status(),
                "llm": {"provider": "gemini", "configured": s.gemini_api_key is not None, "model": s.gemini_model},
                "vision": vision}

    mount_frontend(app, s)               # 가장 마지막: 다른 주소를 가로채지 않게
    return app


app = create_app()
