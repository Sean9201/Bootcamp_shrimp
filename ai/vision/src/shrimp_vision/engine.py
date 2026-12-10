"""HTTP 수명과 독립적인 원본 V2.1 분석 루프."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .behavior import Behavior
from .config import RunRequest, Settings
from .errors import BusyError, VisionError
from .exports import RunExports, preview_jpeg, reserve_run, result_files, write_metadata
from .masks import make_masks, render
from .metrics import relative_activity
from .runtime import ModelRuntime
from .tracker import make_tracker

_GPU_GATE = threading.Lock()


class RunControl:
    """원본처럼 프레임 경계에서 정지·일시정지를 적용한다."""

    def __init__(self):
        self.stop = threading.Event()
        self.pause = threading.Event()

    def apply(self, action):
        """stop은 pause도 해제하여 내보내기를 마칠 수 있게 한다."""
        if action == "stop":
            self.stop.set()
            self.pause.clear()
        elif action == "pause":
            self.pause.set()
        elif action == "resume":
            self.pause.clear()
        else:
            raise VisionError("invalid_action", "pause/resume/stop만 허용합니다.")


@dataclass
class RunResult:
    """내보낸 결과와 종료 상태. 워커 전송 상태와 알고리즘 버전을 구분한다."""

    run_id: str
    output_dir: Path
    metadata: dict
    files: list
    error_code: str | None = None

    @property
    def status(self):
        """원본 complete/partial/stopped/error 상태를 제공한다."""
        return self.metadata["status"]

    def summary(self):
        """절대 입력 경로 없이 작업 결과를 요약한다."""
        return dict(run_id=self.run_id, status=self.status, error_code=self.error_code,
                    error=self.metadata["error"], frames=self.metadata["analyzed_frames"],
                    device=self.metadata["device"], files=self.files)


class VisionEngine:
    """모델·추적기·디코더 경계를 주입해 모델 없는 단위 테스트도 지원한다."""

    def __init__(self, settings: Settings, *, runtime_factory=ModelRuntime,
                 tracker_factory=make_tracker, capture_factory=cv2.VideoCapture,
                 exports_factory=RunExports):
        self.settings = settings
        self.runtime_factory = runtime_factory
        self.tracker_factory = tracker_factory
        self.capture_factory = capture_factory
        self.exports_factory = exports_factory

    def run(self, req: RunRequest, *, run_id=None, control=None, on_event=None, on_preview=None):
        """연결 객체 없이 끝까지 실행하고 모든 종료 경로에서 자원을 해제한다."""
        path = self.settings.video_path(req.name)
        if not _GPU_GATE.acquire(blocking=False):
            raise BusyError()
        try:
            rid, out = reserve_run(self.settings.output_dir, run_id)
            return self._execute(req, path, rid, out, control or RunControl(),
                                 on_event or (lambda e: None), on_preview or (lambda b: None))
        finally:
            _GPU_GATE.release()

    def _execute(self, req, path, rid, out, ctl, emit, preview):
        """원본 연산 순서·부동소수점 집계·표본 간격을 유지한다."""
        cap = exports = runtime = None
        count = decoded = target = 0
        status, error, error_code = "error", None, None
        fps = begin = behavior = first = None
        paused = 0.
        device = "UNVERIFIED"
        baseline_sum, baseline_n, last_report = 0., 0, -1
        video_saved = False
        timing = {k: 0. for k in ("decode", "predict", "mask", "tracking", "output")}
        try:
            emit(dict(type="status", message="Loading local model…"))
            cap = self.capture_factory(str(path))
            if not cap.isOpened():
                raise VisionError("invalid_video", "Cannot open video")
            fps = float(cap.get(cv2.CAP_PROP_FPS))
            if not math.isfinite(fps) or fps <= 0:
                fps = None
                raise VisionError("invalid_video", "Invalid video FPS")
            reported_total = float(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            if not math.isfinite(reported_total) or reported_total < 1:
                raise VisionError("invalid_video", "Invalid video frame count")
            total = int(reported_total)
            start = round(req.start * fps)
            if start >= total:
                raise VisionError("invalid_start", "Start is outside video")
            target = min(max(1, round(req.seconds * fps)), total - start)
            sample_fps = fps / req.stride
            dt = 1 / sample_fps
            cap.set(cv2.CAP_PROP_POS_FRAMES, start)
            ok, first = cap.read()
            if not ok:
                raise VisionError("invalid_video", "Cannot read start frame")
            h, w = first.shape[:2]
            behavior = Behavior(w, h, dt, req.roi)
            runtime = self.runtime_factory(self.settings)
            runtime.prepare(first)
            device = runtime.device
            if device != self.settings.expected_device:
                raise VisionError("gpu_execution_mismatch", "실제 실행 장치가 요청한 GPU와 다릅니다.")
            tracker = self.tracker_factory(sample_fps)
            cap.set(cv2.CAP_PROP_POS_FRAMES, start)
            exports = self.exports_factory(out, req.save_video, sample_fps, (w, h))
            previous, trails = {}, {}
            begin = time.perf_counter()
            decode_pending = 0.
            emit(dict(type="ready", device=device, source_fps=fps, sample_fps=sample_fps,
                      target_seconds=target / fps, width=w, height=h))
            for i in range(target):
                if ctl.pause.is_set() and not ctl.stop.is_set():
                    p0 = time.perf_counter()
                    while ctl.pause.is_set() and not ctl.stop.is_set():
                        time.sleep(.25)
                        emit(dict(type="paused"))
                    paused += time.perf_counter() - p0
                if ctl.stop.is_set():
                    break
                t0 = time.perf_counter()
                if i % req.stride:
                    if not cap.grab():
                        break
                    decoded += 1
                    decode_pending += time.perf_counter() - t0
                    continue
                ok, frame = cap.read()
                t1 = time.perf_counter()
                if not ok:
                    break
                decoded += 1
                dec = t1 - t0 + decode_pending
                decode_pending = 0.
                result = runtime.predict(frame)
                boxes = result.boxes.xyxy.cpu().numpy()
                names = [str(result.names[c]).lower() for c in result.boxes.cls.int().cpu().tolist()]
                t2 = time.perf_counter()
                idx = np.flatnonzero(np.asarray(names, dtype=str) == "shrimp").tolist()
                tracks = np.asarray(tracker.update(result.boxes[idx].cpu().numpy(), frame))
                current, speeds = {}, []
                sec = i / fps
                for track in tracks:
                    if len(track) != 8:
                        raise VisionError("tracker_shape", f"Unexpected tracker output {tracks.shape}")
                    x1, y1, x2, y2, tid, *_ = track
                    tid = int(tid)
                    if tid in current:
                        continue
                    x, y = float((x1 + x2) / 2), float((y1 + y2) / 2)
                    current[tid] = (x, y)
                    if tid in previous:
                        px, py = previous[tid]
                        distance = math.hypot(x - px, y - py)
                        speed = distance / dt
                        speeds.append(speed)
                    else:
                        distance = speed = None
                        trails[tid] = deque(maxlen=max(2, round(2 * sample_fps)))
                    trails[tid].append((round(x), round(y)))
                    exports.track([start + i, sec, tid, x, y, distance, speed,
                                   behavior.inside(x, y) if req.roi else None])
                roi_metrics = behavior.update(current, previous, min(dt, (target - i) / fps))
                trails = {tid: trails[tid] for tid in current}
                previous = current
                t3 = time.perf_counter()
                sm, fm, dm, nd = make_masks(frame, boxes, names)
                overlay = render(frame, sm, fm, dm if req.dots else np.zeros_like(dm))
                if req.trails:
                    for trail in trails.values():
                        if len(trail) > 1:
                            cv2.polylines(overlay, [np.asarray(trail, np.int32)], False,
                                          (108, 225, 248), 2, cv2.LINE_AA)
                if req.roi:
                    x1, y1, x2, y2 = req.roi
                    cv2.rectangle(overlay, (round(x1 * w), round(y1 * h)),
                                  (round(x2 * w), round(y2 * h)), (244, 217, 53), 2)
                fa = int(cv2.countNonZero(fm.view(np.uint8)))
                da = int(cv2.countNonZero(dm.view(np.uint8)))
                t4 = time.perf_counter()
                if sec < 5:
                    baseline_sum += sum(speeds)
                    baseline_n += len(speeds)
                count += 1
                exports.video(overlay)
                image = preview_jpeg(overlay)
                extra = {}
                if int(sec) > last_report:
                    last_report = int(sec)
                    extra["behavior"] = behavior.snapshot()
                t5 = time.perf_counter()
                for key, val in zip(timing, (dec, t2 - t1, t4 - t3, t3 - t2, t5 - t4)):
                    timing[key] += val
                row = dict(
                    frame=start + i, seconds=sec, video_seconds=(start + i) / fps,
                    shrimp=names.count("shrimp"), feed=names.count("feed"), tracked=len(current),
                    valid=len(speeds), mean_speed=float(np.mean(speeds)) if speeds else None,
                    median_speed=float(np.median(speeds)) if speeds else None,
                    feed_area=fa, dot_area=da, total_area=fa + da, dot_count=int(nd),
                    processing_fps=count / max(t5 - begin - paused, 1e-6), **roi_metrics,
                    decode_ms=1000 * dec, predict_ms=1000 * (t2 - t1),
                    tracking_ms=1000 * (t3 - t2), mask_ms=1000 * (t4 - t3),
                    output_ms=1000 * (t5 - t4))
                exports.frame(row)
                baseline = baseline_sum / baseline_n if baseline_n and sec >= 5 else None
                preview(image)
                emit(dict(type="frame", **row, baseline=baseline,
                          activity=relative_activity(row["mean_speed"], baseline), **extra))
            status = "stopped" if ctl.stop.is_set() else ("complete" if decoded == target else "partial")
        except Exception as exc:
            error = str(exc)
            error_code = exc.code if isinstance(exc, VisionError) else "analysis_error"
            if runtime is not None:
                device = getattr(runtime, "device", device)
        finally:
            for resource in (cap, exports):
                if resource is not None:
                    try:
                        resource.release() if resource is cap else resource.close()
                    except Exception as exc:
                        error = f"{error or ''} Resource error: {exc}"
                        error_code, status = "resource_error", "error"
            if exports is not None:
                video_saved = exports.video_saved
            elapsed = time.perf_counter() - begin - paused if begin is not None else None
            if runtime is not None:
                try:
                    runtime.close()
                except Exception as exc:
                    status, error_code = "error", "resource_error"
                    error = f"{error or ''} Runtime release error: {exc}"
            metadata = dict(
                version="2.1", video=req.name, model=self.settings.model_label, device=device,
                start=req.start, seconds=req.seconds, stride=req.stride, source_fps=fps,
                decoded_frames=decoded, analyzed_frames=count, status=status, error=error,
                processing_seconds_excluding_pause=elapsed, paused_seconds=paused,
                baseline_first_5s=baseline_sum / baseline_n if baseline_n else None,
                mean_stage_ms={k: 1000 * v / count for k, v in timing.items()} if count else {},
                roi_normalized_xyxy=req.roi, video_saved=video_saved,
                feed_note="Estimated image area, not mass",
                motion_note="Consecutive tracked box centers, planar displacement; track fragmentation possible",
                mask_note="YOLO + V2.1 optimized V1 OpenCV heuristic; not SAM3 ground-truth segmentation")
            try:
                if exports is not None:
                    exports.finalize(metadata, behavior, first, count)
                else:
                    write_metadata(out, metadata)
            except Exception as exc:
                error = f"{error or ''} Export error: {exc}"
                status, error_code = "error", "export_error"
                metadata.update(status=status, error=error)
                try:
                    write_metadata(out, metadata)
                except Exception:
                    pass
        if error:
            emit(dict(type="error", code=error_code, message=error))
        if behavior is not None and count:
            emit(dict(type="behavior", behavior=behavior.snapshot()))
        files = result_files(out)
        emit(dict(type="done", status=status, frames=count, result_id=rid if count else None,
                  video_saved=video_saved, stage_ms=metadata["mean_stage_ms"]))
        return RunResult(rid, out, metadata, files, error_code)
