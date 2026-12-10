"""원본 CSV 열·BOM·PNG·metadata·ZIP·선택적 MP4를 유지한다."""

from __future__ import annotations

import csv
import json
import uuid
import zipfile
from pathlib import Path

import cv2

from .config import JPEG_QUALITY, PREVIEW_SIZE, RESULT_FILES, canonical_id
from .errors import VisionError

FRAME_FIELDS = [
    "frame", "seconds", "video_seconds", "shrimp", "feed", "tracked", "valid",
    "mean_speed", "median_speed", "feed_area", "dot_area", "total_area", "dot_count",
    "processing_fps", "roi_count", "roi_mean_speed", "roi_observed_shrimp_seconds",
    "roi_mean_tracklet_seconds", "roi_completed_tracklets", "decode_ms", "predict_ms",
    "tracking_ms", "mask_ms", "output_ms",
]
TRACK_FIELDS = ["frame", "seconds", "track_id", "center_x", "center_y", "distance_px",
                "speed_px_per_sec", "inside_roi"]


def preview_jpeg(frame):
    """추론 해상도와 무관하게 원본 최대 변·JPEG 품질로 표시 이미지를 만든다."""
    h, w = frame.shape[:2]
    scale = min(1., PREVIEW_SIZE / max(h, w))
    if scale < 1:
        frame = cv2.resize(frame, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    ok, data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        raise VisionError("preview_failed", "JPEG 인코딩에 실패했습니다.")
    return data.tobytes()


def reserve_run(output_dir: Path, run_id: str | None = None):
    """새 폴더만 배타적으로 생성한다. 충돌 시 기존 metadata에도 접근하지 않는다."""
    rid = canonical_id(run_id) if run_id is not None else str(uuid.uuid4())
    parent = (output_dir / "runs").resolve()
    if parent.parent != output_dir.resolve():
        raise VisionError("unsafe_output", "runs 폴더가 출력 경로 밖을 가리킵니다.")
    parent.mkdir(parents=True, exist_ok=True)
    path = parent / rid
    try:
        path.mkdir(exist_ok=False)
    except FileExistsError:
        raise VisionError("id_conflict", "이미 존재하는 실행 ID입니다.") from None
    if path.resolve().parent != parent:
        raise VisionError("invalid_id", "출력 경로를 벗어난 실행입니다.")
    return rid, path


def write_metadata(out: Path, metadata: dict):
    """이 실행이 소유한 새 metadata만 기록한다."""
    (out / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def result_files(out: Path):
    """워커 저널과 분리된 기존 결과만 나열한다."""
    return [dict(name=p.name, bytes=p.stat().st_size)
            for p in sorted(out.iterdir()) if p.is_file() and p.name in RESULT_FILES]


class RunExports:
    """분석별 파일 핸들을 소유하고 종료 경로마다 한 번씩 닫는다."""

    def __init__(self, out: Path, save_video: bool, sample_fps: float, size: tuple[int, int]):
        self.out = out
        self.fh = self.th = self.vw = None
        self.video_saved = False
        self.frames = 0
        try:
            self.fh = (out / "frame_metrics.csv").open("x", newline="", encoding="utf-8-sig")
            self.writer = csv.DictWriter(self.fh, fieldnames=FRAME_FIELDS)
            self.writer.writeheader()
            self.th = (out / "tracking.csv").open("x", newline="", encoding="utf-8-sig")
            self.tracks = csv.writer(self.th)
            self.tracks.writerow(TRACK_FIELDS)
            if save_video:
                self.vw = cv2.VideoWriter(str(out / "analysis.mp4"),
                                          cv2.VideoWriter_fourcc(*"mp4v"), sample_fps, size)
                if not self.vw.isOpened():
                    raise VisionError("video_writer_failed", "MP4 writer를 열 수 없습니다.")
        except Exception:
            self.close()
            raise

    def track(self, row):
        """원본 추적 CSV 열 순서를 유지한다."""
        self.tracks.writerow(row)

    def video(self, overlay):
        """표본마다 선택적 MP4 한 프레임을 쓴다."""
        if self.vw is not None:
            self.vw.write(overlay)
        self.frames += 1

    def frame(self, row):
        """모든 분석 행을 저장하고 원본처럼 10행마다 flush한다."""
        self.writer.writerow(row)
        if self.frames % 10 == 0:
            self.fh.flush()
            self.th.flush()

    def close(self):
        """오류·중지·정상 완료 모두 파일과 writer를 해제한다."""
        for name in ("fh", "th"):
            handle = getattr(self, name)
            if handle is not None:
                handle.close()
                setattr(self, name, None)
        if self.vw is not None:
            self.vw.release()
            self.vw = None
        self.video_saved = (self.out / "analysis.mp4").is_file() and self.frames > 0

    def finalize(self, metadata, behavior, first, count):
        """원본 파일 구성과 압축 방법을 유지하고 저널은 포함하지 않는다."""
        if behavior is not None and count:
            behavior.save(self.out, first)
        write_metadata(self.out, metadata)
        if count:
            with zipfile.ZipFile(self.out / "results.zip", "x", zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
                for p in self.out.iterdir():
                    if p.is_file() and p.name in RESULT_FILES and p.name != "results.zip":
                        archive.write(p, p.name, compress_type=(
                            zipfile.ZIP_STORED if p.suffix == ".mp4" else zipfile.ZIP_DEFLATED))
