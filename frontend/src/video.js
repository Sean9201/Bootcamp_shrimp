// 영상 분석(YOLO 이동 탐지) API·집계. 형식은 docs/interfaces.md 4.2절.
import { API_BASE, request } from "./api.js";

export const getVideos = () => request("/api/v1/video/videos");
export const getPreview = (name, start) =>
  request(`/api/v1/video/preview?${new URLSearchParams({ name, start })}`);
export const controlVideo = (runId, action) => request(`/api/v1/video/analyses/${runId}/${action}`, { method: "POST" });
export const videoFileUrl = (runId, name) => `${API_BASE}/api/v1/video/analyses/${runId}/files/${name}`;

/** 분석 ID(UUID). 오래된 브라우저·http 주소에서 crypto.randomUUID 가 없을 때를 대비 */
export function newRunId() {
  if (globalThis.crypto?.randomUUID) return crypto.randomUUID();
  const h = [...Array(32)].map(() => Math.floor(Math.random() * 16).toString(16));
  h[12] = "4";
  h[16] = ((parseInt(h[16], 16) & 3) | 8).toString(16);
  const s = h.join("");
  return `${s.slice(0, 8)}-${s.slice(8, 12)}-${s.slice(12, 16)}-${s.slice(16, 20)}-${s.slice(20)}`;
}

/** 영상 업로드(진행률 표시를 위해 XHR). onProgress(0..1) */
export function uploadVideo(file, onProgress) {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    fd.append("file", file);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}/api/v1/video/videos`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(e.loaded / e.total);
    xhr.onerror = () => reject(new Error("서버에 연결할 수 없습니다"));
    xhr.onload = () => {
      let body = null;
      try { body = JSON.parse(xhr.responseText); } catch { /* 빈 응답 */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body);
      else reject(new Error(body?.error?.message ?? `업로드 실패 (HTTP ${xhr.status})`));
    };
    xhr.send(fd);
  });
}

/** 분석 시작 → NDJSON 줄마다 onEvent(e). 스트림이 끝나면 resolve */
export async function streamVideoAnalysis(body, onEvent) {
  let res;
  try {
    res = await fetch(`${API_BASE}/api/v1/video/analyses`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
  } catch {
    throw new Error("서버에 연결할 수 없습니다");
  }
  if (!res.ok) {
    const j = await res.json().catch(() => null);
    throw new Error(j?.error?.message ?? `요청 실패 (HTTP ${res.status})`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, i);
      buf = buf.slice(i + 1);
      if (line) onEvent(JSON.parse(line));
    }
  }
}

const median = (a) => {
  if (!a.length) return null;
  const v = [...a].sort((x, y) => x - y);
  const i = Math.floor(v.length / 2);
  return v.length % 2 ? v[i] : (v[i - 1] + v[i]) / 2;
};
export const MAX_BINS = 300;     // 그래프: 최근 300초

/** 프레임 이벤트를 1초 칸에 모은다(bins: Map, 제자리 수정). 속도는 표본 수 가중 평균, 면적은 중앙값 */
export function addFrame(bins, m) {
  const k = Math.floor(m.seconds);
  const b = bins.get(k) ?? { t: k + 0.5, sum: 0, n: 0, feed: [], dot: [], total: [], roi: [] };
  if (m.mean_speed != null) { b.sum += m.mean_speed * m.valid; b.n += m.valid; }
  b.feed.push(m.feed_area); b.dot.push(m.dot_area); b.total.push(m.total_area);
  if (m.roi_count != null) b.roi.push(m.roi_count);
  bins.set(k, b);
  while (bins.size > MAX_BINS) bins.delete(bins.keys().next().value);
}

/** 1초 칸 → 그래프 점. baseline(처음 5초 평균 속도)이 있으면 상대 활동량(=100 기준) */
export function binsToSeries(bins, baseline) {
  return [...bins.values()].map((x) => {
    const speed = x.n ? x.sum / x.n : null;
    return { t: x.t, speed, activity: baseline > 0 && speed != null ? (100 * speed) / baseline : null,
             feed: median(x.feed), dot: median(x.dot), total: median(x.total), roi: median(x.roi) };
  });
}

// 사료 섭취량 시나리오(친구 작업): 참고 PPT 17장의 주차별 평균 체중·사료효율. 검증된 예측이 아니다
export const INTAKE_REF = [
  { label: "초기", weight: 5.9, fe: null },
  { label: "1주차", weight: 6.85, fe: 54.31 },
  { label: "2주차", weight: 8.36, fe: 32.82 },
  { label: "3주차", weight: 9.98, fe: 27.98 },
  { label: "4주차", weight: 11.56, fe: 23.69 },
];
const DAYS_PER_WEEK = 7;
const MAX_COUNT = 1e8;

/** 마릿수 × 주간 증체량 ÷ 사료효율 ÷ 7 = 일평균 환산량(g/day). 입력이 잘못되면 null */
export function estimateIntake(count, week) {
  const n = String(count ?? "").trim() === "" ? NaN : Number(count);
  const j = Number(week);
  if (!Number.isInteger(n) || n < 1 || n > MAX_COUNT || !Number.isInteger(j) || j < 1 || j >= INTAKE_REF.length) return null;
  const before = INTAKE_REF[j - 1], after = INTAKE_REF[j];
  const gain = after.weight - before.weight;
  const perWeek = gain / (after.fe / 100);
  const perDay = perWeek / DAYS_PER_WEEK;
  return { n, week: j, from: before.weight, to: after.weight, gain, fe: after.fe, perDay, daily: n * perDay, weekly: n * perWeek };
}
