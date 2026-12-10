"""루프백 전용 내부 워커. 기존 FastAPI·DB·음향 앱을 import하지 않는다."""

from __future__ import annotations

import ipaddress
import json
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException

from .config import RESULT_FILES, RunRequest, Settings, canonical_id
from .errors import VisionError
from .jobs import JobManager
from .runtime import gpu_status


def _loopback(host):
    """DNS 이름을 외부 주소로 확장하지 않고 루프백만 허용한다."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except (ValueError, TypeError):
        return False


def _error(code, message, status):
    """내부 HTTP 오류도 일관된 JSON으로 반환한다."""
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


class JobBody(BaseModel):
    """서버가 UUID를 발급하므로 클라이언트 run_id를 받지 않는다."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str
    stride: int = Field(3, ge=1, le=30)
    start: float = Field(0, ge=0)
    seconds: float = Field(60, gt=0, le=7200)
    trails: bool = True
    dots: bool = True
    save_video: bool = False
    roi: list[float] | None = None


class ControlBody(BaseModel):
    """프레임 경계 제어 요청."""

    model_config = ConfigDict(extra="forbid")
    action: str


def create_app(settings: Settings, *, manager=None) -> FastAPI:
    """독립 앱을 만들고 수명 종료 시 작업을 마감한다."""
    jobs = manager if manager is not None else JobManager(settings)

    @asynccontextmanager
    async def lifespan(app):
        yield
        if not jobs.shutdown(timeout=30):
            raise RuntimeError("영상 워커 종료 제한 시간 안에 네이티브 추론이 끝나지 않았습니다.")

    app = FastAPI(title="shrimp_vision internal worker", version="0.1.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None)
    app.state.jobs = jobs

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        try:
            host = urlsplit("http://" + request.headers.get("host", "")).hostname
            origin = request.headers.get("origin")
            origin_ok = origin is None or (
                urlsplit(origin).scheme in {"http", "https"} and _loopback(urlsplit(origin).hostname))
        except ValueError:
            host, origin_ok = None, False
        if not _loopback(host) or not origin_ok:
            return _error("loopback_only", "로컬 루프백 요청만 허용합니다.", 403)
        return await call_next(request)

    @app.exception_handler(VisionError)
    async def vision_error(request, exc):
        code = exc.code
        status = 404 if code == "job_not_found" else (
            409 if code in {"busy", "id_conflict", "job_not_active"} else (
                503 if code == "worker_closing" else 500 if code == "output_error" else 422))
        return _error(code, str(exc), status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return _error("invalid_request", "입력값을 확인하세요.", 422)

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return _error("http_" + str(exc.status_code), str(exc.detail), exc.status_code)

    @app.get("/internal/v1/status")
    def status():
        return dict(model_present=settings.model_dir.is_dir() and bool(list(settings.model_dir.glob("*.xml"))),
                    requested_device=settings.device, gpu=gpu_status(settings), active_job=jobs.active_id)

    @app.post("/internal/v1/jobs", status_code=202)
    def start(body: JobBody):
        rid = jobs.start(RunRequest(**body.model_dump()))
        return dict(run_id=rid, status=jobs.state(rid)["status"])

    @app.get("/internal/v1/jobs/{rid}")
    def state(rid: str):
        return jobs.state(rid)

    @app.get("/internal/v1/jobs/{rid}/events")
    def events(rid: str, after: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=1000)):
        data = "".join(json.dumps(e, ensure_ascii=False, allow_nan=False) + "\n"
                       for e in jobs.events(rid, after, limit))
        return Response(data, media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})

    @app.get("/internal/v1/jobs/{rid}/preview")
    def preview(rid: str):
        jobs.state(rid)
        data = jobs.preview(rid)
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"}) if data else (
            _error("preview_not_ready", "최신 이미지가 아직 없습니다.", 404))

    @app.post("/internal/v1/jobs/{rid}/control")
    def control(rid: str, body: ControlBody):
        return jobs.control(rid, body.action)

    @app.get("/internal/v1/jobs/{rid}/results/{name}")
    def result(rid: str, name: str):
        jobs.state(rid)
        canonical_id(rid)
        directory = settings.output_dir / "runs" / rid
        path = directory / name
        if (name not in RESULT_FILES or not path.is_file()
                or path.resolve().parent != directory.resolve()
                or directory.resolve().parent != (settings.output_dir / "runs").resolve()):
            return _error("result_not_found", "허용된 결과 파일이 없습니다.", 404)
        return FileResponse(path, filename=name)

    return app


def serve(settings, host="127.0.0.1", port=8766):
    """외부 bind와 다중 프로세스 실행을 제공하지 않는다."""
    if host not in {"127.0.0.1", "::1"}:
        raise VisionError("loopback_only", "워커 bind는 127.0.0.1 또는 ::1만 허용합니다.")
    import uvicorn

    uvicorn.run(create_app(settings), host=host, port=port, workers=1, access_log=False)
