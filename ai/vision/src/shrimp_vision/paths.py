"""영상 입력의 경로·링크 검증. 시스템 경로를 요청 값으로 받지 않는다."""

import stat
from pathlib import Path

from .errors import VisionError


def reject_links(path):
    """Windows junction/reparse point를 포함하여 경로의 링크를 거부한다."""
    path = Path(path).absolute()
    for part in (path, *path.parents):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if part.is_symlink() or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise VisionError("invalid_video_path", "영상 경로의 링크는 허용하지 않습니다.")


def checked_video_path(root, name, extensions):
    """허용 디렉터리의 직접 자식 일반 파일만 선택한다."""
    if (not isinstance(name, str) or not name or name != Path(name).name
            or any(c in name for c in ("/", "\\", ":", "\0"))):
        raise VisionError("invalid_video_path", "영상 파일명만 지정하세요.")
    root = Path(root)
    path = root / name
    reject_links(path)
    resolved = path.resolve()
    if (resolved.parent != root.resolve() or not resolved.is_file()
            or resolved.suffix.lower() not in extensions):
        raise VisionError("invalid_video_path", "허용된 입력 영상 파일이 아닙니다.")
    return resolved
