"""브라우저 연결과 독립적인 영상 관찰 기록. 음향 DB·워커 계산은 변경하지 않는다."""

import asyncio
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.core.errors import ApiError
from app.db.vision import SCHEMA_VERSION, VisionBase, VisionRun
from app.services.vision_worker import API_VERSION, RESULT_VERSION, TERMINAL, job_id

UNITS = dict(shrimp="개(관측)", tracked="개(관측)", mean_speed="px/s", activity="첫 5초=100",
             feed_area="px²", roi_observed_shrimp_seconds="shrimp·s", roi_mean_tracklet_seconds="s",
             seconds="분석 구간 상대 s", video_seconds="영상 시작 기준 s", baseline_first_5s="px/s")
SUMMARY_FIELDS = tuple(UNITS)


def now():
    """촬영 시각 대신 UTC 서버 관찰 시각을 기록한다."""
    return datetime.now(timezone.utc).isoformat()


def reject_links(path):
    """Windows junction도 포함하여 경로의 모든 기존 구성요소를 검사한다."""
    for p in (path, *path.parents):
        if p.is_symlink() or (p.exists() and getattr(p.lstat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("linked path")


class VisionHistory:
    """기본 비활성 저장소. 각 요청/관찰마다 독립 세션을 연다."""

    def __init__(self, settings, worker):
        self.settings, self.worker = settings, worker
        self.enabled = settings.vision_history_enabled
        self.available = False
        self.error_code = None
        self.engine = self.sessions = self.task = None
        self.lock = threading.RLock()

    def _open(self):
        """명시된 새 파일 또는 이 서비스가 만든 동일 버전 DB만 연다."""
        configured = self.settings.vision_database_path
        if configured is None:
            raise ValueError("database path required")
        path = Path(configured).absolute()
        reject_links(path)
        audio = make_url(self.settings.db_url)
        if audio.drivername.startswith("sqlite") and audio.database and Path(audio.database).resolve() == path.resolve():
            raise ValueError("audio database reuse")
        existed = path.exists()
        if existed:
            # readonly 검사 전에 journal 설정이나 create_all을 실행하지 않는다.
            with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
                tables = {r[0] for r in db.execute("select name from sqlite_master where type='table'")}
                version = db.execute("pragma user_version").fetchone()[0]
                cols = {r[1] for r in db.execute("pragma table_info(vision_runs)")}
            if tables != {"vision_runs"} or version != SCHEMA_VERSION or cols != set(VisionRun.__table__.columns.keys()):
                raise ValueError("unrecognized schema")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            # 배타적으로 파일을 예약하여 기존 파일을 교체하지 않는다.
            with path.open("xb"):
                pass
        self.engine = create_engine("sqlite:///" + path.as_posix(), connect_args={"check_same_thread": False})
        if not existed:
            VisionBase.metadata.create_all(self.engine)
            with self.engine.begin() as conn:
                conn.exec_driver_sql(f"PRAGMA user_version={SCHEMA_VERSION}")
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self.available = True

    async def start(self):
        """설정·파일 오류가 음향 앱의 시작 실패로 전파되지 않게 한다."""
        if not self.enabled:
            return
        try:
            await asyncio.to_thread(self._open)
        except Exception:
            self.error_code = "vision_history_configuration"
            return
        self.task = asyncio.create_task(self._watch())

    async def close(self):
        """관찰만 종료하며 작업에는 stop을 보내지 않는다."""
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        if self.engine:
            self.engine.dispose()

    def status(self):
        """경로나 DB 오류 원문 없이 준비 상태만 반환한다."""
        return dict(enabled=self.enabled, available=self.available, schema_version=SCHEMA_VERSION, error_code=self.error_code)

    def require(self):
        """이력 장애와 음향·실행 API를 구분한다."""
        if not self.enabled:
            raise ApiError(503, "vision_history_disabled", "영상 이력 저장이 비활성화되어 있습니다.")
        if not self.available:
            raise ApiError(503, "vision_history_unavailable", "영상 이력 저장소를 확인하세요.")

    @staticmethod
    def output(row):
        """관찰 시각 및 마지막 프레임이라는 의미를 명시한다."""
        return {**{c.name: getattr(row, c.name) for c in VisionRun.__table__.columns if c.name != "finalized"},
                "time_basis": "server_observed_utc", "summary_basis": "last_observed_frame", "history_version": "1.0"}

    def list(self, offset, limit):
        """페이지 단위로만 읽고 세션을 즉시 닫는다."""
        self.require()
        with self.lock, self.sessions() as db:
            rows = db.scalars(select(VisionRun).order_by(VisionRun.created_at.desc()).offset(offset).limit(limit)).all()
            return dict(api_version=API_VERSION, history_version="1.0", items=[self.output(r) for r in rows],
                        total=db.scalar(select(func.count()).select_from(VisionRun)), offset=offset, limit=limit)

    def get(self, rid):
        """파일·워커가 없어도 저장된 기록은 유지한다."""
        self.require(); job_id(rid)
        with self.lock, self.sessions() as db:
            row = db.get(VisionRun, rid)
            if row is None:
                raise ApiError(404, "vision_history_not_found", "영상 이력이 없습니다.")
            return self.output(row)

    def _remember(self, result, options, name):
        """동일 ID의 옵션 충돌을 감지하고 레코드를 덮어쓰지 않는다."""
        with self.lock, self.sessions() as db:
            row = db.get(VisionRun, result["run_id"])
            if row:
                if row.options != options:
                    raise ApiError(409, "vision_history_conflict", "같은 작업 ID의 분석 옵션이 다릅니다.")
                return
            stamp = now()
            db.add(VisionRun(run_id=result["run_id"], video_id=options["video_id"], video_name=name,
                options=options, api_version=API_VERSION, result_version=RESULT_VERSION, status=result["status"],
                progress=None, summary={}, units=UNITS, files=[], created_at=stamp, updated_at=stamp, finalized=False))
            db.commit()

    async def remember(self, result, options):
        """이미 시작된 작업의 성공 응답을 DB 장애 때문에 실패로 바꾸지 않는다."""
        if not self.available:
            return
        name = None
        try:
            offset = 0
            while True:
                page = await self.worker.videos(offset, 200)
                name = next((x["name"] for x in page["items"] if x["video_id"] == options["video_id"]), None)
                offset += len(page["items"])
                if name or not page["items"] or offset >= page["total"]:
                    break
        except ApiError:
            pass
        try:
            await asyncio.to_thread(self._remember, result, options, name)
        except ApiError:
            raise
        except Exception:
            self.error_code = "vision_history_write_failed"

    def _pending(self):
        """작은 배치와 최근 관찰 시각 순환으로 재시작 복구를 제한한다."""
        with self.lock, self.sessions() as db:
            return list(db.scalars(select(VisionRun.run_id).where(VisionRun.finalized.is_(False))
                                  .order_by(VisionRun.updated_at).limit(10)))

    def _observe(self, rid, state=None, failure=None):
        """전송 오류를 분석 실패와 구분하고 지표 공식을 계산하지 않는다."""
        with self.lock, self.sessions() as db:
            row = db.get(VisionRun, rid)
            if row is None:
                return
            row.updated_at = now()
            if failure:
                row.sync_error = failure
                if failure == "vision_job_not_found":
                    row.status = "unknown"
            else:
                stamp = now(); status = state["status"]
                if status in {"running", "paused"} and row.started_at is None:
                    row.started_at = stamp
                if status in TERMINAL and row.finished_at is None:
                    row.finished_at = stamp
                row.status = status; row.progress = state.get("progress"); row.sync_error = None
                row.result_version = state.get("result_version", RESULT_VERSION)
                latest = state.get("latest") or {}; meta = state.get("metadata") or {}
                row.summary = {k: latest[k] for k in SUMMARY_FIELDS if k in latest}
                row.summary = {**row.summary, "frames": state.get("frames", 0),
                               "baseline_first_5s": meta.get("baseline_first_5s")}
                row.files = state.get("files", [])
                row.error = dict(code=state.get("error_code"), message=state.get("error")) if status == "error" else None
                row.finalized = status in TERMINAL and (bool(row.files) or state.get("frames", 0) == 0)
            db.commit()

    async def _watch(self):
        """브라우저 없이도 종료 상태를 마감하고 재시작 후 미완료를 재관찰한다."""
        while True:
            try:
                for rid in await asyncio.to_thread(self._pending):
                    try:
                        state = await self.worker.state(rid)
                        await asyncio.to_thread(self._observe, rid, state)
                    except ApiError as exc:
                        failure = "vision_job_not_found" if exc.status == 404 else exc.code
                        await asyncio.to_thread(self._observe, rid, failure=failure)
                await asyncio.sleep(self.settings.vision_history_poll_sec)
            except asyncio.CancelledError:
                raise
            except Exception:
                self.error_code = "vision_history_write_failed"
                await asyncio.sleep(self.settings.vision_history_poll_sec)


def legacy_preview(directory):
    """과거 결과를 수정·가져오기 없이 직접 하위 폴더만 미리 본다."""
    if directory is None:
        raise ApiError(503, "vision_legacy_not_configured", "과거 결과 경로가 설정되지 않았습니다.")
    root = Path(directory).absolute()
    try:
        reject_links(root)
        if not root.is_dir():
            raise ValueError()
    except (ValueError, OSError):
        raise ApiError(503, "vision_legacy_unavailable", "과거 결과 경로를 확인하세요.") from None
    items = []
    for path in root.iterdir():
        try:
            job_id(path.name); reject_links(path)
            if not path.is_dir():
                continue
        except (ApiError, ValueError, OSError):
            continue
        status, reason = "unknown", "metadata_missing"
        metadata = path / "metadata.json"
        try:
            reject_links(metadata)
            if metadata.is_file() and metadata.stat().st_size <= 1024 * 1024:
                data = json.loads(metadata.read_text(encoding="utf-8-sig"))
                value = data.get("status")
                if value in TERMINAL:
                    status, reason = value, None
                else:
                    reason = "status_unconfirmed"
        except (ValueError, OSError, AttributeError):
            reason = "metadata_unreadable"
        items.append(dict(run_id=path.name, status=status, reason=reason, imported=False))
        if len(items) >= 200:
            break
    return dict(api_version=API_VERSION, items=items, read_only=True, auto_import=False, limit=200)
