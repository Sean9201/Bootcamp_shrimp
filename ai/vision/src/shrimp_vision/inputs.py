"""읽기 전용 영상 목록과 모델 없는 첫 프레임 조회."""

import hashlib
import math
import re
import threading

from .config import VIDEO_EXTENSIONS
from .errors import VisionError
from .paths import reject_links


class InputCatalog:
    """영상 본문을 읽거나 복사하지 않고 메타데이터로 식별한다."""

    def __init__(self, settings):
        self.settings = settings
        self._preview_lock = threading.Lock()

    @staticmethod
    def _item(path):
        """파일 변경 시 식별자도 바뀌도록 크기·mtime을 포함한다."""
        info = path.stat()
        signature = f"{path.name}\0{info.st_size}\0{info.st_mtime_ns}".encode("utf-8")
        return dict(video_id=hashlib.sha256(signature).hexdigest(), name=path.name, size_bytes=info.st_size)

    def _entries(self):
        """모든 접근에서 링크 검사를 반복하고 잘못된 항목은 목록에서 제외한다."""
        result = []
        reject_links(self.settings.video_dir)
        try:
            entries = list(self.settings.video_dir.iterdir())
        except OSError:
            raise VisionError("input_unavailable", "허용 영상 폴더에 접근할 수 없습니다.") from None
        for entry in entries:
            if entry.suffix.lower() not in VIDEO_EXTENSIONS:
                continue
            try:
                path = self.settings.video_path(entry.name)
                item = self._item(path)
                if item["size_bytes"]:
                    result.append(item)
            except (VisionError, OSError):
                continue
        return sorted(result, key=lambda x: (x["name"].casefold(), x["name"]))

    def list(self, offset=0, limit=50):
        """일반 목록은 페이지로 제한하며 절대 경로를 반환하지 않는다."""
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 200:
            raise VisionError("invalid_page", "영상 목록 페이지를 확인하세요.")
        entries = self._entries()
        return dict(items=entries[offset:offset+limit], total=len(entries), offset=offset, limit=limit)

    def resolve(self, video_id):
        """공개 식별자를 검증된 파일명으로만 변환한다."""
        if not isinstance(video_id, str) or not re.fullmatch(r"[0-9a-f]{64}", video_id):
            raise VisionError("invalid_video_id", "올바른 영상 ID가 아닙니다.")
        for item in self._entries():
            if item["video_id"] == video_id:
                path = self.settings.video_path(item["name"])
                if self._item(path)["video_id"] != video_id:
                    raise VisionError("input_changed", "입력 영상이 변경되었습니다.")
                return path
        raise VisionError("video_not_found", "허용된 영상 목록에 없는 ID입니다.")

    def first_frame(self, video_id, start=0.):
        """GPU·모델 준비 없이 한 프레임만 읽고 디코더를 해제한다."""
        if isinstance(start, bool) or not isinstance(start, (int, float)) or not math.isfinite(start) or start < 0:
            raise VisionError("invalid_start", "시작 시간은 0 이상 유한한 초입니다.")
        path = self.resolve(video_id)
        if not self._preview_lock.acquire(blocking=False):
            raise VisionError("preview_busy", "첫 프레임 디코딩이 진행 중입니다.")
        cap = None
        try:
            import cv2
            from .exports import preview_jpeg

            cap = cv2.VideoCapture(str(path))
            fps, total = cap.get(cv2.CAP_PROP_FPS), cap.get(cv2.CAP_PROP_FRAME_COUNT)
            if not cap.isOpened() or not math.isfinite(fps) or fps <= 0 or not math.isfinite(total) or total < 1:
                raise VisionError("invalid_video", "영상의 프레임 정보를 읽을 수 없습니다.")
            index = round(start * fps)
            if index >= total:
                raise VisionError("invalid_start", "시작 시간이 영상 범위를 벗어났습니다.")
            cap.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, frame = cap.read()
            if not ok:
                raise VisionError("invalid_video", "선택한 첫 프레임을 읽을 수 없습니다.")
            if self._item(path)["video_id"] != video_id:
                raise VisionError("input_changed", "입력 영상이 변경되었습니다.")
            height, width = frame.shape[:2]
            return preview_jpeg(frame), dict(width=width, height=height, source_fps=fps)
        finally:
            if cap is not None:
                cap.release()
            self._preview_lock.release()
