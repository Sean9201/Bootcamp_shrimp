"""GPU 사전 확인·실제 장치 확인을 모델 다운로드 없이 검증한다."""

import tempfile
import types
import unittest
from unittest.mock import patch

import numpy as np

from shrimp_vision.errors import VisionError
from shrimp_vision.runtime import ModelRuntime, gpu_status
from shrimp_vision.tracker import make_tracker
from support import settings


class RuntimeTests(unittest.TestCase):
    """네이티브 경계만 대역으로 바꾸어 fallback을 금지한다."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = settings(self.temp.name)

    def test_gpu_unavailable_before_yolo_load(self):
        """GPU가 없으면 YOLO 객체를 만들기 전에 실패한다."""
        runtime = ModelRuntime(self.config)
        with patch("shrimp_vision.runtime.gpu_status", return_value={"available": False, "message": "unit no GPU"}):
            with self.assertRaises(VisionError) as raised:
                runtime.prepare(np.zeros((4, 4, 3), np.uint8))
        self.assertEqual(raised.exception.code, "gpu_unavailable")
        self.assertIsNone(runtime.model)

    def test_actual_execution_device_and_original_options(self):
        """GPU.0 확인과 원본 YOLO 옵션을 검사하고 CPU·미확인을 거부한다."""
        for devices, expected in [(["GPU.0"], None), (["CPU"], "gpu_execution_mismatch"),
                                  (None, "gpu_unverified")]:
            calls = []
            compiled = types.SimpleNamespace(get_property=lambda key: devices) if devices is not None else None
            wrapper = types.SimpleNamespace(ov_compiled_model=compiled)
            class Model:
                """컴파일 장치·추론 인자를 관찰하는 로컬 대역."""
                predictor = types.SimpleNamespace(model=wrapper)
                def __init__(self, path, task):
                    calls.append((path, task))
                def predict(self, **kwargs):
                    calls.append(kwargs)
                    return ["prediction"]
            runtime = ModelRuntime(self.config)
            with patch.dict("sys.modules", {"ultralytics": types.SimpleNamespace(YOLO=Model)}), \
                    patch("shrimp_vision.runtime.gpu_status", return_value={"available": True}), \
                    patch("shrimp_vision.runtime.configure_process"):
                if expected:
                    with self.assertRaises(VisionError) as raised:
                        runtime.prepare(np.zeros((4, 4, 3), np.uint8))
                    self.assertEqual(raised.exception.code, expected)
                else:
                    runtime.prepare(np.zeros((4, 4, 3), np.uint8))
                    self.assertEqual(runtime.device, "GPU.0")
                    self.assertEqual(runtime.predict("frame"), "prediction")
                self.assertEqual({k: v for k, v in calls[1].items() if k != "source"},
                                 dict(imgsz=1280, conf=.25, max_det=500, device="xpu", verbose=False))
                runtime.close()
                self.assertIsNone(runtime.model)

    def test_gpu_probe_failure_explicit(self):
        """드라이버·OpenVINO 초기화 실패를 준비 실패로 반환한다."""
        with patch.dict("sys.modules", {"openvino": types.SimpleNamespace(Core=lambda: (_ for _ in ()).throw(RuntimeError("driver")))}):
            self.assertEqual(gpu_status(self.config)["code"], "gpu_unavailable")

    def test_bytetrack_current_installed_signature(self):
        """실제 ByteTrack 생성자의 유효 인자를 확인한다."""
        tracker = make_tracker(10)
        self.assertEqual(tracker.args.track_high_thresh, .25)
        self.assertEqual(tracker.args.track_low_thresh, .1)
        self.assertEqual(tracker.args.new_track_thresh, .25)
        self.assertEqual(tracker.args.match_thresh, .8)
        self.assertTrue(tracker.args.fuse_score)
