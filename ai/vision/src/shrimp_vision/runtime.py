"""모델·GPU 준비를 분석 계산과 분리하고 자동 설치·외부 전송을 끈다."""

from __future__ import annotations

import gc
import os

from .config import CONFIDENCE, IMGSZ, MAX_DETECTIONS, Settings
from .errors import VisionError


def configure_process(settings: Settings):
    """영상 프로세스의 설정·캐시를 별도 출력 경로에 한정한다."""
    cache = settings.output_dir / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    os.environ["YOLO_AUTOINSTALL"] = "false"
    os.environ["YOLO_OFFLINE"] = "true"
    os.environ["YOLO_CONFIG_DIR"] = str(cache)
    os.environ["MPLCONFIGDIR"] = str(cache / "matplotlib")


def gpu_status(settings: Settings) -> dict:
    """요청한 실제 GPU를 확인한다. CPU를 대체 장치로 선택하지 않는다."""
    try:
        import openvino as ov

        core = ov.Core()
        devices = core.available_devices
        if not any(str(d).startswith("GPU") for d in devices):
            raise RuntimeError("OpenVINO에 GPU가 없습니다.")
        name = core.get_property(settings.expected_device, "FULL_DEVICE_NAME")
        return dict(available=True, device=settings.expected_device, name=name)
    except Exception as exc:
        return dict(available=False, code="gpu_unavailable", message=str(exc))


class ModelRuntime:
    """원본과 같은 YOLO 호출 및 실제 OpenVINO 실행 장치 검증."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.model = None
        self.device = "UNVERIFIED"
        self.opts = dict(imgsz=IMGSZ, conf=CONFIDENCE, max_det=MAX_DETECTIONS,
                         device=settings.device, verbose=False)

    def prepare(self, first):
        """첫 프레임을 원본처럼 한 번 예열한 뒤 GPU 실행 여부를 확인한다."""
        if not self.settings.model_dir.is_dir() or not list(self.settings.model_dir.glob("*.xml")):
            raise VisionError("model_missing", "OpenVINO 모델 폴더 또는 XML이 없습니다.")
        status = gpu_status(self.settings)
        if not status["available"]:
            raise VisionError("gpu_unavailable", status["message"])
        configure_process(self.settings)
        from ultralytics import YOLO

        self.model = YOLO(str(self.settings.model_dir), task="detect")
        self.model.predict(source=first, **self.opts)
        wrapper = self.model.predictor.model
        for obj in (wrapper, getattr(wrapper, "backend", None)):
            compiled = getattr(obj, "ov_compiled_model", None)
            if compiled is not None:
                devices = list(compiled.get_property("EXECUTION_DEVICES"))
                self.device = ", ".join(devices)
                if (self.settings.expected_device not in devices
                        or any(not d.startswith("GPU") for d in devices)):
                    raise VisionError("gpu_execution_mismatch", "요청한 GPU에서 실행되지 않았습니다: " + self.device)
                return
        raise VisionError("gpu_unverified", "실제 OpenVINO 실행 장치를 확인할 수 없습니다.")

    def predict(self, frame):
        """검출 상자를 원본 결과 객체 그대로 돌려준다."""
        return self.model.predict(source=frame, **self.opts)[0]

    def close(self):
        """모델·예측기 참조를 놓아 OpenVINO 자원을 회수한다."""
        self.model = None
        gc.collect()
