import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import VisionHistory, { Together, historyFileURL } from "../pages/VisionHistory.jsx";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const record = { run_id: "11111111-1111-4111-8111-111111111111", video_id: "a".repeat(64), video_name: "sample.mp4", status: "stopped", options: { start: 0, seconds: 6, stride: 3, roi: [.25, .25, .75, .75] }, summary: { shrimp: 50, mean_speed: 48, activity: 120, feed_area: 5600, roi_observed_shrimp_seconds: 48.37 }, files: [{ name: "results.zip" }], progress: { fraction: .3 }, api_version: "1.0", result_version: "2.1", history_version: "1.0", updated_at: "2026-12-10T00:00:00+00:00" };
it("함께 보기는 구간·단위·불확실성을 따로 표시한다", () => {
  render(<MemoryRouter><Together vision={record} audio={{ id: 1, tank_id: "A1", status: "done", fed_at: "2026-01-01", duration_sec: 20, peak_cpm: 44, auc10: 44 }} /></MemoryRouter>);
  expect(screen.getByText(/같은 시점·집단임이 확인되지/)).toBeTruthy();
  expect(screen.getByText(/마지막 관측 프레임/)).toBeTruthy(); expect(screen.getByText("CPM·AUC와 픽셀 면적은 실제 섭취량으로 환산하지 않습니다.", { exact: false })).toBeTruthy();
  expect(screen.getByText(/시작 0 s/)).toBeTruthy();
});
it("저장된 stopped 이력과 누락 결과 오류를 보존한다", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url) => ({ ok: !url.endsWith("results.zip"), json: async () => url.endsWith("results.zip") ? { error: { message: "결과 파일 없음" } } : url.includes("analyses") ? [] : url.includes("history?") ? { items: [record], total: 1 } : record })));
  render(<MemoryRouter><VisionHistory /></MemoryRouter>);
  await waitFor(() => expect(screen.getByText("영상 이력 상세 · 중지")).toBeTruthy());
  fireEvent.click(screen.getByText("results.zip ↓")); await waitFor(() => expect(screen.getByText("결과 파일 없음")).toBeTruthy());
  expect(screen.getByText("영상 이력 상세 · 중지")).toBeTruthy();
});
it("비활성 이력은 명확히 안내한다", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url) => ({ ok: url.includes("analyses"), json: async () => url.includes("analyses") ? [] : { error: { message: "영상 이력 저장이 비활성화되어 있습니다." } } })));
  render(<MemoryRouter><VisionHistory /></MemoryRouter>);
  await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("비활성화"));
});
it("결과 URL에 임의 경로 문자열을 합성하지 않는다", () => {
  expect(historyFileURL(record.run_id, "../x")).toContain("%2F");
});
