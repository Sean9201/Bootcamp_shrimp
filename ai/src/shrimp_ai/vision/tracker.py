"""새우만 따로 추적하는 ByteTrack. 친구 작업 experiments/activity_preview.py 의 make_tracker 를 옮김."""

from __future__ import annotations

import inspect
from types import SimpleNamespace

from shrimp_ai.config import VisionConfig


def make_tracker(sample_fps: float, cfg: VisionConfig = VisionConfig()):
    """샘플링 FPS 와 무관하게 약 track_buffer_sec 초 동안 놓친 개체를 기억하는 ByteTrack."""
    from ultralytics.trackers.byte_tracker import BYTETracker

    kwargs = dict(track_high_thresh=cfg.track_high_thresh, track_low_thresh=cfg.track_low_thresh,
                  new_track_thresh=cfg.new_track_thresh, match_thresh=cfg.match_thresh, fuse_score=True)
    if "frame_rate" in inspect.signature(BYTETracker).parameters:
        # 이 판은 버퍼를 frame_rate/30 배로 늘리므로 30 프레임 = track_buffer_sec 초가 되게 맞춘다
        args = SimpleNamespace(**kwargs, track_buffer=round(30 * cfg.track_buffer_sec))
        return BYTETracker(args, frame_rate=sample_fps)
    args = SimpleNamespace(**kwargs, track_buffer=max(1, round(sample_fps * cfg.track_buffer_sec)))
    return BYTETracker(args)
