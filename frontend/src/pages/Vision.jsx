import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Card, ErrorBox, Metric } from "../components/Bits.jsx";
import { Chart, Heatmap, SpeedHistogram } from "../vision/Charts.jsx";
import FeedingCalculators, { fmt } from "../vision/Insights.jsx";
import { resultURL, statusLabel, terminal, visionGet, visionPost, visionURL } from "../vision/api.js";
import { validROI } from "../vision/state.js";
import { useVisionJob } from "../vision/useVisionJob.js";
import "../vision/vision.css";

const LAST_JOB = "ticktechtok.vision.v1.run";
function savedRun() { try { return sessionStorage.getItem(LAST_JOB) || ""; } catch { return ""; } }

/** 첫 프레임에서만 ROI를 고르고 공개 API를 통해 독립 작업을 관찰한다. */
export default function Vision() {
  const [health, setHealth] = useState(null), [videos, setVideos] = useState([]), [video, setVideo] = useState("");
  const [start, setStart] = useState("0"), [seconds, setSeconds] = useState("60"), [stride, setStride] = useState("3");
  const [trails, setTrails] = useState(true), [dots, setDots] = useState(true), [mp4, setMp4] = useState(false);
  const [rid, setRid] = useState(savedRun), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const [original, setOriginal] = useState(""), [roi, setROI] = useState(null), [corner, setCorner] = useState(null), [selecting, setSelecting] = useState(false);
  const [info, setInfo] = useState(null), [frameBusy, setFrameBusy] = useState(false);
  const previewGeneration = useRef(0), previewAbort = useRef();
  const pendingStart = useRef(null);
  const { job, connection } = useVisionJob(rid);
  const active = Boolean(rid && !terminal(job.status));
  useEffect(() => {
    const abort = new AbortController();
    function healthPoll() { visionGet("/health", abort.signal).then(setHealth).catch(() => { if (!abort.signal.aborted) setHealth({ worker_available: false }); }); }
    healthPoll(); const timer = setInterval(healthPoll, 5000);
    return () => { abort.abort(); clearInterval(timer); };
  }, []);
  useEffect(() => {
    if (!health?.worker_available) return;
    const abort = new AbortController();
    // 목록 페이지를 모두 가져오되 API가 허용하는 한 번의 크기는 지킨다.
    (async () => {
      const items = []; let offset = 0;
      do { const page = await visionGet(`/videos?offset=${offset}&limit=200`, abort.signal); items.push(...page.items); offset += page.items.length; if (!page.items.length || offset >= page.total) break; } while (!abort.signal.aborted);
      if (!abort.signal.aborted) { setVideos(items); setVideo((old) => items.some((v) => v.video_id === old) ? old : items[0]?.video_id || ""); }
    })().catch((e) => { if (!abort.signal.aborted) setError(e.message); });
    return () => abort.abort();
  }, [health?.worker_available]);
  useEffect(() => {
    previewGeneration.current++; previewAbort.current?.abort(); setFrameBusy(false); setOriginal(""); setInfo(null); setROI(null); setCorner(null); setSelecting(false);
    return () => { previewGeneration.current++; previewAbort.current?.abort(); };
  }, [video, start]);
  useEffect(() => () => { previewAbort.current?.abort(); }, []);
  // 이 Blob 하나만 유지한다. 새 프레임과 페이지 종료 시 이전 URL을 회수한다.
  useEffect(() => () => { if (original) URL.revokeObjectURL(original); }, [original]);
  async function firstFrame() {
    previewAbort.current?.abort(); const abort = new AbortController(); previewAbort.current = abort;
    const gen = ++previewGeneration.current; setError(""); setFrameBusy(true);
    try {
      if (!Number.isFinite(Number(start)) || Number(start) < 0) throw Error("시작 시간은 0 이상의 초여야 합니다.");
      const res = await fetch(visionURL(`/videos/${video}/first-frame?start=${Number(start)}`), { signal: abort.signal });
      if (!res.ok) throw Error((await res.json().catch(() => null))?.error?.message || "첫 프레임을 읽을 수 없습니다.");
      const blob = await res.blob();
      if (gen !== previewGeneration.current || abort.signal.aborted) return;
      setOriginal(URL.createObjectURL(blob));
      setInfo({ width: res.headers.get("X-Video-Width"), height: res.headers.get("X-Video-Height"), fps: res.headers.get("X-Source-FPS") });
    } catch (e) { if (!abort.signal.aborted && gen === previewGeneration.current) setError(e.message); }
    finally { if (gen === previewGeneration.current) setFrameBusy(false); }
  }
  function pick(e) {
    if (!selecting || active) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const x = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width)), y = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
    if (!corner) { setCorner([x, y]); return; }
    const value = [Math.min(x, corner[0]), Math.min(y, corner[1]), Math.max(x, corner[0]), Math.max(y, corner[1])];
    if (!validROI(value)) { setError("영역의 폭과 높이는 0보다 커야 합니다."); return; }
    setROI(value); setCorner(null); setSelecting(false); setError("");
  }
  async function begin() {
    setError(""); setBusy(true);
    try {
      const body = { video_id: video, start: Number(start), seconds: Number(seconds), stride: Number(stride), trails, dots, save_video: mp4, roi };
      if (!video || start.trim() === "" || seconds.trim() === "" || !Number.isFinite(body.start) || body.start < 0 || !Number.isFinite(body.seconds) || body.seconds <= 0 || body.seconds > 7200 || !Number.isInteger(body.stride) || body.stride < 1 || body.stride > 30 || !validROI(roi)) throw Error("영상과 분석 옵션·ROI를 확인하세요.");
      const encoded = JSON.stringify(body);
      if (pendingStart.current?.body !== encoded) pendingStart.current = { body: encoded, key: crypto.randomUUID() };
      const value = await visionPost("/jobs", body, pendingStart.current.key);
      setRid(value.run_id); try { sessionStorage.setItem(LAST_JOB, value.run_id); } catch { /* 저장 불가도 분석은 계속된다. */ }
      pendingStart.current = null;
    } catch (e) { setError(e.message + " · 시작 응답이 불명확하면 같은 옵션으로 다시 요청하세요. 멱등 키가 재사용됩니다."); }
    finally { setBusy(false); }
  }
  async function control(action) {
    setBusy(true); setError("");
    try { await visionPost(`/jobs/${rid}/control`, { action }); } catch (e) { setError(e.message); } finally { setBusy(false); }
  }
  const latest = job.latest, behavior = job.behavior, seq = job.seq || 0;
  return <div className="page vision-page">
    <div className="page-h"><div><div className="eyebrow">VISION ANALYSIS</div><h1>영상 분석</h1><p>음향과 독립된 GPU 영상 엔진 · <Link to="/feeding">급이 계산기</Link></p></div>
      <span className="badge">{health?.worker_available ? (health.ready ? "GPU 준비됨" : "워커 연결됨 · 모델/GPU 확인 필요") : "영상 워커 연결 안 됨"}</span></div>
    <ErrorBox message={error || job.error} />
    {!health?.worker_available && <p className="vision-notice">영상 워커를 실행한 뒤 다시 확인하세요. 기존 음향 분석은 독립적으로 사용할 수 있습니다.</p>}
    <Card title="입력 영상 및 분석 설정"><div className="form vision-form">
      <label className="vision-wide">영상 선택<select aria-label="영상 선택" value={video} disabled={active} onChange={(e) => setVideo(e.target.value)}><option value="">영상 선택</option>{videos.map((v) => <option key={v.video_id} value={v.video_id}>{v.name} · {(v.size_bytes / 1024 ** 3).toFixed(2)} GB</option>)}</select></label>
      <label>분석 시작 (초)<input type="number" min="0" value={start} disabled={active} onChange={(e) => setStart(e.target.value)} /></label>
      <label>분석 길이 (초)<input type="number" min="0.1" max="7200" step="0.1" value={seconds} disabled={active} onChange={(e) => setSeconds(e.target.value)} /></label>
      <label>stride<input type="number" min="1" max="30" step="1" value={stride} disabled={active} onChange={(e) => setStride(e.target.value)} /></label>
      <div className="vision-checks">{[["경로 표시", trails, setTrails], ["입자 표시", dots, setDots], ["MP4 저장", mp4, setMp4]].map(([label, value, setter]) => <label key={label}><input type="checkbox" checked={value} disabled={active} onChange={(e) => setter(e.target.checked)} />{label}</label>)}</div>
    </div><div className="vision-actions"><button className="btn" disabled={!video || frameBusy || active} onClick={firstFrame}>{frameBusy ? "프레임 조회 중" : "분석 전 첫 프레임 조회"}</button>
      <button className="btn primary" disabled={!video || active || busy || !health?.ready} onClick={begin}>분석 시작</button>
      <button className="btn" disabled={!active || busy || !job.ready} onClick={() => control(job.status === "paused" ? "resume" : "pause")}>{job.status === "paused" ? "재개" : "일시정지"}</button>
      <button className="btn" disabled={!active || busy} onClick={() => control("stop")}>중지</button>
      {rid && <button className="btn ghost" disabled={active} onClick={() => { setRid(""); try { sessionStorage.removeItem(LAST_JOB); } catch { /* 선택 초기화 */ } }}>새 분석 준비</button>}
    </div><p className="muted">imgsz 1280 · conf 0.25 · max_det 500 · GPU.0. 미리보기는 축소 표시이며 추론·마스크 해상도와 다릅니다. 입자 표시 OFF도 면적 계산은 유지합니다. 업로드는 보류 중입니다.</p></Card>
    <Card title={`작업 상태 · ${statusLabel(job.status)}`}><p className="vision-run">{rid || "시작 전"} · {connection}</p><progress aria-label="영상 분석 진행률" value={job.progress?.fraction || 0} max="1" /><p>{fmt((job.progress?.fraction || 0) * 100, 1)}% · 분석 {job.frames ?? 0} 프레임 · source {fmt(job.ready?.source_fps, 4)} FPS / sample {fmt(job.ready?.sample_fps, 4)} FPS</p></Card>
    <div className="grid2">
      <Card title="분석 전 첫 프레임 · ROI 선택"><div className={`vision-frame ${selecting ? "selecting" : ""}`} onClick={pick} role="group" aria-label="ROI 선택 화면">
        {original ? <img src={original} alt="분석 전 첫 프레임" /> : <p className="vision-placeholder">첫 프레임을 조회하면 ROI를 선택할 수 있습니다.</p>}
        {roi && <div className="vision-roi" style={{ left: `${roi[0] * 100}%`, top: `${roi[1] * 100}%`, width: `${(roi[2] - roi[0]) * 100}%`, height: `${(roi[3] - roi[1]) * 100}%` }} />}
        {corner && <i className="vision-corner" style={{ left: `${corner[0] * 100}%`, top: `${corner[1] * 100}%` }} />}
      </div><div className="vision-actions"><button className="btn small" disabled={!original || active} onClick={() => { setSelecting(true); setCorner(null); }}>ROI 두 모서리 선택</button><button className="btn small" disabled={active} onClick={() => { setROI(null); setCorner(null); setSelecting(false); }}>ROI 해제</button></div>
      <p role="status">{selecting ? (corner ? "두 번째 모서리를 선택하세요." : "첫 번째 모서리를 선택하세요.") : `ROI: ${roi ? roi.map((n) => n.toFixed(4)).join(", ") : "미지정"}`}</p><p className="muted">정규화 xyxy · 원본 {info?.width || "—"}×{info?.height || "—"}</p></Card>
      <Card title="최신 분석 JPEG"><div className="vision-frame">{latest && rid ? <img src={visionURL(`/jobs/${rid}/preview?seq=${seq}`)} alt="최신 분석 JPEG" /> : <p className="vision-placeholder">분석된 프레임이 여기에 표시됩니다.</p>}</div><p className="vision-legend">새우 · 사료 · 미세 입자 · 이동 경로</p></Card>
    </div>
    <div className="vision-metrics">{[["새우 탐지", latest?.shrimp, "개"], ["추적 수", latest?.tracked, "개"], ["사료 탐지", latest?.feed, "개"], ["평균 이동 속도", latest?.mean_speed, "px/s"], ["상대 활동량", latest?.activity, "첫 5초=100"], ["사료 픽셀 면적", latest?.feed_area, "px²"], ["처리 속도", latest?.processing_fps, "FPS"], ["영상 경과", latest?.seconds, "s"]].map(([label, value, unit]) => <Metric key={label} label={label} value={fmt(value)} unit={unit} />)}</div>
    <div className="grid2"><Chart title="탐지 및 추적 수" unit="개 · 각 초의 최신 관측" data={job.counts} series={[["shrimp", "새우 탐지"], ["tracked", "추적", "#6f8d90"]]} /><Chart title="이동 속도" unit="px/s" data={job.graph} series={[["speed", "유효 표본 가중 평균"]]} />
      <Chart title="상대 활동량" unit="첫 5초=100" data={job.graph} series={[["activity", "상대 활동량"]]} reference={100} /><Chart title="사료 픽셀 면적" unit="px²" data={job.graph} series={[["feed", "사료 추정"], ["dot", "미세 입자", "#8a5a00"], ["total", "전체 후보", "#6f8d90"]]} />
    </div><p className="muted">최근 300초만 표시 · 원본 1초 집계(속도: 유효 표본 가중 평균, 면적·ROI 수: 중앙값). 프레임 CSV는 표시와 독립적으로 모든 분석 프레임을 보존합니다.</p>
    <div className="grid2"><Heatmap title="체류 밀도 히트맵" unit="shrimp·s" values={behavior?.occupancy} original={original} /><Heatmap title="이동 활동량 히트맵" unit="px" values={behavior?.movement} original={original} />
      <Card title="누적 이동 경로 PNG"><div className="vision-frame">{behavior && rid ? <img src={visionURL(`/jobs/${rid}/trajectory?seq=${seq}`)} alt="누적 이동 경로" /> : <p className="vision-placeholder">분석 후 표시됩니다.</p>}</div><p>연속 추적 구간만 연결하며 개체별 전체 이동 거리는 아닙니다.</p></Card><SpeedHistogram behavior={behavior} /></div>
    <Card title="ROI 관찰 체류량"><div className="vision-metrics">{[["영역 내 추적 수", latest?.roi_count, "개"], ["영역 내 평균 속도", latest?.roi_mean_speed, "px/s"], ["누적 관찰 체류량", latest?.roi_observed_shrimp_seconds, "shrimp·s"], ["종료된 연속 체류 평균", latest?.roi_mean_tracklet_seconds, "s"]].map(([label, value, unit]) => <Metric key={label} label={label} value={fmt(value)} unit={unit} />)}</div><p>체류량은 관찰 표본의 근사 합계입니다. ID 단절 시 구간이 나뉘며 속도는 두 중심점 모두 ROI 안에 있을 때만 계산합니다.</p></Card>
    <Chart title="ROI 내 추적 수" unit="개" data={job.graph} series={[["roi", "ROI 수 중앙값"]]} />
    <Card title="결과 다운로드"><div className="vision-actions">{job.files?.map((f) => <a className="btn" key={f.name} href={resultURL(rid, f.name)}>{f.name} ↓</a>)}</div>{!job.files?.length && <p>결과 마감 후 CSV·메타데이터·PNG·ZIP 및 선택한 MP4를 조회합니다.</p>}<p>API v1.0 · 결과 v2.1 · {statusLabel(job.status)}</p></Card>
    <p className="vision-notice">탐지 수는 실제 전체 개체 수가 아닙니다. 사료 픽셀 면적은 실제 질량·섭취량이 아닙니다. 활동량은 2차원 중심점 변위이며 오탐·추적 ID 단절의 영향을 받습니다.</p>
    <FeedingCalculators observed={latest?.shrimp} runId={rid} />
  </div>;
}
