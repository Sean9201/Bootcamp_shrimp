import { API_BASE, request } from "../api.js";

const prefix = "/api/v1/vision";
export const visionURL = (path) => `${API_BASE}${prefix}${path}`;
export const visionGet = (path, signal) => request(prefix + path, { signal });
export const visionPost = (path, body, key) => request(prefix + path, {
  method: "POST", headers: { "Content-Type": "application/json", ...(key ? { "Idempotency-Key": key } : {}) },
  body: JSON.stringify(body),
});
export const terminal = (s) => ["complete", "stopped", "partial", "error"].includes(s);
export const statusLabel = (s) => ({ queued: "대기", running: "분석 중", paused: "일시정지", complete: "완료", stopped: "중지", partial: "부분 완료", error: "오류", unknown: "미확인" }[s] || "분석 전");

/** 파일 URL은 공개 API의 고정된 결과 경로로만 구성한다. */
export const resultURL = (rid, name) => visionURL(`/jobs/${encodeURIComponent(rid)}/results/${encodeURIComponent(name)}`);
export function saveText(text, name, type = "text/csv;charset=utf-8") {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a"); a.href = url; a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
