"""모델 없이 실제 처리 루프와 파일 출력을 검증하는 작은 입력 경계."""

import time
from pathlib import Path

import cv2
import numpy as np

from shrimp_vision.config import Settings
from shrimp_vision.engine import VisionEngine


class Array:
    """Ultralytics 결과 배열에서 엔진이 쓰는 인터페이스만 제공한다."""
    def __init__(self, value):
        self.value = np.asarray(value)
    def cpu(self):
        return self
    def numpy(self):
        return self.value
    def int(self):
        return Array(self.value.astype(int))
    def tolist(self):
        return self.value.tolist()


class Boxes:
    """검출 상자와 클래스의 작은 대역 객체."""
    def __init__(self, values):
        self.values = np.asarray(values, dtype=float).reshape(-1, 6)
        self.xyxy = Array(self.values[:, :4])
        self.cls = Array(self.values[:, 5])
    def __getitem__(self, index):
        return Boxes(self.values[index])
    def cpu(self):
        return self
    def numpy(self):
        return self.values


class Capture:
    """디코딩 수와 광고된 프레임 수를 따로 정해 partial도 재현한다."""
    def __init__(self, fps=10., frames=100, readable=None):
        self.fps, self.frames = fps, frames
        self.readable = frames if readable is None else readable
        self.position = 0
        self.released = False
    def isOpened(self):
        return True
    def get(self, prop):
        return self.fps if prop == cv2.CAP_PROP_FPS else self.frames
    def set(self, prop, value):
        self.position = int(value)
    def read(self):
        if self.position >= self.readable:
            return False, None
        image = np.full((72, 96, 3), 180, np.uint8)
        image[30:33, 30:33] = 0
        image[0, 0, 0] = self.position % 256
        self.position += 1
        return True, image
    def grab(self):
        if self.position >= self.readable:
            return False
        self.position += 1
        return True
    def release(self):
        self.released = True


class Runtime:
    """추론 대신 고정 상자를 제공하고 장치·해제·실패를 관찰한다."""
    def __init__(self, settings, *, delay=0, fail_at=None, device="GPU.0"):
        self.delay, self.fail_at, self.device = delay, fail_at, device
        self.calls = 0
        self.closed = False
    def prepare(self, first):
        return None
    def predict(self, frame):
        if self.delay:
            time.sleep(self.delay)
        if self.calls == self.fail_at:
            raise RuntimeError("injected inference failure")
        self.calls += 1
        return type("Result", (), dict(
            boxes=Boxes([[15, 15, 25, 25, .9, 0], [28, 28, 35, 35, .9, 1]]),
            names={0: "shrimp", 1: "feed"}))()
    def close(self):
        self.closed = True


class Tracker:
    """중심점 이동·공백·ID 변경·중복 ID를 재현한다."""
    def __init__(self, positions=None, duplicate=False):
        self.positions, self.duplicate = positions, duplicate
    def update(self, detections, frame):
        index = int(frame[0, 0, 0])
        positions = self.positions.get(index, {}) if self.positions is not None else {1: (20 + index, 20)}
        rows = [[x-2, y-2, x+2, y+2, tid, .9, 0, 0] for tid, (x, y) in positions.items()]
        if self.duplicate and rows:
            rows.append(rows[0])
        return np.asarray(rows).reshape(-1, 8)


def settings(root):
    """임시 모델·입력·출력을 서로 다른 폴더로 만든다."""
    root = Path(root)
    model, video = root / "models" / "best_openvino_model", root / "videos"
    model.mkdir(parents=True)
    video.mkdir()
    (model / "best.xml").write_text("unit-test placeholder", encoding="utf-8")
    (video / "sample.mp4").write_bytes(b"unit-test placeholder")
    return Settings(model, video, root / "output")


class Factory:
    """실제 엔진에 관찰 가능한 경계 객체를 주입한다."""
    def __init__(self, *, fps=10., frames=100, readable=None, delay=0,
                 fail_at=None, device="GPU.0", positions=None, duplicate=False):
        self.fps, self.frames, self.readable = fps, frames, readable
        self.delay, self.fail_at, self.device = delay, fail_at, device
        self.positions, self.duplicate = positions, duplicate
        self.captures, self.runtimes, self.sample_fps = [], [], []
    def capture(self, path):
        value = Capture(self.fps, self.frames, self.readable)
        self.captures.append(value)
        return value
    def runtime(self, config):
        value = Runtime(config, delay=self.delay, fail_at=self.fail_at, device=self.device)
        self.runtimes.append(value)
        return value
    def tracker(self, fps):
        self.sample_fps.append(fps)
        return Tracker(self.positions, self.duplicate)
    def engine(self, config):
        return VisionEngine(config, runtime_factory=self.runtime, tracker_factory=self.tracker,
                            capture_factory=self.capture)
