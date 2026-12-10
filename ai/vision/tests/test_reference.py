"""환경 변수로 제공한 읽기 전용 원본·Phase 2A 자료와 선택적으로 비교한다."""

import csv
import importlib.util
import json
import os
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

from shrimp_vision.behavior import Behavior
from shrimp_vision.masks import make_masks, render

SOURCE = os.environ.get("SHRIMP_VISION_SOURCE_ROOT")
BASELINE = os.environ.get("SHRIMP_VISION_PHASE2A")
RESULT = os.environ.get("SHRIMP_VISION_REFERENCE_RUN")


def load(path, name):
    """원본 파일을 제자리에서 읽기만 하며 sys.path는 변경하지 않는다."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(SOURCE and BASELINE and RESULT, "읽기 전용 기준 경로 3개를 환경 변수로 지정해야 함")
class ReferenceTests(unittest.TestCase):
    """실제 고정 상자·중심점을 동일한 원본 계산에 전달한다."""

    def test_fixed_boxes_all_masks_and_render_pixels(self):
        """실제 3프레임의 입자 표시 ON/OFF 마스크·렌더가 정확 일치한다."""
        source = load(Path(SOURCE)/"backend"/"masks_fast.py", "reference_masks_fast")
        fixtures = sorted((Path(BASELINE)/"mask-fixtures").glob("*.npz"))
        self.assertEqual(len(fixtures), 3)
        for path in fixtures:
            with np.load(path) as data:
                frame, boxes, names = data["frame"], data["boxes"], data["names"].tolist()
            a, b = source.make_masks(frame, boxes, names), make_masks(frame, boxes, names)
            for old, new in zip(a[:3], b[:3]):
                np.testing.assert_array_equal(old, new)
            self.assertEqual(a[3], b[3])
            for dots in [True, False]:
                np.testing.assert_array_equal(
                    source.render(frame, *a[:2], a[2] if dots else np.zeros_like(a[2])),
                    render(frame, *b[:2], b[2] if dots else np.zeros_like(b[2])))

    def test_fixed_tracking_behavior_and_all_export_pixels(self):
        """2A 중심점 전부에 대한 ROI·집계·PNG를 사전 오차로 비교한다."""
        source = load(Path(SOURCE)/"backend"/"behavior.py", "reference_behavior")
        metadata = json.loads((Path(RESULT)/"metadata.json").read_text(encoding="utf-8"))
        baseline = json.loads((Path(BASELINE)/"vision-baseline.json").read_text(encoding="utf-8"))
        fps, stride, total = metadata["source_fps"], metadata["stride"], metadata["decoded_frames"]
        width, height = baseline["ready"]["width"], baseline["ready"]["height"]
        start = round(metadata["start"] * fps)
        grouped = defaultdict(dict)
        with (Path(RESULT)/"tracking.csv").open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                grouped[int(row["frame"])][int(row["track_id"])] = (float(row["center_x"]), float(row["center_y"]))
        old = source.Behavior(width, height, stride/fps, metadata["roi_normalized_xyxy"])
        new = Behavior(width, height, stride/fps, metadata["roi_normalized_xyxy"])
        previous = {}
        for index in range(0, total, stride):
            current = grouped[start + index]
            a = old.update(current, previous, min(stride/fps, (total-index)/fps))
            b = new.update(current, previous, min(stride/fps, (total-index)/fps))
            for key in a:
                if a[key] is None:
                    self.assertIsNone(b[key])
                else:
                    np.testing.assert_allclose(a[key], b[key], atol=1e-9, rtol=1e-12)
            previous = current
        self.assertEqual(old.snapshot(), new.snapshot())
        with tempfile.TemporaryDirectory() as directory:
            first = np.load(next((Path(BASELINE)/"mask-fixtures").glob("frame_0.npz")))["frame"]
            a, b = Path(directory)/"old", Path(directory)/"new"
            a.mkdir(); b.mkdir()
            old.save(a, first); new.save(b, first)
            for path in a.iterdir():
                if path.suffix == ".png":
                    np.testing.assert_array_equal(cv2.imdecode(np.fromfile(path, np.uint8), 1),
                                                  cv2.imdecode(np.fromfile(b/path.name, np.uint8), 1))
                else:
                    self.assertEqual(path.read_bytes(), (b/path.name).read_bytes())
