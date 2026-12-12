"""영상 분석(YOLO 이동 탐지) 서비스: 영상 목록·업로드·미리보기, 분석 실행·제어, 결과 파일.

분석 자체는 ai 패키지(shrimp_ai.vision). 여기서는 파일 위치·동시 실행 제한·제어 신호만 다룬다.
한 번에 분석 하나만 돈다(검출 모델 하나를 같이 쓰고, 노트북 GPU 하나로 두 개를 돌리면 둘 다 느려짐).
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path

from fastapi import UploadFile

from shrimp_ai.vision import VideoAnalyzer, VideoRequest, YoloDetector, read_preview

from app.core.config import Settings
from app.core.errors import ApiError

log = logging.getLogger(__name__)

VIDEO_EXT = {".mp4", ".avi", ".mov", ".mkv"}
RESULT_FILES = {"frame_metrics.csv", "tracking.csv", "metadata.json", "analysis.mp4", "results.zip", "occupancy.png",
                "movement.png", "trajectories.png", "speed_histogram.csv", "behavior_grids.csv"}
ACTIONS = {"pause", "resume", "stop"}
COPY_CHUNK = 4 * 1024 * 1024
UNIQUE_PREFIX_LEN = 8


def line(e: dict) -> str:
    """NDJSON 한 줄."""
    return json.dumps(e, ensure_ascii=False, allow_nan=False) + "\n"


class VideoService:
    """앱 하나에 하나. 검출 모델은 첫 분석 때 읽어 두고 계속 쓴다."""

    def __init__(self, s: Settings, detector: YoloDetector | None = None):
        self.s = s
        self.dir = Path(s.video_dir)
        self.results = s.video_results_dir
        self.detector = detector or YoloDetector(s.yolo_model_dir, s.yolo_device)
        self._run_lock = threading.Lock()          # 동시에 하나만
        self._state_lock = threading.Lock()
        self._active: dict[str, dict[str, threading.Event]] = {}
        self.warm = "off"                          # off | warming | ready | no_video | failed

    # ------------------------------------------------------------ 영상 파일
    def status(self) -> dict:
        return {"model": self.detector.available, "device": self.s.yolo_device, "videos": len(self.list_videos()),
                "warm": self.warm}

    def start_warmup(self) -> None:
        """첫 영상의 첫 프레임으로 YOLO 를 미리 올린다(백그라운드). 시연 중 첫 분석 대기를 없앤다."""
        if not self.detector.available:
            return
        self.warm = "warming"
        threading.Thread(target=self._warmup, name="yolo-warmup", daemon=True).start()

    def _warmup(self) -> None:
        import cv2
        try:
            videos = self.list_videos()
            if not videos:
                self.warm = "no_video"
                return
            cap = cv2.VideoCapture(str(self.dir / videos[0]["name"]))
            ok, frame = cap.read()
            cap.release()
            if not ok:
                raise RuntimeError("첫 프레임을 읽을 수 없음")
            device = self.detector.warmup(frame)
            self.warm = "ready"
            log.info("YOLO 준비 완료 (%s)", device)
        except Exception as e:  # 실패해도 분석 때 다시 시도한다
            self.warm = "failed"
            log.warning("YOLO 미리 올리기 실패: %s", e)

    def list_videos(self) -> list[dict]:
        if not self.dir.is_dir():
            return []
        return [{"name": p.name, "size_mb": round(p.stat().st_size / 1e6, 1)}
                for p in sorted(self.dir.iterdir()) if p.is_file() and p.suffix.lower() in VIDEO_EXT]

    def path(self, name: str) -> Path:
        """영상 폴더 바로 아래 파일만(경로 이동 차단)."""
        p = (self.dir / name).resolve()
        if p.parent != self.dir.resolve() or not p.is_file() or p.suffix.lower() not in VIDEO_EXT:
            raise ApiError(404, "video_not_found", f"영상 '{name}' 이(가) 없습니다.")
        return p

    def save_upload(self, file: UploadFile) -> dict:
        name = Path((file.filename or "").replace("\\", "/")).name
        if not name or Path(name).suffix.lower() not in VIDEO_EXT:
            raise ApiError(400, "invalid_video", "mp4·avi·mov·mkv 영상만 올릴 수 있습니다.")
        self.dir.mkdir(parents=True, exist_ok=True)
        dst = self.dir / name
        if dst.exists():
            dst = self.dir / f"{uuid.uuid4().hex[:UNIQUE_PREFIX_LEN]}_{name}"
        limit, n = self.s.max_video_upload_mb * 1024 * 1024, 0
        try:
            with dst.open("xb") as out:
                while chunk := file.file.read(COPY_CHUNK):
                    n += len(chunk)
                    if n > limit:
                        raise ApiError(413, "file_too_large", f"파일이 {self.s.max_video_upload_mb} MB 를 넘습니다.")
                    out.write(chunk)
        except ApiError:
            dst.unlink(missing_ok=True)
            raise
        finally:
            file.file.close()
        return {"name": dst.name}

    def preview(self, name: str, start: float) -> dict:
        try:
            return read_preview(self.path(name), start)
        except ValueError as e:
            raise ApiError(400, "invalid_video", str(e)) from None

    # ------------------------------------------------------------ 분석
    def check_ready(self) -> None:
        if not self.detector.available:
            raise ApiError(503, "vision_model_missing",
                           f"YOLO 모델이 없습니다({self.s.yolo_model_dir}). ai/artifacts/yolo 에 모델을 넣으세요.")

    def stream(self, name: str, run_id: str, req: VideoRequest) -> Iterator[str]:
        """분석 이벤트 NDJSON. 연결이 끊겨 스트림이 닫히면 분석도 멈춘다."""
        path = self.path(name)
        self.check_ready()
        out = self.results / run_id
        if out.exists():
            raise ApiError(409, "run_exists", "같은 분석 ID 가 이미 있습니다.")

        def gen():
            if not self._run_lock.acquire(blocking=False):
                yield line({"type": "error", "message": "다른 영상 분석이 진행 중입니다. 끝나거나 중지한 뒤 다시 시작하세요."})
                yield line({"type": "done", "status": "error", "frames": 0, "result_id": None, "video_saved": False,
                            "stage_ms": {}})
                return
            ctl = {"stop": threading.Event(), "pause": threading.Event()}
            with self._state_lock:
                self._active[run_id] = ctl
            try:
                for ev in VideoAnalyzer(self.detector).run(path, req, out, ctl["stop"], ctl["pause"],
                                                           {"model": str(self.s.yolo_model_dir)}):
                    yield line(ev)
            finally:
                ctl["stop"].set()
                with self._state_lock:
                    self._active.pop(run_id, None)
                self._run_lock.release()
        return gen()

    def control(self, run_id: str, action: str) -> dict:
        if action not in ACTIONS:
            raise ApiError(400, "unknown_action", "pause·resume·stop 중 하나여야 합니다.")
        with self._state_lock:
            ctl = self._active.get(run_id)
            if ctl is None:
                raise ApiError(404, "run_not_active", "진행 중인 분석이 아닙니다.")
            if action == "stop":
                ctl["stop"].set()
                ctl["pause"].clear()
            elif action == "pause":
                ctl["pause"].set()
            else:
                ctl["pause"].clear()
        return {"accepted": True}

    def result_file(self, run_id: str, name: str) -> Path:
        if name not in RESULT_FILES:
            raise ApiError(404, "result_not_found", "없는 결과 파일입니다.")
        p = self.results / run_id / name
        if not p.is_file():
            raise ApiError(404, "result_not_found", "결과 파일이 없습니다.")
        return p

    def shutdown(self) -> None:
        """서버 종료 시 진행 중 분석을 멈춘다."""
        with self._state_lock:
            for ctl in self._active.values():
                ctl["stop"].set()
                ctl["pause"].clear()

