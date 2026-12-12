"""영상 분석 API: 가짜 검출기·추적기로 업로드 → 미리보기 → 분석 스트림 → 결과 파일(실제 YOLO 없이)."""

import json
import uuid

import pytest

cv2 = pytest.importorskip("cv2")
import numpy as np  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402

W, H, FPS, SEC = 160, 120, 10, 2


class _Boxes:
    def __init__(self, data):
        self.data = np.asarray(data, dtype=np.float32).reshape(-1, 6)

    def __getitem__(self, idx):
        return _Boxes(self.data[idx])

    def cpu(self):
        return self

    def numpy(self):
        return self


class FakeDetector:
    available = True

    def warmup(self, frame):
        return "FAKE"

    def predict(self, frame):
        b = np.array([[20, 20, 36, 36]], dtype=float)
        return b, ["shrimp"], type("R", (), {"boxes": _Boxes([[*b[0], 0.9, 0]])})()


class FakeTracker:
    def update(self, dets, frame):
        return [[*d[:4], 1, d[4], d[5], k] for k, d in enumerate(dets.data)]


def make_clip(path):
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    for _ in range(FPS * SEC):
        vw.write(np.full((H, W, 3), 180, np.uint8))
    vw.release()


@pytest.fixture
def vclient(settings, tmp_path, monkeypatch):
    import shrimp_ai.vision.analyzer as an
    monkeypatch.setattr(an, "make_tracker", lambda fps, cfg: FakeTracker())
    monkeypatch.setattr(an.VideoAnalyzer.__init__, "__defaults__", (an.VisionConfig(), lambda fps, cfg: FakeTracker()))
    s = settings.model_copy(update={"video_dir": tmp_path / "videos", "serve_frontend": False})
    with TestClient(create_app(s)) as c:
        c.app.state.video.detector = FakeDetector()
        yield c


def test_upload_preview_analyze(vclient, tmp_path):
    clip = tmp_path / "clip.mp4"
    make_clip(clip)
    with clip.open("rb") as f:
        r = vclient.post("/api/v1/video/videos", files={"file": ("clip.mp4", f, "video/mp4")})
    assert r.status_code == 200 and r.json() == {"name": "clip.mp4"}
    assert vclient.get("/api/v1/video/videos").json()[0]["name"] == "clip.mp4"
    p = vclient.get("/api/v1/video/preview", params={"name": "clip.mp4", "start": 0}).json()
    assert p["width"] == W and p["image"]

    rid = str(uuid.uuid4())
    with vclient.stream("POST", "/api/v1/video/analyses",
                        json={"name": "clip.mp4", "run_id": rid, "stride": 1, "seconds": SEC}) as r:
        evs = [json.loads(x) for x in r.iter_lines() if x]
    assert evs[0]["type"] == "status" and evs[-1]["type"] == "done" and evs[-1]["status"] == "complete"
    assert sum(e["type"] == "frame" for e in evs) == FPS * SEC
    r = vclient.get(f"/api/v1/video/analyses/{rid}/files/frame_metrics.csv")
    assert r.status_code == 200 and b"mean_speed" in r.content
    assert vclient.get("/health").json()["vision"]["videos"] == 1


def test_errors(vclient):
    assert vclient.get("/api/v1/video/preview", params={"name": "../x.mp4"}).json()["error"]["code"] == "video_not_found"
    r = vclient.post("/api/v1/video/analyses", json={"name": "x.mp4", "run_id": "bad"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_run_id"
    r = vclient.post("/api/v1/video/analyses", json={"name": "x.mp4", "run_id": str(uuid.uuid4()), "roi": [0.5, 0, 0.1, 1]})
    assert r.status_code == 422
    r = vclient.post(f"/api/v1/video/analyses/{uuid.uuid4()}/stop")
    assert r.status_code == 404 and r.json()["error"]["code"] == "run_not_active"
