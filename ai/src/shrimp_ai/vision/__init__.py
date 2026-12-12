"""영상 분석(YOLO 이동 탐지). 친구 작업 SHRIMP AI V2.1 을 이 패키지로 옮겼다. 형식은 docs/interfaces.md 4절."""

from shrimp_ai.vision.analyzer import VideoAnalyzer, VideoRequest, read_preview
from shrimp_ai.vision.detector import YoloDetector

__all__ = ["VideoAnalyzer", "VideoRequest", "YoloDetector", "read_preview"]
