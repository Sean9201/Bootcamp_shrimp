"""반자동 라벨링 1단계: 지금 모델로 클릭 후보를 미리 찍는다(사람이 확인할 제안).

- 녹음의 샘플레이트·채널이 무엇이든 받는다. 후보 검출·CNN 은 모델을 학습한 샘플레이트로 맞춰(리샘플) 돌리고,
  시각은 원본 녹음 시작 기준 초로 기록한다.
- 긴 녹음(60분, 고샘플레이트)도 통째로 올리지 않고 블록 단위로 읽는다.
- 시각은 파형 |x| 최고점으로 다듬는다(clicks.csv 규칙). CNN 이 없으면 확률 칸은 비운다.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterator
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

from shrimp_ai.config import DetectorConfig, LabelerConfig
from shrimp_ai.detect.candidates import Candidate, StreamingCandidateDetector
from shrimp_ai.detect.cnn import ClickClassifier

PROPOSALS = "proposals.csv"
SESSION = "session.json"
DEFAULT_SR = 48000                    # 모델이 없을 때 후보 검출에 쓰는 샘플레이트


def resampled_blocks(path: Path, sr_out: int, start: int, end: int, channel: int,
                     cfg: LabelerConfig) -> Iterator[np.ndarray]:
    """원본 [start, end) 를 블록씩 읽어 sr_out 으로 바꿔 이어지는 배열 조각으로 내보낸다.

    블록 경계에서 리샘플 잡음이 생기지 않게 양쪽 여유(margin)를 붙여 변환한 뒤 가운데만 쓴다.
    """
    sr_in = sf.info(path).samplerate
    ratio = Fraction(sr_out, sr_in).limit_denominator(1000)
    up, down = ratio.numerator, ratio.denominator
    block = max(down, int(cfg.read_block_sec * sr_in) // down * down)
    margin = 0 if up == down else max(down, int(cfg.resample_margin_sec * sr_in) // down * down)
    with sf.SoundFile(path) as f:
        for s in range(start, end, block):
            e = min(end, s + block)
            a, b = max(0, s - margin), min(f.frames, e + margin)
            f.seek(a)
            x = f.read(b - a, dtype="float32", always_2d=True)[:, channel]
            if up == down:
                yield x[s - a: s - a + (e - s)]
                continue
            y = signal.resample_poly(x, up, down).astype(np.float32)
            lo = (s - a) * up // down
            yield y[lo: lo + (e - s) * up // down]


def _refine(buf: np.ndarray, i: int, half: int) -> tuple[int, float]:
    """buf 의 위치 i 주변 ±half 에서 |x| 최고점 위치와 값."""
    a, b = max(0, i - half), min(len(buf), i + half + 1)
    if b <= a:
        return i, 0.0
    j = a + int(np.argmax(np.abs(buf[a:b])))
    return j, float(abs(buf[j]))


def propose(wav: str | Path, out_dir: str | Path, model: str | Path | None = None, k: float | None = None,
            start_sec: float = 0.0, end_sec: float | None = None, channel: int = 0,
            cfg: LabelerConfig = LabelerConfig(), dcfg: DetectorConfig = DetectorConfig()) -> Path:
    """후보를 찾아 out_dir/proposals.csv(id,time_sec,prob,snr,amp)와 session.json 을 쓴다."""
    wav, out = Path(wav).resolve(), Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    info = sf.info(wav)
    if not 0 <= channel < info.channels:
        raise ValueError(f"채널 {channel} 없음(이 녹음은 {info.channels}채널)")
    clf = ClickClassifier.load(model) if model else None
    sr = clf.spec.sr if clf else DEFAULT_SR
    s0 = int(start_sec * info.samplerate)
    s1 = info.frames if end_sec is None else min(info.frames, int(end_sec * info.samplerate))
    if s1 <= s0:
        raise ValueError("구간이 비었음(start/end 확인)")

    det = StreamingCandidateDetector(sr, dcfg, k)
    half = max(1, int(cfg.refine_ms / 1000 * sr))
    pre = clf.spec.pre if clf else 0
    post = (clf.spec.post if clf else 0) + half
    keep_tail = max(pre + post + half, sr)              # 다음 블록에서 쓸 과거 샘플
    buf, buf_start = np.empty(0, np.float32), 0
    queue: list[Candidate] = []
    rows: list[dict] = []

    def flush_ready(final: bool) -> None:
        nonlocal queue
        end = buf_start + len(buf)
        ready = [c for c in queue if final or c.index + post <= end]
        queue = [c for c in queue if not (final or c.index + post <= end)]
        probs = [None] * len(ready)
        if clf and ready:
            patches, idx = [], []
            for n, c in enumerate(ready):
                p = clf.spec.cut(buf, c.index, buf_start)
                if p is not None:
                    patches.append(p)
                    idx.append(n)
            if patches:
                for n, p in zip(idx, clf.predict_proba(np.stack(patches))):
                    probs[n] = float(p)
        for c, p in zip(ready, probs):
            j, amp = _refine(buf, c.index - buf_start, half)
            rows.append({"time_sec": start_sec + (buf_start + j) / sr, "prob": p, "snr": c.snr, "amp": amp})

    for y in resampled_blocks(wav, sr, s0, s1, channel, cfg):
        queue += det.process(y)
        buf = np.concatenate([buf, y])
        flush_ready(False)
        cut = max(0, len(buf) - keep_tail)
        buf, buf_start = buf[cut:], buf_start + cut
    queue += det.flush()
    flush_ready(True)

    rows.sort(key=lambda r: r["time_sec"])
    with (out / PROPOSALS).open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "time_sec", "prob", "snr", "amp"])
        for n, r in enumerate(rows, 1):
            w.writerow([f"p{n:05d}", f"{r['time_sec']:.6f}", "" if r["prob"] is None else f"{r['prob']:.4f}",
                        f"{r['snr']:.2f}", f"{r['amp']:.6f}"])
    session = {"wav": str(wav), "samplerate": info.samplerate, "channels": info.channels, "channel": channel,
               "start_sec": start_sec, "end_sec": s1 / info.samplerate, "model": str(model) if model else None,
               "threshold": clf.threshold if clf else None, "k": det.k, "detect_sr": sr,
               "n_proposals": len(rows), "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (out / SESSION).write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8")
    return out / PROPOSALS
