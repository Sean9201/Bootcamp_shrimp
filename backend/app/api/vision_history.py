"""영상 전용 DB 조회와 안전한 기존 결과 중계."""

import asyncio

from fastapi import APIRouter, Query, Request

from app.api.vision import download
from app.core.errors import ApiError
from app.services.vision_history import legacy_preview
from app.services.vision_worker import job_id

router = APIRouter(prefix="/api/v1/vision", tags=["vision-history"])


@router.get("/history/status")
async def status(request: Request):
    """비활성화와 저장소 오류를 구분한다."""
    return request.app.state.vision_history.status()


@router.get("/history")
async def history(request: Request, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200)):
    """영상을 읽지 않고 페이지의 요약 레코드만 조회한다."""
    return await asyncio.to_thread(request.app.state.vision_history.list, offset, limit)


@router.get("/history/{rid}")
async def detail(rid: str, request: Request):
    """워커가 중단돼도 저장된 이력은 조회한다."""
    job_id(rid)
    return await asyncio.to_thread(request.app.state.vision_history.get, rid)


@router.get("/history/{rid}/results/{name}")
async def result(rid: str, name: str, request: Request):
    """DB에 기록된 결과만 기존 허용 목록 다운로드로 전달한다."""
    record = await asyncio.to_thread(request.app.state.vision_history.get, rid)
    if name not in {f["name"] for f in record["files"]}:
        raise ApiError(404, "vision_result_not_found", "기록된 영상 결과 파일이 없습니다.")
    return await download(rid, name, request)


@router.get("/legacy-preview")
async def legacy(request: Request):
    """원본 결과는 가져오지 않고 상태 미리보기만 제공한다."""
    return await asyncio.to_thread(legacy_preview, request.app.state.settings.vision_legacy_results_dir)
