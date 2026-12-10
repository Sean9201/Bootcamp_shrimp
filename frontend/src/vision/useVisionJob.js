import { useEffect, useRef, useState } from "react";
import { terminal, visionGet, visionURL } from "./api.js";
import { acceptEvent, emptyJob, snapshot } from "./state.js";

/** 화면 수명과 작업 수명을 분리하고 seq를 기준으로 연결만 복구한다. */
export function useVisionJob(rid) {
  const [job, setJob] = useState(emptyJob);
  const [connection, setConnection] = useState("");
  const generation = useRef(0);
  useEffect(() => {
    const gen = ++generation.current;
    setJob(emptyJob()); setConnection("");
    if (!rid) return;
    let closed = false, source, retry, timer, cursor = 0, finalPolls = 0;
    const abort = new AbortController();
    const current = () => !closed && generation.current === gen;
    const update = (fn) => { if (current()) setJob(fn); };
    function connect() {
      if (!current()) return;
      source = new EventSource(visionURL(`/jobs/${rid}/events?after=${cursor}`));
      source.onopen = () => current() && setConnection("실시간 연결됨");
      source.addEventListener("vision", (e) => {
        if (!current()) return;
        let value; try { value = JSON.parse(e.data); } catch { reconnect(); return; }
        if (value.type === "transport_error") { reconnect(); return; }
        if (value.type === "job_snapshot") { update((s) => snapshot(s, value.job)); source.close(); return; }
        if (Number.isSafeInteger(value.seq) && value.seq > cursor) {
          cursor = value.seq; update((s) => acceptEvent(s, value));
          if (value.type === "done") source.close();
        }
      });
      source.onerror = reconnect;
    }
    function reconnect() {
      source?.close(); clearTimeout(retry);
      if (current()) { setConnection("연결 복구 중 · 분석은 계속됩니다"); retry = setTimeout(connect, 1500); }
    }
    async function poll() {
      try {
        const value = await visionGet(`/jobs/${rid}`, abort.signal);
        if (!current()) return;
        update((s) => snapshot(s, value));
        if (terminal(value.status)) {
          if (cursor >= value.seq) { source?.close(); clearTimeout(retry); }
          setConnection("작업 종료 · 결과 조회");
          if (value.files?.length || ++finalPolls >= 5) return;
        }
      } catch (e) { if (current()) setConnection(e.message + " · 재조회 중"); }
      if (current()) timer = setTimeout(poll, 1000);
    }
    // SSE는 0부터 복구한다. 스냅샷 seq보다 늦게 도착한 중복은 reducer가 제거한다.
    connect(); poll();
    return () => { closed = true; abort.abort(); source?.close(); clearTimeout(timer); clearTimeout(retry); };
  }, [rid]);
  return { job, connection };
}
