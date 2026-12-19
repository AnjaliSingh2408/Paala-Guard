import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { USE_MOCKS, getFarms, simulateEvening, simulateReply } from "../api/client.js";
import FarmMap from "../components/FarmMap.jsx";
import RiskBadge from "../components/RiskBadge.jsx";
import { DEFAULT_NIGHT } from "../lib/dates.js";
import { ErrorBox, Loading } from "../components/Status.jsx";

// Demo control (docs/contracts.md §3.13–3.14). Calls use the signed-in user's Cognito token.
const POLL_MS = 5000;
const POLL_FOR_MS = 2 * 60 * 1000;
const REPLIES = [
  ["frost_yes", "Frost: yes (हाँ)"],
  ["frost_no", "Frost: no (नहीं)"],
  ["acted_yes", "Acted: yes (हाँ)"],
  ["acted_no", "Acted: no (नहीं)"],
];

const time = (d) => d.toLocaleTimeString("en-IN", { hour12: false, timeZone: "Asia/Kolkata" });

function EveningRunner({ date, setDate, farms, setFarms }) {
  const [run, setRun] = useState(null);       // {startedAt, quiet, polls, done, error}
  const [busy, setBusy] = useState(false);
  const [loadState, setLoadState] = useState({ loading: true, error: null });
  const timer = useRef(null);
  const navigate = useNavigate();

  const stop = useCallback(() => { clearInterval(timer.current); timer.current = null; }, []);
  useEffect(() => stop, [stop]);              // stop polling when leaving the page

  const load = useCallback(async () => {
    const d = await getFarms(date);
    setFarms(d.farms);
    return d.farms;
  }, [date, setFarms]);

  const firstLoad = useCallback(() => {
    setLoadState({ loading: true, error: null });
    load().then(() => setLoadState({ loading: false, error: null }))
      .catch((e) => setLoadState({ loading: false, error: e.message }));
  }, [load]);

  useEffect(() => { stop(); setRun(null); firstLoad(); }, [date, firstLoad, stop]);

  async function start() {
    stop();
    setBusy(true);
    try {
      const res = await simulateEvening(date);            // 202 accepted
      const startedAt = Date.now();
      setRun({ startedAt, quiet: Boolean(res.quiet_hours), polls: 0, done: false, error: null });
      load().catch(() => {});                              // show "waiting…" at once
      timer.current = setInterval(async () => {
        try {
          const list = await load();
          const allDecided = list.length > 0 && list.every((f) => f.risk);
          const timedOut = Date.now() - startedAt >= POLL_FOR_MS;
          setRun((r) => r && { ...r, polls: r.polls + 1, done: allDecided ? "all" : timedOut ? "timeout" : false });
          if (allDecided || timedOut) stop();
        } catch (e) {
          setRun((r) => r && { ...r, error: e.message });
        }
      }, POLL_MS);
    } catch (e) {
      setRun({ error: e.message });
    } finally {
      setBusy(false);
    }
  }

  const decided = farms.filter((f) => f.risk).length;
  const open = useCallback((id) => navigate(`/farms/${id}?date=${date}`), [navigate, date]);

  return (
    <article className="card">
      <h2>1. Evening run</h2>
      <div className="toolbar">
        <label className="field">Night
          <input type="date" className="date-input" value={date} onChange={(e) => e.target.value && setDate(e.target.value)} />
        </label>
        <button className="big-btn" onClick={start} disabled={busy || (run && !run.done && !run.error)}>
          {busy ? "Starting…" : "Run evening for this date"}
        </button>
        {run && !run.done && !run.error && <button className="ghost-btn" onClick={() => { stop(); setRun({ ...run, done: "stopped" }); }}>Stop watching</button>}
      </div>

      {run?.startedAt && (
        <p className="status" role="status">
          Accepted (202) at {time(new Date(run.startedAt))} IST.{" "}
          {!run.done && `Watching for results: check ${run.polls} of ${POLL_FOR_MS / POLL_MS}, every ${POLL_MS / 1000} s. `}
          {run.done === "all" && "All farms decided. "}
          {run.done === "timeout" && "Stopped after 2 minutes. "}
          {run.done === "stopped" && "Stopped. "}
          <b>{decided} of {farms.length} farms decided.</b>
        </p>
      )}
      {run?.quiet && (
        <p className="warn-box">Quiet hours (21:00–07:00 IST): the agent decides and logs each farm, but holds the
          Telegram messages until 07:00.</p>
      )}
      <ErrorBox title="The evening run did not start or could not be watched" error={run?.error} />
      <ErrorBox title="Could not load farms" error={loadState.error} onRetry={firstLoad} />
      {loadState.loading && <Loading text="Loading farms…" />}
      <p className="sub">n8n runs the agent once per farm. A second run of the same night sends nothing new
        (one warning per farm per night). Use <code>scripts/reset_demo.py</code> between rehearsals.</p>

      <div className="grid">
        <FarmMap farms={farms} onSelect={open} />
        <ul className="farm-list">
          {farms.map((f) => (
            <li key={f.farm_id} className="farm-card static">
              <div>
                <div className="farm-name">{f.name || f.farm_id}</div>
                <div className="farm-meta">{f.district} · {f.crop} · offset {f.offset ?? 0}</div>
              </div>
              <div className="farm-risk">
                {f.risk ? <RiskBadge risk={f.risk} /> : <span className="pending">{run?.startedAt && !run.done ? "waiting…" : "no run"}</span>}
                <div className="score">{f.rule_score ?? "–"}{f.sent ? " · sent" : ""}</div>
              </div>
            </li>
          ))}
        </ul>
      </div>
    </article>
  );
}

