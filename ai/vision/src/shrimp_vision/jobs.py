"""단일 GPU 작업, 디스크 이벤트, 제한된 최신 미리보기 보관."""

from __future__ import annotations

import json
import base64
import hashlib
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field

from .config import RunRequest, Settings, canonical_id
from .engine import RunControl, VisionEngine
from .errors import BusyError, VisionError
from .metrics import GraphAccumulator
from .paths import reject_links

TERMINAL = frozenset({"complete", "partial", "stopped", "error"})


def transport_data(value):
    """기존 자료도 다시 쓰지 않고 이미지 문자열을 조회 응답에서 분리한다."""
    if isinstance(value, dict):
        return {k: transport_data(v) for k, v in value.items() if k not in {"image", "trajectory"}}
    if isinstance(value, list):
        return [transport_data(v) for v in value]
    return value


@dataclass
class _Job:
    """실행 중인 작업 한 개만 메모리에 보관한다."""

    run_id: str
    request: RunRequest
    control: RunControl = field(default_factory=RunControl)
    graph: GraphAccumulator = field(default_factory=GraphAccumulator)
    state: dict = field(default_factory=dict)
    preview: bytes | None = None
    trajectory_png: bytes | None = None
    baseline: float | None = None
    thread: threading.Thread | None = None


