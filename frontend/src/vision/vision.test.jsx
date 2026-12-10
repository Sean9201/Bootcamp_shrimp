import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { acceptEvent, emptyJob, snapshot, validROI } from "./state.js";
import { calculate, comparison, csv } from "./feedingMath.js";
import { estimateIntake, intakeCSV } from "./intakeMath.js";
import FeedingCalculators from "./Insights.jsx";
import Vision from "../pages/Vision.jsx";
import { useVisionJob } from "./useVisionJob.js";

afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); sessionStorage.clear(); });
const frame = (seq, seconds = seq) => ({ type: "frame", seq, seconds, shrimp: 49, tracked: 45, mean_speed: 10, image: "not retained" });
describe("영상 순번 및 유한 메모리", () => {
  it("중복·역순·잘못된 이벤트를 버린다", () => {
    const state = acceptEvent(emptyJob(), frame(2));
    expect(acceptEvent(state, frame(2))).toBe(state); expect(acceptEvent(state, frame(1))).toBe(state);
    expect(acceptEvent(state, frame(NaN))).toBe(state); expect(state.latest.image).toBeUndefined();
  });
  it("스냅샷 이후에도 이벤트 복구와 최종 행동 데이터를 보존한다", () => {
    let state = snapshot(emptyJob(), { seq: 8, status: "complete", graph: [{ t: .5, activity: null }] });
    state = acceptEvent(state, frame(2));
    expect(state.status).toBe("complete"); expect(state.counts.length).toBe(1);
    state = acceptEvent(state, { seq: 7, type: "behavior", behavior: { grid: 32, motion_samples: 8 } });
    expect(state.behavior.motion_samples).toBe(8);
    expect(snapshot(state, { seq: 1 })).toBe(state);
  });
  it("최근 300초와 숫자만 보관하며 원본 그래프 값을 재계산하지 않는다", () => {
    let state = emptyJob(); for (let i = 1; i <= 1000; i++) state = acceptEvent(state, frame(i));
    expect(state.counts).toHaveLength(300);
    const graph = Array.from({ length: 500 }, (_, t) => ({ t, speed: 1.234567, activity: null }));
    state = snapshot(state, { seq: 1000, graph });
    expect(state.graph).toHaveLength(300); expect(state.graph[0].speed).toBe(1.234567);
  });
  it("pause·resume·종료 상태를 구분한다", () => {
    let s = acceptEvent(emptyJob(), { seq: 1, type: "paused" }); expect(s.status).toBe("paused");
    s = acceptEvent(s, frame(2)); expect(s.status).toBe("running");
    for (const status of ["complete", "stopped", "partial", "error"]) expect(acceptEvent(s, { seq: 3, type: "done", status }).status).toBe(status);
  });
  it.each([null, [0, 0, 1, 1], [.25, .25, .75, .75]])("유효 ROI %j", (r) => expect(validROI(r)).toBe(true));
  it.each([[0, 0, 0, 1], [-1, 0, 1, 1], [0, 0, 1, 2], [0, NaN, 1, 1], [0, 0, 1]])("잘못된 ROI %j", (r) => expect(validROI(r)).toBe(false));
});
describe("원본 산술 및 CSV 보존", () => {
  it("두 계산 모듈은 실제 SHRIMP_AI 원본과 바이트가 같다", () => {
    for (const name of ["feedingMath.js", "intakeMath.js"]) expect(readFileSync(resolve("src/vision", name))).toEqual(readFileSync(resolve("../../SHRIMP_AI/frontend/src", name)));
  });
  it("생물량·공급량 및 개체 수 시나리오", () => {
    const r = calculate({ count: "100", weight: "5.9", rate: "3", frequency: "2" });
    expect(r).toMatchObject({ biomass: 590, daily: 17.7, meal: 8.85, weekly: 123.89999999999999 });
    expect(comparison(r).map((x) => x.n)).toEqual([50, 100, 200]);
    expect(csv(r, 'a"b', "수동")).toContain('"a""b"'); expect(csv(r, "수동", "수동").charCodeAt(0)).toBe(0xFEFF);
  });
  it("FE 환산과 범위 검증", () => {
    for (let week = 1; week <= 4; week++) { const r = estimateIntake(49, week); expect(r.daily).toBe(49 * (r.gain / (r.fe / 100) / 7)); expect(intakeCSV(r, "수동")).toContain("분모가 공급량이면 공급량 환산값"); }
    expect(estimateIntake("", 1)).toBeNull(); expect(estimateIntake(1.5, 1)).toBeNull(); expect(calculate({ count: 1, weight: 1, rate: 101, frequency: 2 })).toBeNull();
  });
  it("관측값 적용에는 별도 확인이 필요하며 과학적 한계를 표시한다", () => {
    render(<FeedingCalculators observed={52} runId="test-run" />);
    const input = screen.getByLabelText("계산용 마릿수"); expect(input.value).toBe("49");
    fireEvent.click(screen.getByText(/52개를 예시로 적용/)); expect(input.value).toBe("49");
    fireEvent.click(screen.getByText("관측값임을 확인하고 적용")); expect(input.value).toBe("52");
    expect(screen.getAllByText(/FE 분모/).length).toBeGreaterThan(0); expect(screen.getByText(/음향 CPM·AUC/)).toBeTruthy();
  });
});

