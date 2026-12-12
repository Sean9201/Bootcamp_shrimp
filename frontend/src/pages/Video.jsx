import { useEffect, useRef, useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Card, ErrorBox, Metric } from "../components/Bits.jsx";
import { COLOR } from "../theme.js";
import {
  INTAKE_REF, addFrame, binsToSeries, controlVideo, estimateIntake, getPreview, getVideos, newRunId,
  streamVideoAnalysis, uploadVideo, videoFileUrl,
} from "../video.js";

// 영상 분석(YOLO 이동 탐지) — 친구 작업 SHRIMP AI V2.1 화면을 이 디자인으로 옮김. 형식: docs/interfaces.md 4.2절
const STRIDES = [1, 2, 3, 4, 5, 6, 8, 10, 15, 30];
const MIN_ROI = 0.01;                       // 너무 작은 급이 영역(화면 비율)은 다시 고르게
// 오버레이 색(서버가 그린 마스크 색과 같음 — 화면 안 영상 위에서만 쓰는 색)
const OVERLAY = [["새우", "#35E38A"], ["사료", "#35D9F4"], ["미세 입자", "#F1A15C"], ["이동 경로", "#F8E16C"]];
const RESULT_FILES = [["results.zip", "전체 결과 ZIP"], ["frame_metrics.csv", "프레임 CSV"], ["tracking.csv", "추적 CSV"],
  ["occupancy.png", "체류 히트맵"], ["movement.png", "이동 히트맵"], ["trajectories.png", "경로 그림"]];
const STAGE_KO = { decode: "영상 해독", predict: "YOLO", tracking: "추적", mask: "마스크", output: "전송" };

const fmt = (x, d = 0) => (x == null || !Number.isFinite(Number(x)) ? "—"
  : Number(x).toLocaleString("ko-KR", { maximumFractionDigits: d, minimumFractionDigits: d }));
const jpg = (b64) => `data:image/jpeg;base64,${b64}`;
const tick = { fontSize: 11, fill: COLOR.muted };

