"""원본 activity_preview.make_tracker를 실험 폴더 의존성 없이 이식한다."""

import inspect
from types import SimpleNamespace


def make_tracker(sample_fps):
    """표본 FPS에 맞춘 원본 ByteTrack 설정을 유지한다."""
    from ultralytics.trackers.byte_tracker import BYTETracker

    kwargs = dict(track_high_thresh=0.25, track_low_thresh=0.10,
                  new_track_thresh=0.25, match_thresh=0.8, fuse_score=True)
    if "frame_rate" in inspect.signature(BYTETracker).parameters:
        args = SimpleNamespace(**kwargs, track_buffer=30)
        return BYTETracker(args, frame_rate=sample_fps)
    args = SimpleNamespace(**kwargs, track_buffer=max(1, round(sample_fps)))
    return BYTETracker(args)
