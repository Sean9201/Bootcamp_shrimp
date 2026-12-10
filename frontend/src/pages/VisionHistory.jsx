import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { API_BASE, request } from "../api.js";
import { Card, ErrorBox, Metric } from "../components/Bits.jsx";
import FeedingCalculators, { fmt } from "../vision/Insights.jsx";
import { statusLabel, visionGet } from "../vision/api.js";
import "../vision/vision.css";

const PAGE = 20;
export const historyFileURL = (rid, name) => `${API_BASE}/api/v1/vision/history/${encodeURIComponent(rid)}/results/${encodeURIComponent(name)}`;

/** 음향·영상은 각각의 시간·구간을 표시하고 수치를 결합하거나 정렬하지 않는다. */
export function Together({ audio, vision }) {
  return <Card title="함께 보기 · 시간 정렬 없음"><p className="vision-notice">선택한 두 결과는 같은 시점·집단임이 확인되지 않았습니다. 상관관계나 자동 급이량을 계산하지 않습니다. CPM·AUC와 픽셀 면적은 실제 섭취량으로 환산하지 않습니다.</p><div className="grid2">
    <div><h4>음향 · 원래 급이 시각 기준</h4>{audio ? <><p>분석 #{audio.id} · 수조 {audio.tank_id} · {audio.status}</p><p>급이 시각 {audio.fed_at || "미확인"}<br />녹음 길이 {fmt(audio.duration_sec)} s · 급이 offset {fmt(audio.feeding_offset_sec)} s</p><div className="vision-metrics"><Metric label="Peak CPM" value={fmt(audio.peak_cpm)} unit="회/min" /><Metric label="AUC10 · 기존 분 단위 CPM 합" value={fmt(audio.auc10)} unit="누적 클릭" /><Metric label="이상 탐지 점수" value={fmt(audio.final_score)} unit={audio.max_grade || "기준 없음"} /></div><Link to={`/analyses/${audio.id}`}>원래 음향 분석 보기 →</Link></> : <p>음향 이력을 선택하세요.</p>}</div>
    <div><h4>영상 · 영상 구간 상대 시간</h4>{vision ? <><p>{vision.video_name || vision.video_id} · {statusLabel(vision.status)}</p><p>시작 {vision.options.start} s + 길이 {vision.options.seconds} s · stride {vision.options.stride}<br />기록 시각 {vision.updated_at} (서버 관찰 UTC, 촬영 시각 아님)</p><div className="vision-metrics">{[["상대 활동량", "activity", "첫 5초=100"], ["이동 속도", "mean_speed", "px/s"], ["사료 픽셀 면적", "feed_area", "px²"], ["ROI 관찰 체류량", "roi_observed_shrimp_seconds", "shrimp·s"]].map(([label, key, unit]) => <Metric key={key} label={label} value={fmt(vision.summary?.[key])} unit={unit} />)}</div><p>영상 지표는 마지막 관측 프레임이며 전체 구간 평균이 아닙니다.</p></> : <p>영상 이력을 선택하세요.</p>}</div>
  </div></Card>;
}

/** 영구 이력은 작업 수명과 분리해 조회하고 누락된 결과도 기록에서 지우지 않는다. */
export default function VisionHistory() {
  const [page, setPage] = useState(null), [offset, setOffset] = useState(0), [rid, setRid] = useState("");
  const [record, setRecord] = useState(null), [error, setError] = useState(""), [refresh, setRefresh] = useState(0);
  const [audios, setAudios] = useState([]), [aid, setAid] = useState(""), [audio, setAudio] = useState(null);
  const [audioError, setAudioError] = useState(""), [legacy, setLegacy] = useState(null), [legacyError, setLegacyError] = useState("");
  const [downloadError, setDownloadError] = useState("");
  useEffect(() => {
    const abort = new AbortController(); setError("");
    visionGet(`/history?offset=${offset}&limit=${PAGE}`, abort.signal).then((p) => { if (!abort.signal.aborted) { setPage(p); setRid((r) => r || p.items[0]?.run_id || ""); } }).catch((e) => { if (!abort.signal.aborted) setError(e.message); });
    return () => abort.abort();
  }, [offset, refresh]);
  useEffect(() => {
    const abort = new AbortController(); let timer; setRecord(null); setDownloadError("");
    async function load() {
      if (!rid) return;
      try { const data = await visionGet(`/history/${rid}`, abort.signal); if (!abort.signal.aborted) { setRecord(data); timer = setTimeout(load, 3000); } }
      catch (e) { if (!abort.signal.aborted) setError(e.message); }
    }
    load(); return () => { abort.abort(); clearTimeout(timer); };
  }, [rid, refresh]);
  useEffect(() => {
    const abort = new AbortController();
    request("/api/v1/analyses?limit=50", { signal: abort.signal }).then((data) => { if (!abort.signal.aborted) setAudios(data); }).catch((e) => { if (!abort.signal.aborted) setAudioError(e.message); });
    return () => abort.abort();
  }, [refresh]);
  useEffect(() => {
    const abort = new AbortController(); setAudio(null); setAudioError("");
    if (aid) request(`/api/v1/analyses/${aid}`, { signal: abort.signal }).then((data) => { if (!abort.signal.aborted) setAudio(data); }).catch((e) => { if (!abort.signal.aborted) setAudioError(e.message); });
    return () => abort.abort();
  }, [aid]);
  async function showLegacy() { setLegacyError(""); try { setLegacy(await visionGet("/legacy-preview")); } catch (e) { setLegacyError(e.message); } }
  async function download(name) {
    setDownloadError("");
    try {
      // Blob에 누적하지 않고 존재 확인 후 브라우저 다운로드로 전달한다.
      const res = await fetch(historyFileURL(rid, name));
      if (!res.ok) { const data = await res.json().catch(() => null); throw Error(data?.error?.message || "결과 파일을 읽을 수 없습니다."); }
      await res.body?.cancel();
      const a = document.createElement("a"); a.href = historyFileURL(rid, name); a.download = name; a.click();
    } catch (e) { setDownloadError(e.message); }
  }
  return <div className="page vision-page"><div className="page-h"><div><div className="eyebrow">HISTORY & INSIGHTS</div><h1>영상 이력 · 통합 인사이트</h1><p>기존 음향 데이터와 분리한 영상 기록 · <Link to="/vision">영상 분석 시작</Link></p></div><button className="btn" onClick={() => setRefresh((n) => n + 1)}>이력 새로고침</button></div>
    <ErrorBox message={error} /><Card title={`영상 이력 · ${page?.total ?? "—"}건`}><p>complete · stopped · partial · error · unknown을 구분합니다. 영상·이미지는 DB에 저장하지 않습니다.</p><div className="form vision-form"><label>영상 분석 선택<select value={rid} onChange={(e) => setRid(e.target.value)}><option value="">선택</option>{page?.items.map((r) => <option key={r.run_id} value={r.run_id}>{r.video_name || r.video_id} · {statusLabel(r.status)} · {r.run_id}</option>)}</select></label><label>함께 볼 음향 분석<select value={aid} onChange={(e) => setAid(e.target.value)}><option value="">선택 안 함</option>{audios.map((a) => <option key={a.id} value={a.id}>#{a.id} · {a.tank_id} · {a.filename} · {a.status}</option>)}</select></label></div>
    <div className="vision-actions"><button className="btn small" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>이전</button><span>{offset + 1}–{Math.min(offset + PAGE, page?.total || 0)}</span><button className="btn small" disabled={!page || offset + PAGE >= page.total} onClick={() => setOffset(offset + PAGE)}>다음</button></div></Card>
    <ErrorBox message={audioError} /><Together audio={audio} vision={record} />
    {record && <Card title={`영상 이력 상세 · ${statusLabel(record.status)}`}><p className="vision-run">{record.run_id}<br />API {record.api_version} · 결과 {record.result_version} · 이력 {record.history_version}</p><p>생성 관찰 {record.created_at}<br />시작 관찰 {record.started_at || "미관찰"}<br />종료 관찰 {record.finished_at || "미관찰"}</p><p>ROI: {record.options.roi?.join(", ") || "미지정"} · 진행 {fmt((record.progress?.fraction || 0) * 100, 1)}%</p><ErrorBox message={record.error?.message || (record.sync_error ? `워커 동기화 지연: ${record.sync_error} · 저장된 상태를 보존합니다.` : "")} /><ErrorBox message={downloadError} /><div className="vision-actions">{record.files.map((f) => <button className="btn" key={f.name} onClick={() => download(f.name)}>{f.name} ↓</button>)}</div><p>파일 누락이나 워커 연결 실패 시에도 이력은 삭제하지 않습니다.</p></Card>}
    <Card title="과거 결과 미리보기 · 읽기 전용"><button className="btn" onClick={showLegacy}>과거 결과 상태 조회</button><ErrorBox message={legacyError} />{legacy && <><p>자동 가져오기 없음 · metadata 미확인은 unknown입니다.</p><table><thead><tr><th>run_id</th><th>상태</th><th>확인</th></tr></thead><tbody>{legacy.items.map((r) => <tr key={r.run_id}><td className="vision-run">{r.run_id}</td><td>{statusLabel(r.status)}</td><td>{r.reason || "metadata 상태"}</td></tr>)}</tbody></table></>}</Card>
    <FeedingCalculators observed={record?.summary?.shrimp} runId={rid} />
  </div>;
}
