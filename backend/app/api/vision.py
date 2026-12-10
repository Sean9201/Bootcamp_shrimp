"""공개 영상 API. 추론과 이미지 디코딩은 독립 worker에 위임한다."""

import asyncio
import json
import math
import time
from typing import Literal

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.errors import ApiError
from app.services.vision_worker import API_VERSION, RESULT_VERSION, TERMINAL, input_id, job_id, protocol_error

router = APIRouter(prefix="/api/v1/vision", tags=["vision"])
MAX_CURSOR = 2**63 - 1


class VisionRequest(BaseModel):
    """단위·불리언을 명시적으로 검증하고 시스템 경로 입력을 받지 않는다."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    video_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    start: float = Field(0., ge=0)
    seconds: float = Field(60., gt=0, le=7200)
    stride: int = Field(3, ge=1, le=30)
    trails: bool = True
    dots: bool = True
    save_video: bool = False
    roi: list[float] | None = Field(None, min_length=4, max_length=4)

    @field_validator("roi")
    @classmethod
    def roi_bounds(cls, value):
        """원본 프레임 기준 정규화 xyxy를 유지한다."""
        if value is not None and not (all(math.isfinite(x) and 0 <= x <= 1 for x in value)
                                       and value[0] < value[2] and value[1] < value[3]):
            raise ValueError("ROI는 정규화 xyxy 네 값이어야 합니다.")
        return value


class ControlRequest(BaseModel):
    """작업 수명 제어만 허용한다."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["pause", "resume", "stop"]


def client(request):
    """음향 EventBus와 분리된 클라이언트를 조회한다."""
    return request.app.state.vision


@router.get("/health")
async def health(request: Request):
    """worker 부재도 기존 음향 health를 변경하지 않는다."""
    return await client(request).health()


@router.get("/videos")
async def videos(request: Request, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200)):
    """기존 영상은 허용 목록의 식별자로 참조한다."""
    return await client(request).videos(offset, limit)


@router.get("/videos/{video_id}/first-frame")
async def first_frame(video_id: str, request: Request, start: float = Query(0, ge=0)):
    """분석 시작 전의 원본 프레임 JPEG를 반환한다."""
    input_id(video_id)
    if not math.isfinite(start):
        raise ApiError(422, "vision_invalid_start", "시작 시간은 유한한 초여야 합니다.")
    data, info = await client(request).fetch(f"/videos/{video_id}/first-frame", params={"start": start}, binary=True)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store", **info})


@router.post("/jobs", status_code=202)
async def start(body: VisionRequest, request: Request, idempotency_key: str | None = Header(None)):
    """시작을 자동 재전송하지 않으며 멱등 키는 worker가 보존한다."""
    result = await client(request).start(body.model_dump(), idempotency_key)
    await request.app.state.vision_history.remember(result, body.model_dump())
    return result


@router.get("/jobs/{rid}")
async def state(rid: str, request: Request):
    """영상 상태·진행률을 음향 DB와 독립적으로 조회한다."""
    return await client(request).state(rid)


@router.post("/jobs/{rid}/control")
async def control(rid: str, body: ControlRequest, request: Request):
    """stop만 작업 중지를 요청하며 HTTP 연결 해제는 요청하지 않는다."""
    data = await client(request).fetch(f"/jobs/{job_id(rid)}/control", method="POST", payload=body.model_dump())
    if not isinstance(data, dict) or data.get("accepted") is not True or data.get("action") != body.action:
        raise protocol_error()
    return dict(api_version=API_VERSION, accepted=True, action=body.action)


@router.get("/jobs/{rid}/preview")
async def preview(rid: str, request: Request):
    """최신 분석 이미지 하나만 조회한다."""
    data, _ = await client(request).fetch(f"/jobs/{job_id(rid)}/preview", binary=True)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/jobs/{rid}/trajectory")
async def trajectory(rid: str, request: Request):
    """누적 경로 PNG를 숫자 이벤트와 분리하여 조회한다."""
    data, _ = await client(request).fetch(f"/jobs/{job_id(rid)}/trajectory", binary=True)
    return Response(data, media_type="image/png", headers={"Cache-Control": "no-store"})


def sse(event, seq=None):
    """작업 seq만 SSE id에 넣고 전송 오류에는 새 순번을 만들지 않는다."""
    prefix = f"id: {seq}\n" if seq is not None else ""
    return prefix + "event: vision\ndata: " + json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n\n"


@router.get("/jobs/{rid}/events")
async def events(rid: str, request: Request, after: int | None = Query(None, ge=0, le=MAX_CURSOR)):
    """유한 worker 페이지를 순서대로 중계하고 연결 해제 시 조회만 끝낸다."""
    job_id(rid)
    if after is None:
        value = request.headers.get("Last-Event-ID", "0")
        if len(value) > 19 or not value.isascii() or not value.isdecimal() or int(value) > MAX_CURSOR:
            raise ApiError(422, "vision_invalid_cursor", "이벤트 순번을 확인하세요.")
        after = int(value)
    worker = client(request)
    await worker.state(rid)
    first = await worker.events(rid, after)

    async def stream():
        """메모리에 한 페이지만 보관하고 별도 이벤트 버퍼는 만들지 않는다."""
        cursor, page, ping = after, first, time.monotonic()
        try:
            while True:
                for event in page:
                    if await request.is_disconnected():
                        return
                    cursor = event["seq"]
                    yield sse(event, cursor)
                    if event["type"] == "done":
                        return
                if await request.is_disconnected():
                    return
                if not page:
                    current = await worker.state(rid)
                    if current["status"] in TERMINAL:
                        yield sse(dict(type="job_snapshot", api_version=API_VERSION, job=current))
                        return
                    if time.monotonic() - ping >= 15:
                        yield ": keepalive\n\n"
                        ping = time.monotonic()
                    await asyncio.sleep(worker.settings.vision_event_poll_sec)
                page = await worker.events(rid, cursor)
        except ApiError as exc:
            yield sse(dict(type="transport_error", api_version=API_VERSION, code=exc.code,
                           message=exc.message, after=cursor, retryable=True))

    return StreamingResponse(stream(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/jobs/{rid}/results")
async def results(rid: str, request: Request):
    """Phase 5에서 사용할 버전·결과 참조만 제공하며 DB를 변경하지 않는다."""
    current = await client(request).state(rid)
    return dict(api_version=API_VERSION, result_version=current.get("result_version", RESULT_VERSION),
                run_id=rid, files=current["files"])


@router.get("/jobs/{rid}/results/{name}")
async def download(rid: str, name: str, request: Request):
    """허용된 결과만 고정 chunk로 전달한다."""
    body, headers, close = await client(request).download(rid, name)
    return StreamingResponse(body, media_type="application/octet-stream", headers=headers,
                             background=BackgroundTask(close))