class JobManager:
    """HTTP 요청과 독립된 분석 스레드. 완료 정보는 디스크에서 다시 읽는다."""

    def __init__(self, settings: Settings, *, engine_factory=VisionEngine, id_factory=uuid.uuid4):
        self.settings = settings
        self.engine_factory = engine_factory
        self.id_factory = id_factory
        self._lock = threading.RLock()
        self._active = None
        self._last_failure = None
        self._closing = False
        self._jobs = settings.output_dir / "jobs"
        reject_links(self._jobs)
        if self._jobs.resolve().parent != settings.output_dir:
            raise VisionError("unsafe_output", "jobs 폴더가 출력 경로 밖을 가리킵니다.")
        self._jobs.mkdir(parents=True, exist_ok=True)
        self._requests = settings.output_dir / "requests"
        reject_links(self._requests)
        if self._requests.resolve().parent != settings.output_dir:
            raise VisionError("unsafe_output", "멱등 키 폴더가 출력 경로 밖을 가리킵니다.")
        self._requests.mkdir(exist_ok=True)

    def _directory(self, rid):
        """조회에서도 UUID와 링크 경로를 검증한다."""
        rid = canonical_id(rid)
        path = self._jobs / rid
        reject_links(path)
        if path.resolve().parent != self._jobs:
            raise VisionError("invalid_id", "작업 경로를 벗어났습니다.")
        return path

    def _save(self, job):
        """상태 파일은 현재 실행이 소유한 폴더 안에서 원자적으로 교체한다."""
        data = dict(job.state, graph=job.graph.snapshot(job.baseline))
        directory = self._directory(job.run_id)
        temp = directory / "job.json.tmp"
        temp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        temp.replace(directory / "job.json")

    def _publish(self, job, event):
        """이미지 없는 이벤트를 디스크에만 누적한다."""
        with self._lock:
            behavior = event.get("behavior")
            if isinstance(behavior, dict) and behavior.get("trajectory"):
                image = base64.b64decode(behavior["trajectory"], validate=True)
                if len(image) > 2 * 1024 * 1024:
                    raise VisionError("image_too_large", "경로 이미지가 전송 상한을 넘었습니다.")
                job.trajectory_png = image
                job.state["trajectory_available"] = True
            event = transport_data(event)
            job.state["seq"] += 1
            event = dict(event, seq=job.state["seq"])
            with (self._directory(job.run_id) / "events.ndjson").open("a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")
            kind = event["type"]
            if kind == "ready":
                job.state.update(status="running", ready=event)
            elif kind == "frame":
                job.state.update(status="running", frames=job.state["frames"] + 1, latest=event)
                if event.get("baseline") is not None:
                    job.baseline = event["baseline"]
                job.graph.add(event)
            elif kind == "paused":
                job.state["status"] = "paused"
            elif kind == "error":
                job.state.update(status="error", error=event["message"], error_code=event.get("code"))
            elif kind == "done":
                job.state["status"] = event["status"]
            if kind in {"ready", "paused", "error", "done"}:
                self._save(job)

    def _preview(self, job, data):
        """항상 JPEG 한 개를 교체하며 프레임 목록을 만들지 않는다."""
        with self._lock:
            job.preview = data
            job.state["preview_bytes"] = len(data)
            job.state["preview_seq"] += 1

    def start(self, request: RunRequest, *, request_key=None, video_id=None):
        """동시 작업을 거부하고 새 ID를 서버에서 발급한다."""
        self.settings.video_path(request.name)
        with self._lock:
            key_path = None
            fingerprint = hashlib.sha256(json.dumps(dict(request=asdict(request), video_id=video_id), sort_keys=True).encode()).hexdigest()
            if request_key is not None:
                key_path = self._requests / (canonical_id(request_key) + ".json")
                reject_links(key_path)
                if key_path.resolve().parent != self._requests or key_path.is_symlink():
                    raise VisionError("invalid_id", "멱등 키 경로가 올바르지 않습니다.")
                if key_path.is_file():
                    previous = json.loads(key_path.read_text(encoding="utf-8"))
                    if previous["fingerprint"] != fingerprint:
                        raise VisionError("request_conflict", "같은 멱등 키에 다른 분석 옵션을 사용할 수 없습니다.")
                    self.state(previous["run_id"])
                    return previous["run_id"]
            if self._closing:
                raise VisionError("worker_closing", "워커가 종료 중입니다.")
            if self._active is not None:
                raise BusyError()
            for _ in range(3):
                rid = canonical_id(str(self.id_factory()))
                directory = self._directory(rid)
                if (self.settings.output_dir / "runs" / rid).exists():
                    continue
                try:
                    directory.mkdir(exist_ok=False)
                    break
                except FileExistsError:
                    continue
            else:
                raise VisionError("id_conflict", "새 실행 ID를 확보하지 못했습니다.")
            job = _Job(rid, request)
            job.state = dict(run_id=rid, status="queued", seq=0, frames=0, latest=None,
                             error=None, error_code=None, files=[], preview_bytes=0, preview_seq=0,
                             transport_version="1.1", trajectory_available=False, video_id=video_id)
            try:
                self._save(job)
                if key_path is not None:
                    with key_path.open("x", encoding="utf-8") as f:
                        json.dump(dict(fingerprint=fingerprint, run_id=rid), f)
            except OSError as exc:
                raise VisionError("output_error", "작업 상태를 저장할 수 없습니다: " + str(exc)) from exc
            self._active = job
            job.thread = threading.Thread(target=self._run, args=(job,), name="vision-" + rid, daemon=True)
            job.thread.start()
            return rid

    def _run(self, job):
        """분석·출력을 완료한 뒤 활성 객체를 버리고 상태 파일만 남긴다."""
        try:
            engine = self.engine_factory(self.settings)
            result = engine.run(job.request, run_id=job.run_id, control=job.control,
                                on_event=lambda e: self._publish(job, e),
                                on_preview=lambda b: self._preview(job, b))
            with self._lock:
                job.state.update(result.summary(), metadata=result.metadata)
        except Exception as exc:
            code = exc.code if isinstance(exc, VisionError) else "worker_error"
            with self._lock:
                job.state.update(status="error", error_code=code, error=str(exc))
            try:
                self._publish(job, dict(type="error", code=code, message=str(exc)))
                self._publish(job, dict(type="done", status="error", frames=job.state["frames"]))
            except OSError:
                pass
        finally:
            with self._lock:
                try:
                    # 완료 후에도 이미지 한 개만 디스크에 두고 메모리 참조를 놓는다.
                    if job.preview is not None:
                        (self._directory(job.run_id) / "preview.jpg").write_bytes(job.preview)
                    if job.trajectory_png is not None:
                        (self._directory(job.run_id) / "trajectory.png").write_bytes(job.trajectory_png)
                    self._save(job)
                except OSError as exc:
                    job.state.update(status="error", error_code="output_error", error=str(exc))
                    self._last_failure = dict(job.state, graph=job.graph.snapshot(job.baseline))
                finally:
                    job.preview = None
                    job.trajectory_png = None
                    self._active = None

    def state(self, rid):
        """실행 중 상태 또는 저장된 최종 상태를 조회한다."""
        with self._lock:
            directory = self._directory(rid)
            if self._active is not None and self._active.run_id == rid:
                job = self._active
                return dict(job.state, graph=job.graph.snapshot(job.baseline))
            if self._last_failure is not None and self._last_failure["run_id"] == rid:
                return dict(self._last_failure)
            path = directory / "job.json"
            if not path.is_file():
                raise VisionError("job_not_found", "작업이 없습니다.")
            state = json.loads(path.read_text(encoding="utf-8"))
            if state["status"] not in TERMINAL:
                # 재시작된 프로세스에서 메모리 작업의 생존을 가정하지 않는다.
                state.update(status="error", error_code="worker_interrupted",
                             error="이전 워커가 결과 마감 전에 종료되었습니다.")
            return transport_data(state)

    def preview(self, rid):
        """완료 후에도 마지막 이미지 하나를 읽을 수 있다."""
        with self._lock:
            directory = self._directory(rid)
            if self._active is not None and self._active.run_id == rid:
                return self._active.preview
            path = directory / "preview.jpg"
            reject_links(path)
            return path.read_bytes() if path.is_file() else None

    def events(self, rid, after=0, limit=200):
        """순번 뒤의 유한 페이지를 읽어 재접속 시 이어 받게 한다."""
        if after < 0 or not 1 <= limit <= 1000:
            raise VisionError("invalid_page", "이벤트 페이지 범위를 확인하세요.")
        self.state(rid)
        path = self._directory(rid) / "events.ndjson"
        result = []
        if not path.is_file():
            return result
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    break
                if event["seq"] > after:
                    result.append(transport_data(event))
                    if len(result) >= limit:
                        break
        return result

    def trajectory(self, rid):
        """분석 수명과 별도로 최신 누적 경로 PNG 하나만 조회한다."""
        with self._lock:
            directory = self._directory(rid)
            if self._active is not None and self._active.run_id == rid:
                return self._active.trajectory_png
            path = directory / "trajectory.png"
            reject_links(path)
            return path.read_bytes() if path.is_file() else None

    def control(self, rid, action):
        """종료 작업은 변경하지 않고 활성 작업만 제어한다."""
        with self._lock:
            self.state(rid)
            if self._active is None or self._active.run_id != rid:
                raise VisionError("job_not_active", "실행 중인 작업이 아닙니다.")
            self._active.control.apply(action)
            return dict(accepted=True, action=action)

    def wait(self, rid, timeout=120):
        """CLI와 테스트에서만 쓰는 종료 대기."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                active = self._active
                if active is None or active.run_id != rid:
                    return self.state(rid)
                thread = active.thread
            thread.join(timeout=min(.1, max(0., deadline - time.monotonic())))
        raise TimeoutError("영상 작업 대기 시간이 지났습니다.")

    def shutdown(self, timeout=30):
        """워커 종료 시 활성 분석에 stop을 전달하고 자원 마감을 기다린다."""
        with self._lock:
            self._closing = True
            job = self._active
            if job is not None:
                job.control.apply("stop")
        if job is not None and job.thread is not threading.current_thread():
            job.thread.join(timeout=timeout)
            return not job.thread.is_alive()
        return True

    @property
    def active_id(self):
        """활성 ID만 외부에 제공한다."""
        with self._lock:
            return self._active.run_id if self._active is not None else None
