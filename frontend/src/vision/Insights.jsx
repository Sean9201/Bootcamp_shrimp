import { useState } from "react";
import { Card, Metric } from "../components/Bits.jsx";
import { calculate, comparison, csv, reference } from "./feedingMath.js";
import { estimateIntake, intakeCSV } from "./intakeMath.js";
import { saveText } from "./api.js";

export const fmt = (n, d = 2) => Number.isFinite(n) ? n.toLocaleString("ko-KR", { maximumFractionDigits: d }) : "—";

/** 원본 Feeding Insight의 조건부 FE 환산 기능을 동일 함수로 제공한다. */
export function FeedingInsight({ count = "49", week = "1" }) {
  const r = estimateIntake(count, week);
  return <Card title="Feeding Insight · 조건부 환산"><Metric label="집단 일평균 사료 환산량" value={fmt(r?.daily)} unit="g/day" />
    <p>참고 성장 구간 {week}주차 · FE 분모의 출처는 미확인입니다. 실제 섭취량 기준이라고 가정한 산술 시나리오이며 검증된 섭취량이 아닙니다.</p></Card>;
}

/** 미연결이던 상세 섭취·공급량 계산기를 연결하되 탐지 수는 확인 후에만 적용한다. */
export default function FeedingCalculators({ observed, runId }) {
  const [count, setCount] = useState("49"), [week, setWeek] = useState("1");
  const [weight, setWeight] = useState("5.90"), [rate, setRate] = useState("3"), [frequency, setFrequency] = useState("2");
  const [source, setSource] = useState("사용자 입력"), [weightSource, setWeightSource] = useState("사용자 입력");
  const [confirm, setConfirm] = useState(null);
  const intake = estimateIntake(count, week), supply = calculate({ count, weight, rate, frequency });
  const weeks = [1, 2, 3, 4].map((w) => estimateIntake(count, w)).filter(Boolean);
  const scenarios = intake ? [...new Set([Math.max(1, Math.round(intake.n / 2)), intake.n, intake.n * 2])].map((n) => estimateIntake(n, week)).filter(Boolean) : [];
  return <div className="vision-insights">
    <Card title="계산 조건"><div className="form vision-form">
      <label>계산용 마릿수<input type="number" min="1" step="1" value={count} onChange={(e) => { setCount(e.target.value); setSource("사용자 입력"); }} /></label>
      <label>참고 성장 구간<select value={week} onChange={(e) => setWeek(e.target.value)}>{reference.slice(1).map((r, i) => <option key={r.label} value={i + 1}>{r.label} · {reference[i].weight} → {r.weight} g</option>)}</select></label>
    </div><p>마릿수 출처: {source} · 현재 집단의 주령을 뜻하지 않습니다.</p>
    <button className="btn" disabled={!Number.isInteger(observed) || observed < 1} onClick={() => setConfirm(observed)}>최근 영상 탐지 수 {observed ?? "—"}개를 예시로 적용</button>
    {confirm !== null && <div role="alertdialog" aria-label="관측값 적용 확인" className="vision-notice"><p>영상 탐지 {confirm}개는 관측값이며 실제 전체 개체 수가 아닙니다. 계산용 예시로 적용하시겠습니까?</p><button className="btn primary" onClick={() => { setCount(String(confirm)); setSource(`영상 관측값 · ${runId || "현재 작업"} · 사용자 확인`); setConfirm(null); }}>관측값임을 확인하고 적용</button> <button className="btn" onClick={() => setConfirm(null)}>취소</button></div>}
    </Card>
    <FeedingInsight count={count} week={week} />
    <Card title="Intake Insight · 상세 조건부 환산"><div className="vision-metrics">
      <Metric label="집단 일평균 환산량" value={fmt(intake?.daily)} unit="g/day" /><Metric label="집단 7일 환산량" value={fmt(intake?.weekly)} unit="g" />
      <Metric label="개체당 일평균 환산량" value={fmt(intake?.perDay, 3)} unit="g/day" /><Metric label="참고 FE" value={fmt(intake?.fe)} unit="%" />
    </div><p>마릿수 × 평균 증체량 ÷ (FE / 100) ÷ 7. FE 분모가 공급량이면 공급량 환산값입니다. 폐사·환경·밀도 효과는 반영하지 않습니다.</p>
    <button className="btn" disabled={!intake} onClick={() => saveText(intakeCSV(intake, source), "feed_intake_scenario.csv")}>섭취 시나리오 CSV ↓</button>
    <div className="grid2"><div><h4>주차별 비교 · 같은 마릿수</h4><table><thead><tr><th>주차</th><th>일평균 g/day</th><th>7일 g</th></tr></thead><tbody>{weeks.map((r) => <tr key={r.week}><td>{r.week}주차</td><td>{fmt(r.daily)}</td><td>{fmt(r.weekly)}</td></tr>)}</tbody></table></div>
    <div><h4>마릿수별 시나리오</h4><table><thead><tr><th>마릿수</th><th>일평균 g/day</th><th>7일 g</th></tr></thead><tbody>{scenarios.map((r) => <tr key={r.n}><td>{r.n}</td><td>{fmt(r.daily)}</td><td>{fmt(r.weekly)}</td></tr>)}</tbody></table></div></div>
    </Card>
    <Card title="공급량 계산기 · 사용자 설정 산술 시나리오"><div className="form vision-form">
      <label>평균 체중 (g)<input type="number" min="0.001" step="0.01" value={weight} onChange={(e) => { setWeight(e.target.value); setWeightSource("사용자 입력"); }} /></label>
      <label>참고 체중 적용<select value="" onChange={(e) => { setWeight(String(e.target.value)); setWeightSource("참고 연구 평균 체중"); }}><option value="">직접 입력 또는 선택</option>{reference.map((r) => <option key={r.label} value={r.weight}>{r.label} · {r.weight} g</option>)}</select></label>
      <label>사용자 설정 급이율 (%)<input type="number" min="0" max="100" step="0.1" value={rate} onChange={(e) => setRate(e.target.value)} /></label>
      <label>일일 급이 횟수<input type="number" min="1" max="100" step="1" value={frequency} onChange={(e) => setFrequency(e.target.value)} /></label>
    </div><div className="vision-metrics"><Metric label="총생물량" value={fmt(supply?.biomass)} unit="g" /><Metric label="일일 기준 공급량" value={fmt(supply?.daily)} unit="g/day" /><Metric label="1회 균등 공급량" value={fmt(supply?.meal)} unit="g" /><Metric label="7일 고정 조건 공급량" value={fmt(supply?.weekly)} unit="g" /></div>
    {!supply && <p role="alert">유효한 마릿수·체중·급이율·횟수를 입력하세요.</p>}
    <p>체중 출처: {weightSource} · 검증된 최적 급이량이나 자동 급이 판단이 아닙니다.</p>
    <table><thead><tr><th>마릿수</th><th>생물량 g</th><th>일일 g</th><th>1회 g</th></tr></thead><tbody>{comparison(supply).map((r) => <tr key={r.n}><td>{r.n}</td><td>{fmt(r.biomass)}</td><td>{fmt(r.daily)}</td><td>{fmt(r.meal)}</td></tr>)}</tbody></table>
    <button className="btn" disabled={!supply} onClick={() => saveText(csv(supply, weightSource, source), "feed_supply_scenario.csv")}>공급량 시나리오 CSV ↓</button>
    </Card><p className="vision-notice">사료 픽셀 면적은 질량·섭취량이 아닙니다. 음향 CPM·AUC와 영상 지표는 계산기에 사용하지 않습니다. 참고 PPT 17장의 FE 정의와 모델 라이선스는 미확인입니다.</p>
  </div>;
}
