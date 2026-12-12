"""YOLO(OpenVINO) 검출기. 모델은 한 번 읽어 두고 분석마다 같이 쓴다.

장치(device)는 설정값이다. 'intel:gpu' 처럼 OpenVINO 장치를 주면 그 장치가 없을 때 ultralytics 가 AUTO 로 바꾼다.
그래도 첫 추론이 실패하면 'cpu' 로 모델을 다시 읽어 한 번 더 시도한다(발표장 노트북이 달라도 끊기지 않게).
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np

from shrimp_ai.config import VisionConfig

log = logging.getLogger(__name__)
FALLBACK_DEVICE = "cpu"


class YoloDetector:
    """ultralytics YOLO 래퍼: predict(frame) → (상자 xyxy, 클래스 이름 목록, 원본 결과)."""

    def __init__(self, model_dir: str | Path, device: str = FALLBACK_DEVICE, cfg: VisionConfig = VisionConfig()):
        self.model_dir, self.requested_device, self.cfg = Path(model_dir), device, cfg
        self.device = device
        self._model = None
        self._warm = False
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        """모델 폴더가 있는지(가중치 로딩 전 빠른 확인)."""
        return self.model_dir.is_dir()

    def _load(self, device: str):
        from ultralytics import YOLO
        self._model = YOLO(str(self.model_dir), task="detect")
        self.device, self._warm = device, False

    def _opts(self) -> dict:
        c = self.cfg
        return dict(imgsz=c.imgsz, conf=c.conf, max_det=c.max_det, device=self.device, verbose=False)

    def warmup(self, frame: np.ndarray) -> str:
        """첫 추론(장치 컴파일). 실패하면 cpu 로 다시. 실제 실행 장치 이름을 돌려준다."""
        with self._lock:
            if self._model is None:
                self._load(self.requested_device)
            if not self._warm:
                try:
                    self._model.predict(source=frame, **self._opts())
                except Exception as e:  # 장치 없음·드라이버 문제
                    if self.device == FALLBACK_DEVICE:
                        raise
                    log.warning("YOLO 장치 '%s' 실패(%s) — cpu 로 다시 시도", self.device, e)
                    self._load(FALLBACK_DEVICE)
                    self._model.predict(source=frame, **self._opts())
                self._warm = True
            return self.execution_device()

    def execution_device(self) -> str:
        """OpenVINO 가 실제로 고른 장치(예: GPU.0). 알 수 없으면 설정값."""
        pred = getattr(self._model, "predictor", None)
        wrapper = getattr(pred, "model", None)
        for obj in (wrapper, getattr(wrapper, "backend", None)):
            compiled = getattr(obj, "ov_compiled_model", None)
            if compiled is not None:
                try:
                    return ", ".join(compiled.get_property("EXECUTION_DEVICES"))
                except Exception:
                    break
        return self.device

    def predict(self, frame: np.ndarray):
        """프레임 하나 → (boxes (N,4) xyxy, names [소문자], result)."""
        result = self._model.predict(source=frame, **self._opts())[0]
        boxes = result.boxes.xyxy.cpu().numpy()
        names = [str(result.names[c]).lower() for c in result.boxes.cls.int().cpu().tolist()]
        return boxes, names, result
