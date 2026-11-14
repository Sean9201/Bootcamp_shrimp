"""명령줄: propose(후보 미리 찍기) / serve(확인 화면 열기)."""

from __future__ import annotations

import argparse
import webbrowser

from shrimp_ai.labeler.propose import propose


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m shrimp_ai.labeler", description="반자동 클릭 라벨링")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("propose", help="지금 모델로 클릭 후보를 미리 찍는다")
    p.add_argument("wav")
    p.add_argument("--out", required=True, help="작업 폴더(제안·판정·정답 파일이 여기에 쌓임)")
    p.add_argument("--model", default="artifacts/click_cnn.pt", help="CNN 가중치. 'none' 이면 확률 없이 후보만")
    p.add_argument("--k", type=float, default=None, help="후보 민감도(작을수록 많이 잡음, 기본은 설정값)")
    p.add_argument("--start-min", type=float, default=0.0, help="볼 구간 시작(분, 녹음 시작 기준)")
    p.add_argument("--end-min", type=float, default=None, help="볼 구간 끝(분)")
    p.add_argument("--channel", type=int, default=0, help="다채널 녹음이면 쓸 채널 번호")
    s = sub.add_parser("serve", help="확인 화면 열기")
    s.add_argument("folder")
    s.add_argument("--port", type=int, default=5600)
    s.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()

    if a.cmd == "propose":
        model = None if a.model.lower() == "none" else a.model
        path = propose(a.wav, a.out, model, a.k, a.start_min * 60, None if a.end_min is None else a.end_min * 60,
                       a.channel)
        print(f"제안 저장: {path}")
    else:
        import uvicorn

        from shrimp_ai.labeler.app import create_app
        url = f"http://127.0.0.1:{a.port}/"
        print(f"라벨링 화면: {url}  (끄려면 Ctrl+C)")
        if not a.no_browser:
            webbrowser.open(url)
        uvicorn.run(create_app(a.folder), host="127.0.0.1", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
