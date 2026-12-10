import { useRef } from "react";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Card } from "../components/Bits.jsx";
import { COLOR } from "../theme.js";
import { saveText } from "./api.js";

/** 현재 표시된 SVG와 단위·범례를 함께 내보낸다. */
export function Chart({ title, unit, data, series, reference }) {
  const ref = useRef();
  function download() {
    const svg = ref.current?.querySelector("svg"); if (!svg) return;
    const clone = svg.cloneNode(true); clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    const caption = document.createElementNS("http://www.w3.org/2000/svg", "title");
    caption.textContent = `${title} (${unit}) · ${series.map((s) => s[1]).join(", ")}`; clone.prepend(caption);
    saveText(new XMLSerializer().serializeToString(clone), `${title}.svg`, "image/svg+xml");
  }
  return <Card title={`${title} · ${unit}`} right={<button className="btn small" disabled={!data.length} onClick={download}>SVG ↓</button>}>
    <div ref={ref} className="vision-chart"><ResponsiveContainer width="100%" height={190}>
      <LineChart data={data} margin={{ left: 0, right: 12, top: 10, bottom: 10 }}>
        <CartesianGrid stroke={COLOR.grid} vertical={false} /><XAxis dataKey="t" tick={{ fontSize: 11 }} unit="s" /><YAxis width={56} tick={{ fontSize: 11 }} />
        <Tooltip />{reference !== undefined && <ReferenceLine y={reference} stroke={COLOR.mean} strokeDasharray="4 4" />}
        {series.map(([key, name, color = COLOR.hue]) => <Line key={key} dataKey={key} name={name} stroke={color} dot={false} isAnimationActive={false} connectNulls={false} />)}
      </LineChart>
    </ResponsiveContainer></div>
    <div className="vision-legend">{series.map(([key, name, color = COLOR.hue]) => <span key={key} style={{ color }}>{name}</span>)}</div>
  </Card>;
}

export function Heatmap({ title, values, unit, original }) {
  const max = Math.max(1, ...(values || []));
  return <Card title={`${title} · ${unit}`}><div className="vision-map">
    {original && <img src={original} alt="히트맵 배경 첫 프레임" />}
    <svg viewBox="0 0 32 32" role="img" aria-label={title}>{(values || []).slice(0, 1024).map((v, i) => v > 0 && <rect key={i} x={i % 32} y={Math.floor(i / 32)} width="1" height="1" fill={COLOR.hue} opacity={.15 + .75 * v / max}><title>{v} {unit}</title></rect>)}</svg>
  </div><p className="muted">32×32 원본 좌표 그리드 · 최댓값 {max.toFixed(2)} {unit}</p></Card>;
}

export function SpeedHistogram({ behavior }) {
  const counts = behavior?.speed_counts || [], edges = behavior?.speed_edges || [], max = Math.max(1, ...counts);
  return <Card title="속도 분포 · px/s"><svg viewBox="0 0 360 160" role="img" aria-label="속도 분포">
    {counts.map((n, i) => <g key={i}><rect x={15 + i * 37} y={125 - n / max * 110} width="27" height={n / max * 110} fill={COLOR.hue}><title>{edges[i]}–{edges[i + 1] ?? "∞"} px/s: {n}</title></rect><text x={15 + i * 37} y="145" fontSize="10">{edges[i]}{i === counts.length - 1 ? "+" : ""}</text></g>)}
  </svg><p>연속 추적 변위 표본: {behavior?.motion_samples ?? "—"} · 마지막 구간은 500 이상</p></Card>;
}
