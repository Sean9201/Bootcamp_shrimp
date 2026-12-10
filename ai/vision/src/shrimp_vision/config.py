"""경로·요청 검증. 연구 상수와 외부 자원 위치를 구분한다."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from pathlib import Path

from .errors import VisionError

IMGSZ = 1280
CONFIDENCE = 0.25
MAX_DETECTIONS = 500
PREVIEW_SIZE = 720
JPEG_QUALITY = 78
VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv"}
RESULT_FILES = frozenset({
    "frame_metrics.csv", "tracking.csv", "metadata.json", "analysis.mp4",
    "results.zip", "occupancy.png", "movement.png", "trajectories.png",
    "speed_histogram.csv", "behavior_grids.csv",
})


def canonical_id(value: str) -> str:
    """UUID 이외의 경로와 비표준 표기를 거부한다."""
    try:
        result = str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise VisionError("invalid_id", "올바른 실행 UUID가 아닙니다.") from None
    if result != value:
        raise VisionError("invalid_id", "실행 UUID는 표준 소문자 표기여야 합니다.")
    return result


@dataclass(frozen=True)
class Settings:
    """모델·입력은 외부 읽기 전용 참조, 출력은 별도 위치로 받는다."""

    model_dir: Path
    video_dir: Path
    output_dir: Path
    device: str = "xpu"
    expected_device: str = "GPU.0"
    model_label: str | None = None

    def __post_init__(self):
        for name in ("model_dir", "video_dir", "output_dir"):
            object.__setattr__(self, name, Path(getattr(self, name)).resolve())
        if self.device != "xpu" or not self.expected_device.startswith("GPU"):
            raise VisionError("invalid_device", "기존 xpu 선택자와 실제 GPU 장치만 허용합니다.")
        if not self.video_dir.is_dir():
            raise VisionError("invalid_video_root", "입력 영상 폴더가 없습니다.")
        for readonly in (self.model_dir, self.video_dir):
            if (self.output_dir == readonly or self.output_dir in readonly.parents
                    or readonly in self.output_dir.parents):
                raise VisionError("unsafe_output", "출력은 모델·영상 경로와 분리해야 합니다.")
        if self.output_dir == Path(self.output_dir.anchor):
            raise VisionError("unsafe_output", "파일시스템 루트를 출력 경로로 사용할 수 없습니다.")
        if self.model_label is None:
            label = str(Path(self.model_dir.parent.name) / self.model_dir.name)
            object.__setattr__(self, "model_label", label)

    def video_path(self, name: str) -> Path:
        """입력 폴더 바로 아래 파일만 읽고 링크를 통한 탈출도 거부한다."""
        if (not isinstance(name, str) or not name or name != Path(name).name
                or any(c in name for c in ("/", "\\", ":", "\0"))):
            raise VisionError("invalid_video_path", "영상 파일명만 지정하세요.")
        path = (self.video_dir / name).resolve()
        if (path.parent != self.video_dir or not path.is_file()
                or path.suffix.lower() not in VIDEO_EXTENSIONS):
            raise VisionError("invalid_video_path", "허용된 입력 영상 파일이 아닙니다.")
        return path


@dataclass(frozen=True)
class RunRequest:
    """원본 분석 옵션. 표시 옵션은 면적 계산을 중지하지 않는다."""

    name: str
    stride: int = 3
    start: float = 0.0
    seconds: float = 60.0
    trails: bool = True
    dots: bool = True
    save_video: bool = False
    roi: tuple[float, float, float, float] | None = None

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name:
            raise VisionError("invalid_request", "영상 이름이 필요합니다.")
        if type(self.stride) is not int or not 1 <= self.stride <= 30:
            raise VisionError("invalid_request", "stride는 1~30 정수여야 합니다.")
        for name in ("start", "seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise VisionError("invalid_request", "시간은 유한한 숫자여야 합니다.")
        if self.start < 0 or not 0 < self.seconds <= 7200:
            raise VisionError("invalid_request", "분석 시작·길이 범위를 확인하세요.")
        if any(type(getattr(self, n)) is not bool for n in ("trails", "dots", "save_video")):
            raise VisionError("invalid_request", "표시·저장 옵션은 불리언이어야 합니다.")
        if self.roi is not None:
            r = self.roi
            try:
                valid = (len(r) == 4 and all(math.isfinite(x) and 0 <= x <= 1 for x in r)
                         and r[0] < r[2] and r[1] < r[3])
            except (TypeError, ValueError):
                valid = False
            if not valid:
                raise VisionError("invalid_roi", "ROI는 정규화 xyxy 네 값이어야 합니다.")
            object.__setattr__(self, "roi", tuple(r))