class Source {
  static instances = [];
  constructor(url) { this.url = url; this.closed = false; Source.instances.push(this); }
  addEventListener(type, fn) { this.listener = fn; }
  close() { this.closed = true; }
  emit(value) { this.listener({ data: JSON.stringify(value) }); }
}
function Probe({ rid }) { const { job } = useVisionJob(rid); return <p data-testid="seq">{job.eventSeq} {job.status}</p>; }
it("작업 변경과 화면 종료 시 이전 연결을 닫고 늦은 이벤트를 무시한다", async () => {
  Source.instances = []; vi.stubGlobal("EventSource", Source);
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: true, json: async () => ({ seq: 0, status: "queued", graph: [] }) })));
  const view = render(<Probe rid="one" />); await waitFor(() => expect(Source.instances.length).toBe(1));
  const old = Source.instances[0]; view.rerender(<Probe rid="two" />);
  expect(old.closed).toBe(true); old.emit(frame(999)); expect(screen.getByTestId("seq").textContent).not.toContain("999");
  view.unmount(); expect(Source.instances[1].closed).toBe(true);
});

it("연결 오류 후 마지막 수신 순번에서 복구하며 작업을 중지하지 않는다", async () => {
  vi.useFakeTimers(); Source.instances = []; vi.stubGlobal("EventSource", Source);
  const fetcher = vi.fn(() => Promise.resolve({ ok: true, json: async () => ({ seq: 0, status: "queued", graph: [] }) }));
  vi.stubGlobal("fetch", fetcher);
  const view = render(<Probe rid="reconnect" />);
  await act(async () => { Source.instances[0].emit(frame(5)); });
  await act(async () => { Source.instances[0].onerror(); await vi.advanceTimersByTimeAsync(1500); });
  expect(Source.instances[0].closed).toBe(true); expect(Source.instances[1].url).toContain("after=5");
  expect(fetcher.mock.calls.every(([, options]) => !options?.method || options.method === "GET")).toBe(true);
  view.unmount();
});

it("워커 부재 상태에서도 음향 독립성을 안내한다", async () => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: true, json: async () => ({ worker_available: false }) })));
  render(<MemoryRouter><Vision /></MemoryRouter>);
  await waitFor(() => expect(screen.getByText(/기존 음향 분석은 독립적으로/)).toBeTruthy());
  expect(screen.getByRole("button", { name: "분석 시작" }).disabled).toBe(true);
});
