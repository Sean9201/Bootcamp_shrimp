"""영상 분석 루프: 프레임 → YOLO → 새우 추적 → 이동 속도·마스크·급이 영역 지표 → 이벤트(dict).

친구 작업 SHRIMP AI V2.1 backend/main.py 의 분석 스트림을 HTTP 와 떼어 옮겼다. 계산은 같다.
이벤트 형식은 docs/interfaces.md 4.2절. 결과 파일은 out_dir 에 쓴다.
"""

from __future__ import annotations

import base64
import csv
import json
import math
import threading
import time
import zipfile
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

from shrimp_ai.config import VisionConfig
from shrimp_ai.vision.behavior import Behavior
from shrimp_ai.vision.masks import make_masks, render
from shrimp_ai.vision.tracker import make_tracker

TRAIL_BGR = (108, 225, 248)
ROI_BGR = (244, 217, 53)
STAGES = ("decode", "predict", "mask", "tracking", "output")
FRAME_FIELDS = ["frame", "seconds", "video_seconds", "shrimp", "feed", "tracked", "valid", "mean_speed", "median_speed",
                "feed_area", "dot_area", "total_area", "dot_count", "processing_fps", "roi_count", "roi_mean_speed",
                "roi_observed_shrimp_seconds", "roi_mean_tracklet_seconds", "roi_completed_tracklets", "decode_ms",
                "predict_ms", "tracking_ms", "mask_ms", "output_ms"]
NOTES = {"feed_note": "Estimated image area, not mass",
         "motion_note": "Consecutive tracked box centers, planar displacement; track fragmentation possible",
         "mask_note": "YOLO + V2.1 optimized V1 OpenCV heuristic; not SAM3 ground-truth segmentation"}


@dataclass
class VideoRequest:
    """분석 범위·옵션. roi 는 0–1 정규화 [x1, y1, x2, y2] 또는 None."""

    start: float = 0.0
    seconds: float = 60.0
    stride: int = 3
    trails: bool = True
    dots: bool = True
    save_video: bool = False
    roi: list[float] | None = None