/** 1초 칸 그래프(최근 300초) */
function SeriesChart({ data, lines, refY, height = 170, unit }) {
  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart data={data} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
        <CartesianGrid stroke={COLOR.grid} vertical={false} />
        <XAxis dataKey="t" type="number" domain={["dataMin", "dataMax"]} tick={tick} axisLine={{ stroke: COLOR.axis }}
               tickLine={false} tickFormatter={(v) => `${Math.round(v)}s`} />
        <YAxis width={48} tick={tick} axisLine={false} tickLine={false} />
        <Tooltip labelFormatter={(t) => `${Math.floor(t)}초`} formatter={(v, n) => [`${fmt(v, 1)} ${unit}`, n]} />
        {refY != null && <ReferenceLine y={refY} stroke={COLOR.mean} strokeDasharray="4 3" />}
        {lines.map((l) => (
          <Line key={l.key} dataKey={l.key} name={l.name} stroke={l.color} strokeWidth={l.width ?? 2}
                strokeDasharray={l.dash} dot={false} isAnimationActive={false} connectNulls={false} />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
}

/** 격자 값(행 우선)을 원본 첫 프레임 위에 색으로 */
function Heatmap({ title, values, grid, unit, original, aspect, note }) {
  const ref = useRef(null);
  const max = Math.max(0, ...(values ?? []));
  useEffect(() => {
    const c = ref.current;
    if (!c || !values) return;
    c.width = grid; c.height = grid;
    const ctx = c.getContext("2d");
    ctx.clearRect(0, 0, grid, grid);
    values.forEach((v, i) => {
      if (v <= 0) return;
      const f = v / max;
      ctx.fillStyle = `rgba(15, 107, 120, ${0.2 + 0.75 * Math.sqrt(f)})`;   // 청록 농도 = 값
      ctx.fillRect(i % grid, Math.floor(i / grid), 1, 1);
    });
  }, [values, grid, max]);
  return (
    <Card title={title} right={<span className="muted small">최대 {fmt(max, 1)} {unit}</span>}>
      <div className="vmap" style={{ aspectRatio: aspect }}>
        {original && <img src={original} alt="" />}
        {values ? <canvas ref={ref} /> : <span className="muted">분석하면 채워집니다</span>}
      </div>
      <p className="muted small">{note}</p>
    </Card>
  );
}

/** 사료 섭취량 시나리오(친구 작업): 마릿수 × 참고 성장 구간 */
function IntakeCard({ observed }) {
  const [count, setCount] = useState("49");
  const [week, setWeek] = useState("1");
  const r = estimateIntake(count, week);
  return (
    <Card title="사료 섭취량 시나리오" right={<span className="muted small">조건부 추정 · 미검증</span>}>
      <div className="vintake">
        <div className="form">
          <label>새우 마릿수<input type="number" min="1" step="1" value={count} onChange={(e) => setCount(e.target.value)} /></label>
          <label>참고 성장 구간
            <select value={week} onChange={(e) => setWeek(e.target.value)}>
              {INTAKE_REF.slice(1).map((x, i) => (
                <option key={x.label} value={i + 1}>{x.label} · {INTAKE_REF[i].weight.toFixed(2)} → {x.weight.toFixed(2)} g</option>
              ))}
            </select>
          </label>
        </div>
        <Metric label="일평균 예상 섭취량" value={fmt(r?.daily, 2)} unit="g/day"
                sub={r ? `7일 ${fmt(r.weekly, 1)} g · 개체당 ${fmt(r.perDay, 3)} g/day` : "마릿수를 정수로 입력하세요"} />
      </div>
      {Number.isInteger(observed) && observed > 0 && (
        <button className="btn small" onClick={() => setCount(String(observed))}>최근 영상 탐지 수 {observed}마리 적용</button>
      )}
      <p className="muted small">
        참고 PPT 17장의 주차별 평균 증체량·사료효율로 환산한 값입니다(일평균 = 마릿수 × 증체량 ÷ 사료효율 ÷ 7).
        사료효율의 분모가 실제 섭취량이라는 가정이 필요하고, 다른 연구 집단의 값이라 이 수조에서 검증하지 않았습니다.
        순간 탐지 수는 실제 생존 마릿수와 다를 수 있습니다.
      </p>
    </Card>
  );
}

export default function Video() {
  const [videos, setVideos] = useState([]);
  const [name, setName] = useState("");
  const [opt, setOpt] = useState({ start: 0, seconds: 60, stride: 3, trails: true, dots: true, save_video: false });
  const [busy, setBusy] = useState(false);          // 분석 또는 업로드 중
  const [ready, setReady] = useState(false);        // 분석 루프가 돌기 시작함(제어 가능)
  const [paused, setPaused] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState(null);
  const [upload, setUpload] = useState(null);
  const [image, setImage] = useState(null);
  const [original, setOriginal] = useState(null);
  const [aspect, setAspect] = useState(16 / 9);
  const [info, setInfo] = useState(null);           // ready 이벤트
  const [latest, setLatest] = useState(null);
  const [series, setSeries] = useState([]);
  const [baseline, setBaseline] = useState(null);
  const [behavior, setBehavior] = useState(null);
  const [done, setDone] = useState(null);
  const [roi, setRoi] = useState(null);
  const [corner, setCorner] = useState(null);
  const [selecting, setSelecting] = useState(false);
  const run = useRef(null);
  const bins = useRef(new Map());
  const base = useRef(null);
  const token = useRef(0);
  const lastErr = useRef(null);

  const refresh = (pick) => getVideos().then((list) => {
    setVideos(list);
    setName((cur) => pick || cur || list[0]?.name || "");
  }).catch((e) => setErr(e.message));
  useEffect(() => { refresh(); }, []);
  // 영상·시작 시각이 바뀌면 이전 미리보기·급이 영역은 버린다
  useEffect(() => { token.current++; setRoi(null); setCorner(null); setSelecting(false); setOriginal(null); setImage(null); }, [name, opt.start]);

  const set = (k, conv = Number) => (e) => setOpt({ ...opt, [k]: e.target.type === "checkbox" ? e.target.checked : conv(e.target.value) });

  async function onUpload(e) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setErr(null); setBusy(true); setUpload(0);
    try {
      const r = await uploadVideo(file, setUpload);
      await refresh(r.name);
    } catch (x) { setErr(x.message); } finally { setBusy(false); setUpload(null); }
  }

  async function loadPreview() {
    const t = ++token.current;
    const p = await getPreview(name, opt.start);
    if (t !== token.current) return null;
    const src = jpg(p.image);
    setOriginal(src); setAspect(p.width / p.height);
    return src;
  }

  async function startRoi() {
    if (busy || !name) return;
    setErr(null);
    try {
      const src = await loadPreview();
      if (!src) return;
      setImage(src); setSelecting(true); setCorner(null); setRoi(null);
      setMsg("급이 영역의 왼쪽 위와 오른쪽 아래를 차례로 누르세요.");
    } catch (x) { setErr(x.message); }
  }

  function pickRoi(e) {
    if (!selecting || busy) return;
    const r = e.currentTarget.getBoundingClientRect();
    const p = [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))];
    if (!corner) { setCorner(p); return; }
    const a = [Math.min(p[0], corner[0]), Math.min(p[1], corner[1]), Math.max(p[0], corner[0]), Math.max(p[1], corner[1])];
    setCorner(null);
    if (a[2] - a[0] < MIN_ROI || a[3] - a[1] < MIN_ROI) { setMsg("영역이 너무 작습니다. 두 점을 다시 고르세요."); return; }
    setRoi(a); setSelecting(false); setMsg("급이 영역을 지정했습니다.");
  }

  function onEvent(m) {
    if (m.type === "status") setMsg(m.message);
    else if (m.type === "ready") { setInfo(m); setAspect(m.width / m.height); setReady(true); setMsg("분석 중…"); }
    else if (m.type === "frame") {
      const { image: img, behavior: b, ...row } = m;
      setImage(jpg(img)); setLatest(row);
      if (m.baseline != null) { base.current = m.baseline; setBaseline(m.baseline); }
      if (b) setBehavior(b);
      addFrame(bins.current, row);
      setSeries(binsToSeries(bins.current, base.current));
    } else if (m.type === "paused") setPaused(true);
    else if (m.type === "behavior") setBehavior(m.behavior);
    else if (m.type === "error") { lastErr.current = m.message; setErr(m.message); }
    else if (m.type === "done") {
      setDone(m);
      setMsg(lastErr.current ? "" : { complete: "분석 완료", partial: "영상이 먼저 끝나 일부만 분석했습니다", stopped: "중지했습니다 · 여기까지 저장" }[m.status] ?? m.status);
    }
  }

  async function analyze() {
    if (!name || busy || selecting) return;
    token.current++;
    setBusy(true); setReady(false); setPaused(false); setErr(null); setMsg("시작하는 중…");
    setImage(null); setLatest(null); setSeries([]); setBaseline(null); setBehavior(null); setInfo(null); setDone(null);
    bins.current = new Map(); base.current = null; lastErr.current = null;
    const id = newRunId();
    run.current = id;
    try {
      if (!original) await loadPreview().catch(() => null);
      await streamVideoAnalysis({ name, run_id: id, ...opt, roi }, onEvent);
    } catch (x) { setErr(x.message); setMsg(""); } finally { setBusy(false); setReady(false); setPaused(false); run.current = null; }
  }

  async function control(action) {
    if (!run.current) return;
    try {
      await controlVideo(run.current, action);
      if (action === "pause") { setPaused(true); setMsg("일시정지"); }
      if (action === "resume") { setPaused(false); setMsg("분석 중…"); }
      if (action === "stop") { setPaused(false); setReady(false); setMsg("멈추고 결과를 저장하는 중…"); }
    } catch (x) { setErr(x.message); }
  }

  const progress = info && latest ? Math.min(1, (latest.seconds + 1 / info.source_fps) / info.target_seconds) : 0;
  const hist = (behavior?.speed_counts ?? []).map((n, i) => ({
    bin: `${behavior.speed_edges[i]}${i === behavior.speed_counts.length - 1 ? "+" : ""}`, n,
  }));
  const files = done?.result_id ? [...RESULT_FILES, ...(done.video_saved ? [["analysis.mp4", "분석 영상 MP4"]] : [])] : [];

  return (
    <div className="page">
      <div className="page-h">
        <div>
          <h1>영상 분석</h1>
          <p>수조 위 카메라 영상에서 YOLO 가 새우·사료를 찾고, 새우를 추적해 이동량·체류 위치·급이 영역 활동을 봅니다.</p>
        </div>
        {info && <span className="chip">실행 장치 {info.device} · 샘플링 {fmt(info.sample_fps, 1)} FPS</span>}
      </div>

      <div className="grid2">
        <Card title="① 영상 고르기" right={<span className="muted small">data_pipeline/data/videos</span>}>
          <div className="samples">
            {videos.map((v) => (
              <label key={v.name} className={`sample ${name === v.name ? "on" : ""}`}>
                <input type="radio" name="video" checked={name === v.name} disabled={busy} onChange={() => setName(v.name)} />
                <b className="ellipsis">{v.name}</b>
                <span className="muted small">{v.size_mb} MB</span>
              </label>
            ))}
            {!videos.length && <p className="muted">영상이 없습니다. 아래에서 올리거나 data_pipeline/data/videos 폴더에 넣으세요.</p>}
          </div>
          <label className="drop vdrop">
            <input type="file" accept="video/*,.mkv,.avi" disabled={busy} onChange={onUpload} />
            {upload !== null ? <span>올리는 중 {(upload * 100).toFixed(0)}%</span> : <span>영상 파일 올리기 (mp4 · avi · mov · mkv)</span>}
          </label>
        </Card>

        <Card title="② 범위와 표시">
          <div className="form">
            <label>시작 (초)<input type="number" min="0" value={opt.start} disabled={busy} onChange={set("start")} /></label>
            <label>길이 (초)<input type="number" min="1" max="7200" value={opt.seconds} disabled={busy} onChange={set("seconds")} /></label>
            <label>프레임 간격
              <select value={opt.stride} disabled={busy} onChange={set("stride")}>
                {STRIDES.map((n) => <option key={n} value={n}>{n === 1 ? "모든 프레임" : `${n}프레임마다 1장`}</option>)}
              </select>
            </label>
            <div className="vchecks">
              <label><input type="checkbox" checked={opt.trails} disabled={busy} onChange={set("trails")} /> 이동 경로</label>
              <label><input type="checkbox" checked={opt.dots} disabled={busy} onChange={set("dots")} /> 미세 입자</label>
              <label><input type="checkbox" checked={opt.save_video} disabled={busy} onChange={set("save_video")} /> 분석 영상 저장</label>
            </div>
          </div>
          <p className="muted small">간격을 늘리면 빨라지지만 빠른 움직임은 덜 잡힙니다. 급이 영역을 지정하면 그 안의 새우 수·체류 시간도 계산합니다.</p>
        </Card>
      </div>

      <ErrorBox message={err} />
      <div className="row between vbar">
        <div className="row gap">
          <button className="btn" disabled={busy || !name} onClick={startRoi}>{roi ? "급이 영역 다시 지정" : "급이 영역 지정"}</button>
          {(roi || selecting) && !busy && (
            <button className="btn ghost" onClick={() => { setRoi(null); setCorner(null); setSelecting(false); setMsg("급이 영역을 해제했습니다."); }}>해제</button>
          )}
          <span className="muted">{msg}{roi && !selecting ? " · 급이 영역 지정됨" : ""}</span>
        </div>
        <div className="row gap">
          <button className="btn" disabled={!ready} onClick={() => control(paused ? "resume" : "pause")}>{paused ? "재개" : "일시정지"}</button>
          <button className="btn" disabled={!ready} onClick={() => control("stop")}>중지</button>
          <button className="btn primary big" disabled={busy || !name || selecting} onClick={analyze}>
            {busy ? "분석 중…" : "③ 분석 시작"}
          </button>
        </div>
      </div>
      {busy && <div className="progress"><div className="progress-fill" style={{ width: `${progress * 100}%` }} /></div>}

      <div className="detail vdetail">
        <Card className="vviewer">
          <div className={`vscreen${selecting ? " selecting" : ""}`} style={{ aspectRatio: aspect }} onClick={pickRoi}>
            {image ? <img src={image} alt="AI 분석 화면" /> : (
              <div className="vempty"><b>영상을 고르고 분석을 시작하세요</b><span className="muted">AI 가 표시한 프레임이 여기에 나옵니다</span></div>
            )}
            {roi && !busy && <div className="vroi" style={{ left: `${roi[0] * 100}%`, top: `${roi[1] * 100}%`, width: `${(roi[2] - roi[0]) * 100}%`, height: `${(roi[3] - roi[1]) * 100}%` }} />}
            {corner && <i className="vcorner" style={{ left: `${corner[0] * 100}%`, top: `${corner[1] * 100}%` }} />}
          </div>
          <div className="legend vlegend">{OVERLAY.map(([n, c]) => <span key={n}><i className="sw" style={{ background: c, height: 10, borderRadius: 5 }} />{n}</span>)}</div>
        </Card>

        <div className="col">
          <div className="metrics two">
            <Metric label="새우 탐지" value={fmt(latest?.shrimp)} unit="마리" sub={latest ? `추적 중 ${latest.tracked}` : null} />
            <Metric label="사료 탐지" value={fmt(latest?.feed)} unit="개" />
            <Metric label="평균 이동 속도" value={fmt(latest?.mean_speed, 1)} unit="px/s" />
            <Metric label="사료 추정 면적" value={fmt(latest?.total_area)} unit="px²" />
            <Metric label="영상 위치" value={fmt(latest?.seconds, 1)} unit="초" sub={info ? `/ ${fmt(info.target_seconds, 0)}초` : null} />
            <Metric label="AI 처리 속도" value={fmt(latest?.processing_fps, 1)} unit="FPS" />
          </div>
          <Card title="상대 활동량" right={<span className="muted small">처음 5초 평균 = 100</span>}>
            <SeriesChart data={series} unit="" refY={100} lines={[{ key: "activity", name: "상대 활동량", color: COLOR.hue, width: 2.5 }]} />
            {baseline == null && <p className="muted small">처음 5초의 이동 속도로 기준값을 계산하는 중입니다.</p>}
          </Card>
          <Card title="사료 추정 면적" right={<span className="muted small">px² · 1초 중앙값</span>}>
            <SeriesChart data={series} unit="px²" lines={[
              { key: "total", name: "전체 후보", color: COLOR.text },
              { key: "feed", name: "YOLO 사료", color: COLOR.hue },
              { key: "dot", name: "미세 입자", color: COLOR.mean, dash: "4 3" },
            ]} />
            <div className="legend">
              <span><i className="sw line" style={{ background: COLOR.text }} />전체 후보</span>
              <span><i className="sw line" />YOLO 사료</span>
              <span><i className="sw dash" />미세 입자</span>
            </div>
          </Card>
        </div>
      </div>

      <Card title="급이 영역 활동">
        {roi ? (
          <>
            <div className="metrics">
              <Metric label="영역 안 추적 수" value={fmt(latest?.roi_count)} unit="마리" />
              <Metric label="영역 안 평균 속도" value={fmt(latest?.roi_mean_speed, 1)} unit="px/s" />
              <Metric label="누적 체류량" value={fmt(latest?.roi_observed_shrimp_seconds, 1)} unit="마리·초" />
              <Metric label="한 번 머문 평균 시간" value={fmt(latest?.roi_mean_tracklet_seconds, 1)} unit="초" />
            </div>
            <SeriesChart data={series} unit="마리" height={140} lines={[{ key: "roi", name: "영역 안 추적 수", color: COLOR.hue }]} />
            <p className="muted small">체류량은 관찰 표본의 근사 합계이며 추적 ID 가 끊기면 체류 구간이 나뉩니다. 영역 안 속도는 연속 두 위치가 모두 영역 안일 때만 계산합니다.</p>
          </>
        ) : <p className="muted">분석 시작 전에 <b>급이 영역 지정</b>으로 사료가 떨어지는 곳의 두 모서리를 고르면 계산합니다.</p>}
      </Card>

      <div className="vgrid">
        <Heatmap title="체류 밀도" values={behavior?.occupancy} grid={behavior?.grid ?? 32} unit="마리·초" original={original} aspect={aspect}
                 note="새우가 오래 머문 곳일수록 진합니다(누적)." />
        <Heatmap title="이동 활동량" values={behavior?.movement} grid={behavior?.grid ?? 32} unit="px" original={original} aspect={aspect}
                 note="많이 움직인 곳일수록 진합니다(누적 이동 거리)." />
        <Card title="누적 이동 경로" right={<span className="muted small">총 {fmt(behavior?.distance_px)} px</span>}>
          <div className="vmap dark" style={{ aspectRatio: aspect }}>
            {behavior?.trajectory ? <img src={`data:image/png;base64,${behavior.trajectory}`} alt="누적 이동 경로" /> : <span className="muted">분석하면 채워집니다</span>}
          </div>
          <p className="muted small">연속으로 추적된 구간만 잇습니다. 개체별 전체 이동 거리가 아닙니다.</p>
        </Card>
        <Card title="이동 속도 분포" right={<span className="muted small">표본 {fmt(behavior?.motion_samples)}</span>}>
          <ResponsiveContainer width="100%" height={200}>
            <BarChart data={hist} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid stroke={COLOR.grid} vertical={false} />
              <XAxis dataKey="bin" tick={tick} axisLine={{ stroke: COLOR.axis }} tickLine={false} />
              <YAxis width={44} tick={tick} axisLine={false} tickLine={false} allowDecimals={false} />
              <Tooltip formatter={(v) => [v, "표본 수"]} labelFormatter={(b) => `${b} px/s 부터`} />
              <Bar dataKey="n" fill={COLOR.hue} isAnimationActive={false} radius={[2, 2, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
          <p className="muted small">가로축은 속도 구간 하한(px/s). 마지막 칸은 500 이상.</p>
        </Card>
      </div>

      {(files.length > 0 || done?.stage_ms) && (
        <Card title="결과 파일" right={done?.stage_ms && Object.keys(done.stage_ms).length > 0 && (
          <span className="muted small">프레임당 {Object.entries(done.stage_ms).map(([k, v]) => `${STAGE_KO[k] ?? k} ${fmt(v, 0)}ms`).join(" · ")}</span>
        )}>
          <div className="row gap vfiles">
            {files.map(([f, label]) => <a key={f} className="btn small" href={videoFileUrl(done.result_id, f)}>{label} ↓</a>)}
          </div>
        </Card>
      )}

      <IntakeCard observed={latest?.shrimp} />

      <p className="note small">
        측정 한계: 이동량은 화면 위 상자 중심점의 2차원 변위(px)이며 실제 거리로 보정하지 않았습니다. 사료 면적은 픽셀 면적으로 잔여 무게나
        섭취량이 아닙니다. 추적 ID 끊김과 오탐의 영향을 받습니다. 그래프는 최근 300초를 1초 단위로 모은 값입니다.
      </p>
    </div>
  );
}
