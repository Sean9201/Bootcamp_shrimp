"""정상 설치된 패키지의 독립 분석·워커 명령."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import RunRequest, Settings
from .errors import VisionError


def main(argv=None):
    """모델과 연구 자료의 실제 위치는 실행 인자로만 받는다."""
    parser = argparse.ArgumentParser(description="독립 GPU 영상 엔진")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("analyze", "worker"):
        sub = commands.add_parser(command)
        sub.add_argument("--model-dir", type=Path, required=True)
        sub.add_argument("--video-dir", type=Path, required=True)
        sub.add_argument("--output-dir", type=Path, required=True)
        sub.add_argument("--device", default="xpu")
        sub.add_argument("--expected-device", default="GPU.0")
        sub.add_argument("--model-label", default=None)
        if command == "analyze":
            sub.add_argument("--name", required=True)
            sub.add_argument("--start", type=float, default=0)
            sub.add_argument("--seconds", type=float, default=60)
            sub.add_argument("--stride", type=int, default=3)
            sub.add_argument("--roi", type=float, nargs=4)
            sub.add_argument("--no-trails", action="store_true")
            sub.add_argument("--no-dots", action="store_true")
            sub.add_argument("--save-video", action="store_true")
        else:
            sub.add_argument("--host", default="127.0.0.1")
            sub.add_argument("--port", type=int, default=8766)
    args = parser.parse_args(argv)
    try:
        settings = Settings(args.model_dir, args.video_dir, args.output_dir, args.device,
                            args.expected_device, args.model_label)
        if args.command == "worker":
            from .worker import serve
            serve(settings, args.host, args.port)
            return 0
        from .jobs import JobManager
        jobs = JobManager(settings)
        try:
            request = RunRequest(args.name, args.stride, args.start, args.seconds, not args.no_trails,
                                 not args.no_dots, args.save_video, args.roi)
            rid = jobs.start(request)
            state = jobs.wait(rid, timeout=max(120, args.seconds * 10 + 120))
            print(json.dumps(state, ensure_ascii=False, allow_nan=False))
            return 0 if state["status"] == "complete" else 2
        finally:
            jobs.shutdown()
    except (VisionError, TimeoutError) as exc:
        print(json.dumps({"error": {"code": getattr(exc, "code", "timeout"), "message": str(exc)}},
                         ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
