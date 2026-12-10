export const MAX_POINTS = 300;
export const emptyJob = () => ({ seq: 0, eventSeq: 0, status: "queued", latest: null, behavior: null, graph: [], counts: [], files: [] });

/** 재전송과 역순 이벤트를 버리고 이미지 없이 최근 300개 초 구간만 보관한다. */
export function acceptEvent(state, event) {
  if (!Number.isSafeInteger(event.seq) || event.seq <= state.eventSeq) return state;
  const fresh = event.seq >= state.seq;
  const next = { ...state, eventSeq: event.seq, seq: Math.max(state.seq, event.seq) };
  if (event.type === "ready" && fresh) { next.ready = event; next.status = "running"; }
  if (event.type === "paused" && fresh) next.status = "paused";
  if (event.type === "frame") {
    const { image, behavior, ...row } = event;
    if (fresh) { next.latest = row; next.status = "running"; }
    if (behavior) next.behavior = behavior;
    const t = Math.floor(row.seconds);
    next.counts = [...state.counts.filter((r) => r.t !== t), { t, shrimp: row.shrimp, tracked: row.tracked }].slice(-MAX_POINTS);
  }
  if (event.type === "behavior") next.behavior = event.behavior;
  if (event.type === "done" && fresh) next.status = event.status;
  if (event.type === "error" && fresh) { next.status = "error"; next.error = event.message || event.code || "영상 분석 오류"; }
  return next;
}

/** 그래프는 워커의 원본 가중 평균·중앙값 집계를 그대로 사용한다. */
export function snapshot(state, job) {
  if ((job.seq ?? 0) < state.seq) return state;
  return { ...state, ...job, seq: Math.max(state.seq, job.seq ?? 0),
    behavior: job.latest?.behavior || state.behavior, graph: (job.graph || []).slice(-MAX_POINTS), counts: state.counts };
}

export function validROI(roi) {
  return roi === null || (Array.isArray(roi) && roi.length === 4 && roi.every((n) => Number.isFinite(n) && n >= 0 && n <= 1) && roi[0] < roi[2] && roi[1] < roi[3]);
}
