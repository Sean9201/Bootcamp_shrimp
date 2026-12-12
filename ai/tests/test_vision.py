"""영상 분석 루프 시험: 가짜 검출기·추적기로 짧은 합성 영상을 돌린다(ultralytics·모델 없이)."""

import json
import threading

import cv2
import numpy as np
import pytest

from shrimp_ai.vision import VideoAnalyzer, VideoRequest, read_preview

W, H, FPS, SEC = 320, 240, 10, 3


class _Boxes:
    """ultralytics Boxes 흉내: 인덱싱·cpu()·numpy() 만."""

    def __init__(self, data):
        self.data = np.asarray(data, dtype=np.float32).reshape(-1, 6)

    def __getitem__(self, idx):
        return _Boxes(self.data[idx])

    def cpu(self):
        return self

    def numpy(self):
        return self


class FakeDetector:
    """어두운 원 두 개(새우 1, 사료 1)를 그 자리에서 '검출'한다."""

    def __init__(self):
        self.t = 0

    def warmup(self, frame):
        return "FAKE"

    def predict(self, frame):
        x = 40 + 10 * self.t
        self.t += 1
        boxes = np.array([[x - 8, 100, x + 8, 116], [250, 50, 262, 62]], dtype=float)
        return boxes, ["shrimp", "feed"], type("R", (), {"boxes": _Boxes([[*boxes[0], 0.9, 0], [*boxes[1], 0.8, 2]])})()


class FakeTracker:
    """검출을 그대로 ID 1 로 돌려준다(x1,y1,x2,y2,id,score,cls,idx)."""

    def update(self, dets, frame):
        return [[*d[:4], 1, d[4], d[5], k] for k, d in enumerate(dets.data)]


@pytest.fixture
def video(tmp_path):
    p = tmp_path / "clip.mp4"
    vw = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    for t in range(FPS * SEC):
        f = np.full((H, W, 3), 200, np.uint8)
        cv2.circle(f, (40 + 10 * t, 108), 6, (40, 40, 40), -1)
        cv2.circle(f, (256, 56), 4, (30, 30, 30), -1)
        vw.write(f)
    vw.release()
    return p


def run(video, tmp_path, **kw):
    req = VideoRequest(start=0, seconds=SEC, stride=1, **kw)
    an = VideoAnalyzer(FakeDetector(), tracker_factory=lambda fps, cfg: FakeTracker())
    return list(an.run(video, req, tmp_path / "out", threading.Event(), threading.Event())), tmp_path / "out"


def test_events_and_files(video, tmp_path):
    evs, out = run(video, tmp_path, roi=[0.0, 0.0, 1.0, 1.0])
    types = [e["type"] for e in evs]
    assert types[:2] == ["status", "ready"] and types[-1] == "done"
    frames = [e for e in evs if e["type"] == "frame"]
    assert len(frames) == FPS * SEC and frames[0]["image"]
    assert frames[0]["shrimp"] == 1 and frames[0]["feed"] == 1
    # 한 프레임에 10 px 이동, 10 FPS → 100 px/s
    assert frames[5]["mean_speed"] == pytest.approx(100.0)
    assert frames[10]["roi_count"] == 1
    done = evs[-1]
    assert done["status"] == "complete" and done["result_id"] == "out"
    for name in ("frame_metrics.csv", "tracking.csv", "metadata.json", "results.zip", "occupancy.png",
                 "movement.png", "trajectories.png"):
        assert (out / name).is_file(), name
    assert json.loads((out / "metadata.json").read_text(encoding="utf-8"))["analyzed_frames"] == FPS * SEC


def test_stop_before_start(video, tmp_path):
    stop = threading.Event()
    stop.set()
    an = VideoAnalyzer(FakeDetector(), tracker_factory=lambda fps, cfg: FakeTracker())
    evs = list(an.run(video, VideoRequest(seconds=SEC), tmp_path / "out", stop, threading.Event()))
    assert evs[-1]["status"] == "stopped" and evs[-1]["frames"] == 0


def test_bad_start_reports_error(video, tmp_path):
    an = VideoAnalyzer(FakeDetector(), tracker_factory=lambda fps, cfg: FakeTracker())
    evs = list(an.run(video, VideoRequest(start=999), tmp_path / "out", threading.Event(), threading.Event()))
    assert [e["type"] for e in evs][-2:] == ["error", "done"] and evs[-1]["status"] == "error"


def test_preview(video):
    p = read_preview(video, 1.0)
    assert p["width"] == W and p["height"] == H and p["image"]
