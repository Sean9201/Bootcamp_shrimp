"""음향 Base와 공유하지 않는 선택적 영상 이력 스키마."""

from sqlalchemy import JSON, Boolean, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA_VERSION = 1


class VisionBase(DeclarativeBase):
    """음향 create_all 대상에서 영상 테이블을 분리한다."""


class VisionRun(VisionBase):
    """미디어 대신 옵션·마지막 관측 지표·고정 파일 참조만 보관한다."""

    __tablename__ = "vision_runs"
    run_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    video_id: Mapped[str] = mapped_column(String(64))
    video_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    options: Mapped[dict] = mapped_column(JSON)
    api_version: Mapped[str] = mapped_column(String(16))
    result_version: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    progress: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    summary: Mapped[dict] = mapped_column(JSON)
    units: Mapped[dict] = mapped_column(JSON)
    files: Mapped[list] = mapped_column(JSON)
    error: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    sync_error: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40))
    started_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    finished_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    updated_at: Mapped[str] = mapped_column(String(40))
    finalized: Mapped[bool] = mapped_column(Boolean, default=False)
