import { describe, expect, it } from "vitest";
import { MAX_BINS, addFrame, binsToSeries, estimateIntake, newRunId } from "./video.js";

const frame = (seconds, o = {}) => ({ seconds, mean_speed: null, valid: 0, feed_area: 0, dot_area: 0, total_area: 0, roi_count: null, ...o });

describe("영상 분석 집계", () => {
  it("1초 칸: 속도는 표본 수 가중 평균, 면적은 중앙값, 상대 활동량은 기준 = 100", () => {
    const bins = new Map();
    addFrame(bins, frame(0.1, { mean_speed: 10, valid: 1, feed_area: 5 }));
    addFrame(bins, frame(0.5, { mean_speed: 40, valid: 3, feed_area: 9 }));
    addFrame(bins, frame(0.9, { feed_area: 7 }));
    const [p] = binsToSeries(bins, 26);
    expect(p.t).toBe(0.5);
    expect(p.speed).toBeCloseTo(32.5);
    expect(p.activity).toBeCloseTo(125);
    expect(p.feed).toBe(7);
    expect(p.roi).toBe(null);
  });
  it("기준이 없으면 활동량은 비우고, 최근 칸만 남긴다", () => {
    const bins = new Map();
    for (let s = 0; s < MAX_BINS + 5; s++) addFrame(bins, frame(s, { mean_speed: 1, valid: 1 }));
    const pts = binsToSeries(bins, null);
    expect(pts).toHaveLength(MAX_BINS);
    expect(pts[0].t).toBe(5.5);
    expect(pts[0].activity).toBe(null);
  });
});

describe("섭취량 시나리오", () => {
  it("1주차 100마리: 100 × 0.95 g ÷ 54.31% ÷ 7", () => {
    const r = estimateIntake("100", "1");
    expect(r.daily).toBeCloseTo((100 * 0.95) / 0.5431 / 7, 6);
  });
  it("잘못된 입력은 null", () => {
    expect(estimateIntake("", 1)).toBe(null);
    expect(estimateIntake("1.5", 1)).toBe(null);
    expect(estimateIntake("10", 5)).toBe(null);
  });
});

it("분석 ID 는 UUID 모양", () => {
  expect(newRunId()).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
});
