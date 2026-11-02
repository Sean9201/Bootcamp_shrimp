import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { POLL_MS, SSE_FALLBACK_MS, useAnalysisStream } from "./stream.js";

/** 아무 이벤트도 보내지 않는 SSE (Cloudflare 임시 터널 흉내) */
class SilentEventSource {
  static last = null;
  constructor(url) { this.url = url; this.closed = false; SilentEventSource.last = this; }
  close() { this.closed = true; }
}

const BATCHES = [
  { events: [{ type: "meta", pre_min: 10, post_min: 30, baseline: null }, { type: "clicks", t: [1, 2] }], next: 2, closed: false },
  { events: [{ type: "minute", minute: 0, cpm: 5 }, { type: "final", metrics: {}, max_grade: "normal" }], next: 4, closed: false },
  { events: [{ type: "done", analysis_id: 7 }], next: 5, closed: true },
];

describe("SSE 가 막힌 경로", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("EventSource", SilentEventSource);
    const calls = [];
    vi.stubGlobal("fetch", vi.fn(async (url) => {
      calls.push(url);
      const after = Number(new URL(url, "http://x").searchParams.get("after"));
      const b = BATCHES.find((x) => x.next > after) ?? { events: [], next: after, closed: true };
      return new Response(JSON.stringify(b), { status: 200 });
    }));
  });
  afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

  it("일정 시간 이벤트가 없으면 묶음 조회로 바꿔 같은 이벤트를 받는다", async () => {
    const { result } = renderHook(() => useAnalysisStream(7));
    expect(SilentEventSource.last.url).toContain("/api/v1/analyses/7/events");
    await act(async () => { await vi.advanceTimersByTimeAsync(SSE_FALLBACK_MS + 10); });
    expect(SilentEventSource.last.closed).toBe(true);
    await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS * 4); });
    expect(fetch.mock.calls.map((c) => c[0])).toEqual([
      "/api/v1/analyses/7/events/batch?after=0",
      "/api/v1/analyses/7/events/batch?after=2",
      "/api/v1/analyses/7/events/batch?after=4",
    ]);
    expect(result.current.status).toBe("done");
    expect(result.current.clicks).toEqual([1, 2]);
    expect(result.current.minutes[0].cpm).toBe(5);
  });
});