function ReplyInjector({ date, farms, onOffset }) {
  const [farmId, setFarmId] = useState("");
  const [action, setAction] = useState("frost_yes");
  const [busy, setBusy] = useState(false);
  const [log, setLog] = useState([]);           // newest first
  const [error, setError] = useState(null);

  useEffect(() => { if (!farmId && farms.length) setFarmId(farms[0].farm_id); }, [farms, farmId]);

  async function send(e) {
    e.preventDefault();
    const farm = farms.find((f) => f.farm_id === farmId);
    if (!farm) return;
    setBusy(true); setError(null);
    try {
      const reply = `${action}|${farm.farm_id}|${date}`;    // what a Telegram button tap sends
      const before = farm.offset ?? 0;
      const answer = await simulateReply({ farm_id: farm.farm_id, night_date: date, reply });
      setLog((l) => [{ at: new Date(), farm, action, before, answer }, ...l].slice(0, 6));
      onOffset(farm.farm_id, answer.offset);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="card">
      <h2>2. Farmer reply</h2>
      <form className="toolbar" onSubmit={send}>
        <label className="field">Farm
          <select className="big-select" value={farmId} onChange={(e) => setFarmId(e.target.value)}>
            {farms.map((f) => <option key={f.farm_id} value={f.farm_id}>{f.name || f.farm_id} ({f.district})</option>)}
          </select>
        </label>
        <label className="field">Reply
          <select className="big-select" value={action} onChange={(e) => setAction(e.target.value)}>
            {REPLIES.map(([a, label]) => <option key={a} value={a}>{label}</option>)}
          </select>
        </label>
        <button className="big-btn" disabled={busy || !farmId}>{busy ? "Sending…" : "Send reply"}</button>
      </form>
      <p className="sub">Sent as the button tap <code>{action}|{farmId || "farm"}|{date}</code> for the night of {date}.</p>
      <ErrorBox title="The reply was not delivered to the agent" error={error} />

      {log.map(({ at, farm, action: a, before, answer }, i) => (
        <div key={at.getTime()} className={`answer${i === 0 ? " latest" : ""}`}>
          <div className="answer-head">
            <span>{time(at)} · {farm.name || farm.farm_id} · <code>{a}</code></span>
            <span className="offset">
              Offset {before} → <b>{answer.farm_deleted ? "farm deleted" : answer.offset}</b>
              {!answer.farm_deleted && answer.offset !== before && <span className="changed"> (learned)</span>}
            </span>
          </div>
          {answer.message?.text_hi
            ? <p className="hindi message">{answer.message.text_hi}</p>
            : <p className="muted">The agent sent no message.</p>}
          {answer.message?.buttons?.length > 0 && (
            <div className="fake-buttons">{answer.message.buttons.map((b) => <span key={b.action}>{b.text_hi}</span>)}</div>
          )}
          <p className="sub">{answer.done ? "Conversation finished." : "The agent is waiting for the next answer."}</p>
        </div>
      ))}
    </article>
  );
}

export default function DemoControl() {
  const [date, setDate] = useState(DEFAULT_NIGHT);
  const [farms, setFarms] = useState([]);
  const setOffset = useCallback((id, offset) => {
    setFarms((list) => list.map((f) => (f.farm_id === id && offset != null ? { ...f, offset } : f)));
  }, []);

  return (
    <section>
      <h1>Demo control {USE_MOCKS && <span className="mock-inline">mock data</span>}</h1>
      <EveningRunner date={date} setDate={setDate} farms={farms} setFarms={setFarms} />
      <ReplyInjector date={date} farms={farms} onOffset={setOffset} />
    </section>
  );
}
