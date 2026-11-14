"""반자동 라벨링: 후보 제안(샘플레이트·구간·시각 다듬기), 판정 저장, 정답 파일 내보내기, 웹 API."""

import csv

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
from scipy import signal

from conftest import SR, make_clicks
from shrimp_ai.detect.cnn import ClickClassifier, ClickCNN, PatchSpec
from shrimp_ai.labeler.app import create_app
from shrimp_ai.labeler.propose import propose
from shrimp_ai.labeler.store import LabelStore

TIMES = [1.2, 2.5, 3.7, 4.9]


def _wav(tmp_path, sr_out=SR, name="rec.wav"):
    x = make_clicks(TIMES, 6, distractors=[(3.1, 1500)])
    if sr_out != SR:
        x = signal.resample_poly(x, sr_out // 1000, SR // 1000).astype(np.float32)
    path = tmp_path / name
    sf.write(path, x, sr_out)
    return path, x


def _peak_times(x, sr):
    """각 정답 클릭 주변의 실제 파형 최고점 시각."""
    out = []
    for t in TIMES:
        a, b = int((t - 0.002) * sr), int((t + 0.006) * sr)
        out.append((a + int(np.argmax(np.abs(x[a:b])))) / sr)
    return out


def _rows(path):
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _model(tmp_path):
    p = tmp_path / "m.pt"
    ClickClassifier(ClickCNN(), PatchSpec(SR)).save(p)
    return p


def test_propose_finds_clicks_and_refines_to_waveform_peak(tmp_path):
    wav, x = _wav(tmp_path)
    out = propose(wav, tmp_path / "job", model=_model(tmp_path))
    rows = _rows(out)
    times = np.array([float(r["time_sec"]) for r in rows])
    for t in _peak_times(x, SR):
        assert np.min(np.abs(times - t)) < 0.0002          # 파형 최고점으로 다듬어짐
    assert all(0.0 <= float(r["prob"]) <= 1.0 for r in rows)


def test_propose_other_samplerate_and_range(tmp_path):
    """96 kHz 녹음도 모델 샘플레이트로 맞춰 돌리고, 시각은 원본 기준. 구간을 주면 그 안만."""
    wav, _ = _wav(tmp_path, sr_out=96000)
    rows = _rows(propose(wav, tmp_path / "job", model=None, start_sec=2.0, end_sec=5.5))
    times = np.array([float(r["time_sec"]) for r in rows])
    assert times.min() >= 2.0 and times.max() <= 5.5
    for t in [2.5, 3.7, 4.9]:
        assert np.min(np.abs(times - t)) < 0.005
    assert all(r["prob"] == "" for r in rows)              # 모델 없이 후보만


def test_store_bulk_and_export(tmp_path):
    wav, _ = _wav(tmp_path)
    propose(wav, tmp_path / "job", model=None)
    st = LabelStore(tmp_path / "job")
    ids = sorted(st.items)
    for i, p in zip(ids, np.linspace(0, 1, len(ids))):
        st.items[i]["prob"] = float(p)
    n_hi = st.bulk("click", min_prob=0.95)
    n_lo = st.bulk("not_click", max_prob=0.02, kind="bubble")
    assert n_hi >= 1 and n_lo >= 1
    st.set(ids[1], "unsure")
    st.add_manual(5.5, 0.1)
    res = st.export()
    clicks, dis = _rows(tmp_path / "job" / "clicks.csv"), _rows(tmp_path / "job" / "distractors.csv")
    assert res["clicks"] == len(clicks) == n_hi + 1 and len(dis) == n_lo
    assert dis[0]["kind"] == "bubble" and list(clicks[0]) == ["time_sec", "amp"]
    again = LabelStore(tmp_path / "job")                   # 다시 열어도 판정 유지
    assert again.counts() == st.counts()


def test_web_api_flow(tmp_path):
    wav, x = _wav(tmp_path)
    propose(wav, tmp_path / "job", model=None)
    c = TestClient(create_app(tmp_path / "job"))
    s = c.get("/api/state").json()
    assert s["counts"]["total"] == len(s["items"]) >= len(TIMES)
    first = s["items"][0]["id"]
    assert c.post("/api/label", json={"id": first, "label": "click"}).json()["item"]["label"] == "click"
    assert c.post("/api/label", json={"id": first, "label": "wrong"}).status_code == 400
    peak = _peak_times(x, SR)[3]
    added = c.post("/api/add", json={"t": peak + 0.001}).json()["item"]
    assert abs(added["t"] - peak) < 0.0002 and added["source"] == "manual"
    v = c.get("/api/view", params={"t0": 1.15, "t1": 1.25}).json()
    assert len(v["wave_lo"]) == len(v["wave_hi"]) and v["spec"]["rows"] > 10 and v["spec"]["cols"] > 10
    assert c.get("/api/audio", params={"t0": 1.1, "t1": 1.3}).content[:4] == b"RIFF"
    assert c.post("/api/remove", json={"id": added["id"]}).status_code == 200
    assert c.post("/api/export").json()["clicks"] == 1
    assert "클릭 라벨링" in c.get("/").text