def to_jpeg_b64(frame: np.ndarray, size: int, quality: int) -> str:
    """긴 변을 size 이하로 줄인 JPEG(base64)."""
    h, w = frame.shape[:2]
    scale = min(1.0, size / max(h, w))
    if scale < 1:
        frame = cv2.resize(frame, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    ok, b = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("JPEG encoding failed")
    return base64.b64encode(b).decode("ascii")


def read_preview(path: Path, start: float, cfg: VisionConfig = VisionConfig()) -> dict:
    """start 초 프레임 하나(급이 영역 지정 화면용)."""
    cap = cv2.VideoCapture(str(path))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not cap.isOpened() or not math.isfinite(fps) or fps <= 0:
            raise ValueError("영상을 열 수 없습니다.")
        cap.set(cv2.CAP_PROP_POS_FRAMES, round(start * fps))
        ok, f = cap.read()
        if not ok:
            raise ValueError("선택한 시각의 프레임을 읽을 수 없습니다.")
        return {"image": to_jpeg_b64(f, cfg.preview_size, cfg.jpeg_quality), "width": f.shape[1], "height": f.shape[0]}
    finally:
        cap.release()


class VideoAnalyzer:
    """영상 한 구간을 분석한다. detector 는 YoloDetector 와 같은 warmup·predict 를 가진 객체."""

    def __init__(self, detector, cfg: VisionConfig = VisionConfig(),
                 tracker_factory: Callable = make_tracker):
        self.det, self.cfg, self.make_tracker = detector, cfg, tracker_factory

    def run(self, path: Path, req: VideoRequest, out: Path, stop: threading.Event,
            pause: threading.Event, meta_extra: dict | None = None) -> Iterator[dict]:
        """분석 이벤트를 차례로 낸다. 오류도 이벤트(error)로 내고 마지막은 항상 done."""
        cfg = self.cfg
        cap = fh = th = vw = None
        count = decoded = target = 0
        status, error, fps, begin, paused, behavior, first = "error", None, None, None, 0.0, None, None
        device = "UNVERIFIED"
        base_sum, base_n, last_report, video_saved = 0.0, 0, -1, False
        timing = {k: 0.0 for k in STAGES}
        try:
            out.mkdir(parents=True, exist_ok=False)
            yield {"type": "status", "message": "AI 모델을 불러오는 중…"}
            cap = cv2.VideoCapture(str(path))
            if not cap.isOpened():
                raise RuntimeError("영상을 열 수 없습니다")
            fps = float(cap.get(cv2.CAP_PROP_FPS))
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            if not math.isfinite(fps) or fps <= 0:
                raise RuntimeError("영상 FPS 정보가 잘못되었습니다")
            start = round(req.start * fps)
            if start >= total:
                raise RuntimeError("시작 시각이 영상 길이를 넘습니다")
            target = min(max(1, round(req.seconds * fps)), total - start)
            sample_fps = fps / req.stride
            dt = 1 / sample_fps
            cap.set(cv2.CAP_PROP_POS_FRAMES, start)
            ok, first = cap.read()
            if not ok:
                raise RuntimeError("시작 프레임을 읽을 수 없습니다")
            h, w = first.shape[:2]
            behavior = Behavior(w, h, dt, req.roi, cfg.behavior_grid)
            device = self.det.warmup(first)
            tracker = self.make_tracker(sample_fps, cfg)
            cap.set(cv2.CAP_PROP_POS_FRAMES, start)

            fh = (out / "frame_metrics.csv").open("w", newline="", encoding="utf-8-sig")
            writer = csv.DictWriter(fh, fieldnames=FRAME_FIELDS)
            writer.writeheader()
            th = (out / "tracking.csv").open("w", newline="", encoding="utf-8-sig")
            tw = csv.writer(th)
            tw.writerow(["frame", "seconds", "track_id", "center_x", "center_y", "distance_px", "speed_px_per_sec",
                         "inside_roi"])
            if req.save_video:
                vw = cv2.VideoWriter(str(out / "analysis.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), sample_fps, (w, h))
                if not vw.isOpened():
                    raise RuntimeError("MP4 저장을 시작할 수 없습니다. MP4 저장을 끄고 다시 분석하세요")
            previous, trails, decode_pending = {}, {}, 0.0
            begin = time.perf_counter()
            yield {"type": "ready", "device": device, "source_fps": fps, "sample_fps": sample_fps,
                   "target_seconds": target / fps, "width": w, "height": h}

            for i in range(target):
                if pause.is_set() and not stop.is_set():
                    p0 = time.perf_counter()
                    while pause.is_set() and not stop.is_set():
                        time.sleep(cfg.pause_poll_sec)
                        yield {"type": "paused"}
                    paused += time.perf_counter() - p0
                if stop.is_set():
                    break
                t0 = time.perf_counter()
                if i % req.stride:                      # 건너뛰는 프레임은 해독만(grab)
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
                dec, decode_pending = t1 - t0 + decode_pending, 0.0

                boxes, names, result = self.det.predict(frame)
                t2 = time.perf_counter()
                idx = [k for k, n in enumerate(names) if n == cfg.shrimp_class]
                tracks = np.asarray(tracker.update(result.boxes[idx].cpu().numpy(), frame))
                current, speeds, sec = {}, [], i / fps
                for track in tracks:
                    if len(track) != 8:
                        raise RuntimeError(f"Unexpected tracker output {tracks.shape}")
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
                        trails[tid] = deque(maxlen=max(2, round(cfg.trail_sec * sample_fps)))
                    trails[tid].append((round(x), round(y)))
                    tw.writerow([start + i, sec, tid, x, y, distance, speed, behavior.inside(x, y) if req.roi else None])
                roi_metrics = behavior.update(current, previous, min(dt, (target - i) / fps))
                trails = {tid: trails[tid] for tid in current}
                previous = current
                t3 = time.perf_counter()

                sm, fm, dm, nd = make_masks(frame, boxes, names)
                overlay = render(frame, sm, fm, dm if req.dots else np.zeros_like(dm))
                if req.trails:
                    for trail in trails.values():
                        if len(trail) > 1:
                            cv2.polylines(overlay, [np.asarray(trail, np.int32)], False, TRAIL_BGR, 2, cv2.LINE_AA)
                if req.roi:
                    rx1, ry1, rx2, ry2 = req.roi
                    cv2.rectangle(overlay, (round(rx1 * w), round(ry1 * h)), (round(rx2 * w), round(ry2 * h)), ROI_BGR, 2)
                fa = int(cv2.countNonZero(fm.view(np.uint8)))
                da = int(cv2.countNonZero(dm.view(np.uint8)))
                t4 = time.perf_counter()

                if sec < cfg.baseline_sec:
                    base_sum += sum(speeds)
                    base_n += len(speeds)
                count += 1
                if vw is not None:
                    vw.write(overlay)
                image = to_jpeg_b64(overlay, cfg.preview_size, cfg.jpeg_quality)
                extra = {}
                if int(sec) > last_report:              # 행동 요약은 1초마다
                    last_report = int(sec)
                    extra["behavior"] = behavior.snapshot()
                t5 = time.perf_counter()
                for key, val in zip(timing, (dec, t2 - t1, t4 - t3, t3 - t2, t5 - t4)):
                    timing[key] += val
                row = dict(frame=start + i, seconds=sec, video_seconds=(start + i) / fps,
                           shrimp=names.count(cfg.shrimp_class), feed=names.count(cfg.feed_class),
                           tracked=len(current), valid=len(speeds),
                           mean_speed=float(np.mean(speeds)) if speeds else None,
                           median_speed=float(np.median(speeds)) if speeds else None,
                           feed_area=fa, dot_area=da, total_area=fa + da, dot_count=int(nd),
                           processing_fps=count / max(t5 - begin - paused, 1e-6), **roi_metrics,
                           decode_ms=1000 * dec, predict_ms=1000 * (t2 - t1), tracking_ms=1000 * (t3 - t2),
                           mask_ms=1000 * (t4 - t3), output_ms=1000 * (t5 - t4))
                writer.writerow(row)
                if count % cfg.flush_every == 0:
                    fh.flush()
                    th.flush()
                baseline = base_sum / base_n if base_n and sec >= cfg.baseline_sec else None
                yield {"type": "frame", **row, "baseline": baseline, "image": image, **extra}
            status = "stopped" if stop.is_set() else ("complete" if decoded == target else "partial")
        except Exception as exc:
            error = str(exc)
        finally:
            if cap is not None:
                cap.release()
            if fh is not None:
                fh.close()
            if th is not None:
                th.close()
            if vw is not None:
                vw.release()
                video_saved = (out / "analysis.mp4").is_file() and count > 0
            elapsed = time.perf_counter() - begin - paused if begin is not None else None
            try:
                if out.is_dir():
                    if behavior is not None and count:
                        behavior.save(out, first)
                    meta = {"version": "2.1", "video": path.name, "device": device, **asdict(req),
                            "source_fps": fps, "decoded_frames": decoded, "analyzed_frames": count, "status": status,
                            "error": error, "processing_seconds_excluding_pause": elapsed, "paused_seconds": paused,
                            "baseline_first_5s": base_sum / base_n if base_n else None,
                            "mean_stage_ms": {k: 1000 * v / count for k, v in timing.items()} if count else {},
                            "video_saved": video_saved, **NOTES, **(meta_extra or {})}
                    (out / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                    if count:
                        with zipfile.ZipFile(out / "results.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z:
                            for p in out.iterdir():
                                if p.is_file() and p.name != "results.zip":
                                    z.write(p, p.name, compress_type=zipfile.ZIP_STORED if p.suffix == ".mp4"
                                            else zipfile.ZIP_DEFLATED)
            except Exception as exc:
                error, status = f'{error or ""} 결과 저장 오류: {exc}'.strip(), "error"
        if error:
            yield {"type": "error", "message": error}
        if behavior is not None and count:
            yield {"type": "behavior", "behavior": behavior.snapshot()}
        yield {"type": "done", "status": status, "frames": count, "result_id": out.name if count else None,
               "video_saved": video_saved,
               "stage_ms": {k: 1000 * v / count for k, v in timing.items()} if count else {}}
