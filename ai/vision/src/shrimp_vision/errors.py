"""내부 작업과 HTTP에서 공유하는 명시적 오류."""


class VisionError(Exception):
    """기계 판독 코드와 사용자 메시지를 함께 보관한다."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class BusyError(VisionError):
    """GPU 작업이 이미 실행 중일 때 사용한다."""

    def __init__(self):
        super().__init__("busy", "다른 영상 분석이 실행 중입니다.")
