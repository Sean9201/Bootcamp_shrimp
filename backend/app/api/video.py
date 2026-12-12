"""영상 분석(YOLO 이동 탐지) API v1. 형식은 docs/interfaces.md 4.2절. 로직은 services/video.py."""

from __future__ import annotations

import math
import uuid

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from app.core.errors import ApiError

router = APIRouter(prefix="/api/v1/video", tags=["video"])


def service(request: Request):
    """영상 분석 서비스. 패키지(ultralytics·opencv)가 없어 못 만들었으면 503."""
    svc = request.app.state.video
    if svc is None:
        raise ApiError(503, "vision_unavailable", "영상 분석을 쓸 수 없습니다. 패키지를 설치하세요: "
                       "pip install -r ai/requirements.txt", {"reason": request.app.state.video_error})
    return svc


def check_run_id(run_id: str) -> str:
    try:
        return str(uuid.UUID(run_id))
    except ValueError:
        raise ApiError(400, "invalid_run_id", "분석 ID 형식이 잘못되었습니다.") from None


class VideoRun(BaseModel):
    name: str = Field(..., description="영상 파일 이름(목록의 name)")
    run_id: str = Field(..., description="화면이 만든 UUID — 제어·결과 파일에 쓴다")
    stride: int = Field(3, ge=1, le=30, description="이 프레임마다 하나 분석")
    start: float = Field(0, ge=0, description="시작(초)")
    seconds: float = Field(60, gt=0, le=7200, description="길이(초)")
    trails: bool = True
    dots: bool = True
    save_video: bool = False
    roi: list[float] | None = Field(None, description="급이 영역 [x1,y1,x2,y2], 0–1 비율")

    @field_validator("roi")
    @classmethod
    def _roi(cls, r):
        if r is not None and (len(r) != 4 or not all(math.isfinite(x) and 0 <= x <= 1 for x in r)
                              or not (r[0] < r[2] and r[1] < r[3])):
            raise ValueError("급이 영역은 0–1 사이 [x1, y1, x2, y2] 이고 x1<x2, y1<y2 여야 합니다.")
        return r


@router.get("/videos")
def list_videos(svc=Depends(service)):
    """data_pipeline/data/videos 의 영상 목록."""
    return svc.list_videos()


@router.post("/videos")
def upload_video(file: UploadFile = File(...), svc=Depends(service)):
    """영상 올리기 → 영상 폴더에 저장."""
    return svc.save_upload(file)


@router.get("/preview")
def preview(name: str, start: float = Query(0, ge=0), svc=Depends(service)):
    """start 초 프레임(급이 영역 지정용)."""
    if not math.isfinite(start):
        raise ApiError(400, "invalid_start", "시작 시각이 잘못되었습니다.")
    return svc.preview(name, start)


@router.post("/analyses")
def analyze(req: VideoRun, svc=Depends(service)):
    """분석 시작 → NDJSON 스트림(줄마다 이벤트 하나)."""
    from shrimp_ai.vision import VideoRequest

    rid = check_run_id(req.run_id)
    body = svc.stream(req.name, rid, VideoRequest(start=req.start, seconds=req.seconds, stride=req.stride,
                                                   trails=req.trails, dots=req.dots, save_video=req.save_video,
                                                   roi=req.roi))
    return StreamingResponse(body, media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"})


@router.post("/analyses/{run_id}/{action}")
def control(run_id: str, action: str, svc=Depends(service)):
    """pause · resume · stop."""
    return svc.control(check_run_id(run_id), action)


@router.get("/analyses/{run_id}/files/{name}")
def result_file(run_id: str, name: str, svc=Depends(service)):
    p = svc.result_file(check_run_id(run_id), name)
    return FileResponse(p, filename=name)
