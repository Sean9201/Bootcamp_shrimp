"""경로·시간·기준값의 모델 없는 회귀 테스트."""

import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from shrimp_vision.config import RunRequest, Settings, canonical_id
from shrimp_vision.errors import VisionError
from shrimp_vision.metrics import GraphAccumulator, relative_activity
from support import settings


class ConfigTests(unittest.TestCase):
    """입출력 경계를 검증한다."""

    def test_lightweight_import(self):
        """패키지 import만으로 추론 라이브러리를 불러오지 않는다."""
        code = "import sys,json,shrimp_vision;print(json.dumps([n for n in ['cv2','openvino','ultralytics','numpy'] if n in sys.modules]))"
        result = subprocess.check_output([sys.executable, "-I", "-B", "-c", code], text=True)
        self.assertEqual(json.loads(result), [])

    def test_invalid_numeric_settings(self):
        """비유한 시간·잘못된 stride를 요청 경계에서 거부한다."""
        for kwargs in [dict(start=math.inf), dict(start=-1), dict(seconds=math.nan),
                       dict(seconds=0), dict(seconds=7201), dict(stride=0),
                       dict(stride=True), dict(trails=1)]:
            with self.subTest(kwargs=kwargs), self.assertRaises(VisionError):
                RunRequest("sample.mp4", **kwargs)

    def test_roi_boundaries(self):
        """0과 1 경계는 허용하고 역방향·비유한 좌표는 거부한다."""
        self.assertEqual(RunRequest("x.mp4", roi=[0, 0, 1, 1]).roi, (0, 0, 1, 1))
        for roi in [[0, 0, 0, 1], [1, 0, 0, 1], [-.1, 0, 1, 1],
                    [0, 0, math.inf, 1], [0, 1], [0, 0, "x", 1]]:
            with self.subTest(roi=roi), self.assertRaises(VisionError):
                RunRequest("x.mp4", roi=roi)

    def test_file_path_escape(self):
        """절대·상대 탈출·URL·다른 확장자를 거부한다."""
        with tempfile.TemporaryDirectory() as temp:
            s = settings(temp)
            self.assertTrue(s.video_path("sample.mp4").is_file())
            for name in ["../sample.mp4", "..\\sample.mp4", "C:\\sample.mp4",
                         "http://host/x.mp4", "missing.mp4", "sample.txt"]:
                with self.subTest(name=name), self.assertRaises(VisionError):
                    s.video_path(name)

    def test_output_cannot_overlap_inputs(self):
        """입력과 같은 경로 또는 상하위 출력 위치를 거부한다."""
        with tempfile.TemporaryDirectory() as temp:
            s = settings(temp)
            for output in [s.video_dir, s.video_dir/"out", s.video_dir.parent, s.model_dir]:
                with self.subTest(output=output), self.assertRaises(VisionError):
                    Settings(s.model_dir, s.video_dir, output)

    def test_cpu_configuration_rejected(self):
        """설정으로 CPU fallback을 켤 수 없다."""
        with tempfile.TemporaryDirectory() as temp:
            s = settings(temp)
            with self.assertRaises(VisionError):
                Settings(s.model_dir, s.video_dir, s.output_dir, device="cpu")
            with self.assertRaises(VisionError):
                Settings(s.model_dir, s.video_dir, s.output_dir, expected_device="CPU")

    def test_id_validation(self):
        """실행 ID에 경로를 넣을 수 없다."""
        for value in ["../result", "", "not-a-uuid", "A"*36]:
            with self.subTest(value=value), self.assertRaises(VisionError):
                canonical_id(value)

    def test_link_escape_when_supported(self):
        """링크 생성 권한이 있으면 외부 파일 링크도 검증한다."""
        with tempfile.TemporaryDirectory() as temp:
            s = settings(temp)
            outside = Path(temp)/"outside.mp4"
            outside.write_bytes(b"x")
            link = s.video_dir/"linked.mp4"
            try:
                link.symlink_to(outside)
            except OSError:
                # Windows 링크 권한이 없는 경우 경로 resolve 결과를 직접 대역한다.
                from unittest.mock import patch
                with patch("shrimp_vision.config.Path.resolve", return_value=outside):
                    with self.assertRaises(VisionError):
                        s.video_path("linked.mp4")
                return
            with self.assertRaises(VisionError):
                s.video_path("linked.mp4")


class GraphTests(unittest.TestCase):
    """가중 속도·면적 중앙값·표시 창을 확인한다."""

    @staticmethod
    def row(seconds, speed, valid, area, roi=None):
        return dict(seconds=seconds, mean_speed=speed, valid=valid, feed_area=area,
                    dot_area=area+1, total_area=2*area+1, roi_count=roi)

    def test_weighted_speed_and_median(self):
        """평균의 평균으로 바꾸지 않고 유효 관측 수로 가중한다."""
        graph = GraphAccumulator()
        graph.add(self.row(0, 10., 1, 1, 2))
        graph.add(self.row(.1, 30., 3, 9, 6))
        value = graph.snapshot(5)[0]
        self.assertEqual(value["speed"], 25)
        self.assertEqual(value["activity"], 500)
        self.assertEqual(value["feed"], 5)
        self.assertEqual(value["roi"], 4)

    def test_missing_is_not_zero(self):
        """기준·속도가 없으면 null이고 면적 0은 그대로 남는다."""
        graph = GraphAccumulator()
        graph.add(self.row(0, None, 0, 0))
        value = graph.snapshot(None)[0]
        self.assertIsNone(value["speed"])
        self.assertIsNone(value["activity"])
        self.assertEqual(value["feed"], 0)
        self.assertIsNone(relative_activity(10, 0))

    def test_last_300_seconds(self):
        """오래 실행해도 그래프 보관 개수는 300초로 제한한다."""
        graph = GraphAccumulator()
        for i in range(501):
            graph.add(self.row(i, 1, 1, i))
        self.assertEqual(len(graph.bins), 300)
        self.assertEqual(graph.snapshot(1)[0]["t"], 201.5)
