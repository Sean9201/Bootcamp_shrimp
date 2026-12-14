"""반자동 라벨링 2단계: 로컬 웹 화면. 후보 하나씩 파형·스펙트로그램·소리를 보고 판정하고, 놓친 클릭은 추가한다.

로컬 전용(127.0.0.1). 녹음은 외부로 보내지 않는다.
"""

from __future__ import annotations

import base64
import io
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
from scipy import signal

from shrimp_ai.config import LabelerConfig
from shrimp_ai.labeler.store import KINDS, LABELS, LabelStore

STATIC = Path(__file__).parent / "static"


class LabelReq(BaseModel):
    id: str
    label: str | None = None
    kind: str | None = None


class AddReq(BaseModel):
    t: float


class IdReq(BaseModel):
    id: str


class BulkReq(BaseModel):
    label: str
    min_prob: float | None = None
    max_prob: float | None = None
    kind: str | None = None


def create_app(folder: str | Path, cfg: LabelerConfig = LabelerConfig()) -> FastAPI:
    store = LabelStore(folder)
    s = store.session
    wav, sr, ch = Path(s["wav"]), int(s["samplerate"]), int(s["channel"])
    frames = sf.info(wav).frames
    app = FastAPI(title="TickTechTalk 클릭 라벨링")

    def read(t0: float, t1: float) -> tuple[np.ndarray, float]:
        """원본 녹음 [t0, t1) 초 구간(범위 밖은 잘라 냄)과 실제 시작 시각."""
        a = max(0, int(t0 * sr))
        b = min(frames, max(a + 1, int(t1 * sr)))
        with sf.SoundFile(wav) as f:
            f.seek(a)
            x = f.read(b - a, dtype="float32", always_2d=True)[:, ch]
        return x, a / sr

    def item_json(i: dict) -> dict:
        return {k: i[k] for k in ("id", "t", "prob", "label", "kind", "source")}

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return (STATIC / "index.html").read_text(encoding="utf-8")

    @app.get("/api/state")
    def state() -> dict:
        return {"session": s, "labels": LABELS, "kinds": KINDS, "counts": store.counts(),
                "items": [item_json(i) for i in sorted(store.items.values(), key=lambda i: i["t"])],
                "config": {"review_window_ms": cfg.review_window_ms, "browse_window_sec": cfg.browse_window_sec}}

    @app.get("/api/view")
    def view(t0: float = Query(...), t1: float = Query(...)) -> dict:
        """화면용 파형(픽셀별 최소·최대)과 스펙트로그램(0~255 밝기)."""
        if t1 <= t0:
            raise HTTPException(400, "t1 > t0 이어야 함")
        x, start = read(t0, t1)
        n = cfg.view_points
        edges = np.linspace(0, len(x), n + 1).astype(int)
        lo = [float(x[a:max(b, a + 1)].min()) for a, b in zip(edges[:-1], edges[1:])]
        hi = [float(x[a:max(b, a + 1)].max()) for a, b in zip(edges[:-1], edges[1:])]
        nfft = max(16, int(cfg.spec_nfft_sec * sr))
        hop = max(1, nfft // 8, len(x) // cfg.spec_max_cols)
        if len(x) < nfft:
            x = np.pad(x, (0, nfft - len(x)))
        f, _, p = signal.spectrogram(x, sr, window="hann", nperseg=nfft, noverlap=max(0, nfft - hop), mode="psd")
        fmax = min(cfg.display_fmax_hz, sr / 2)
        keep = f <= fmax
        db = 10 * np.log10(p[keep] + 1e-20)
        top = float(db.max())
        img = np.clip((db - (top - cfg.spec_dynamic_db)) / cfg.spec_dynamic_db * 255, 0, 255).astype(np.uint8)
        return {"t0": start, "t1": start + len(x) / sr if len(x) else start, "wave_lo": lo, "wave_hi": hi,
                "peak": float(max(np.abs(lo).max(initial=0), np.abs(hi).max(initial=0))),
                "spec": {"rows": int(img.shape[0]), "cols": int(img.shape[1]), "fmax": float(f[keep][-1]),
                         "data": base64.b64encode(img[::-1].tobytes()).decode()}}

    @app.get("/api/audio")
    def audio(t0: float = Query(...), t1: float = Query(...)) -> Response:
        x, _ = read(t0, t1)
        buf = io.BytesIO()
        sf.write(buf, x, sr, format="WAV", subtype="PCM_16")
        return Response(buf.getvalue(), media_type="audio/wav")

    @app.post("/api/label")
    def label(req: LabelReq) -> dict:
        if req.id not in store.items:
            raise HTTPException(404, "없는 항목")
        try:
            it = store.set(req.id, req.label, req.kind)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"item": item_json(it), "counts": store.counts()}

    @app.post("/api/add")
    def add(req: AddReq) -> dict:
        """사람이 찍은 위치 근처 ±refine_ms 의 파형 최고점을 클릭 시각으로."""
        half = cfg.refine_ms / 1000
        x, start = read(req.t - half, req.t + half)
        if len(x) == 0:
            raise HTTPException(400, "녹음 범위 밖")
        j = int(np.argmax(np.abs(x)))
        it = store.add_manual(start + j / sr, float(abs(x[j])))
        return {"item": item_json(it), "counts": store.counts()}

    @app.post("/api/remove")
    def remove(req: IdReq) -> dict:
        if req.id not in store.items:
            raise HTTPException(404, "없는 항목")
        store.remove(req.id)
        return {"counts": store.counts()}

    @app.post("/api/bulk")
    def bulk(req: BulkReq) -> dict:
        if req.label not in LABELS:
            raise HTTPException(400, f"label 은 {LABELS} 중 하나")
        n = store.bulk(req.label, req.min_prob, req.max_prob, req.kind)
        return {"changed": n, "counts": store.counts()}

    @app.post("/api/export")
    def export() -> dict:
        return store.export()

    return app
