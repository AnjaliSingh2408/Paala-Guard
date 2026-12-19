import { useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { getFarmRuns, getFarms } from "../api/client.js";
import RiskBadge from "../components/RiskBadge.jsx";
import { DEFAULT_NIGHT } from "../lib/dates.js";
import { explainRules } from "../lib/rules.js";
import { advice } from "../lib/strings.js";
import { ErrorBox, Loading } from "../components/Status.jsx";

const yesNo = (v) => (v === true ? "Yes" : v === false ? "No" : "–");
const RULES_ONLY = "rules only";

function WhyPanel({ run, farm }) {
  const rules = explainRules(run.forecast_summary, run.rule_reasons || [], run.rule_points);
  const sumPoints = run.rule_points ?? rules.reduce((s, r) => s + (r.points || 0), 0);
  const llmUsed = run.llm_reasoning && !run.llm_reasoning.startsWith(RULES_ONLY);
  return (
    <article className="card why">
      <header className="why-head">
        <h2>Why: night of {run.night_date}</h2>
        <RiskBadge risk={run.risk} big />
      </header>

      <div className="formula" aria-label="Score">
        <span>{run.rule_points ?? "–"} rule points</span><span>×</span>
        <span>{run.sensitivity ?? "–"} sensitivity</span><span>+</span>
        <span>{run.offset ?? 0} farm offset</span><span>=</span>
        <b>{run.rule_score ?? "–"}</b>
      </div>
      <p className="sub">Bands: under 4 NONE · 4 to 6.9 WATCH · 7 or more WARN. The AI check may raise the risk, never lower it.</p>

      <div className="two-col">
        <section>
          <h3>Forecast, 18:00 to 08:00</h3>
          {run.forecast_summary ? (
            <table className="kv"><tbody>
              <tr><th>Min air temperature</th><td>{run.forecast_summary.min_temp_c} °C</td></tr>
              <tr><th>Min soil temperature</th><td>{run.forecast_summary.min_soil_temp_c} °C</td></tr>
              <tr><th>Avg cloud cover</th><td>{run.forecast_summary.avg_cloud_pct} %</td></tr>
              <tr><th>Avg wind</th><td>{run.forecast_summary.avg_wind_kmh} km/h</td></tr>
              <tr><th>Avg air − dew point</th><td>{run.forecast_summary.avg_dew_gap_c} °C</td></tr>
            </tbody></table>
          ) : <p className="warn-box">Weather was unavailable. The fixed fallback message was used.</p>}
        </section>
        <section>
          <h3>Crop and farm</h3>
          <table className="kv"><tbody>
            <tr><th>Crop</th><td>{farm?.crop ?? "–"}</td></tr>
            <tr><th>Stage that night</th><td>{run.crop_stage ?? "–"}</td></tr>
            <tr><th>Sensitivity</th><td>{run.sensitivity ?? "–"}</td></tr>
            <tr><th>Farm offset (learned)</th><td>{run.offset ?? 0}</td></tr>
            <tr><th>Irrigation / livestock</th><td>{yesNo(farm?.irrigation)} / {yesNo(farm?.livestock)}</td></tr>
          </tbody></table>
        </section>
      </div>

      {rules.length > 0 && (
        <section>
          <h3>Rule points</h3>
          <table className="rules">
            <thead><tr><th>Rule</th><th>Tonight</th><th>Condition</th><th>Points</th></tr></thead>
            <tbody>
              {rules.map((r) => (
                <tr key={r.rule} className={r.points ? "hit" : ""}>
                  <td>{r.rule}</td><td>{r.value}</td><td>{r.test}</td><td className="pts">{r.points == null ? "?" : r.points ? `+${r.points}` : "0"}</td>
                </tr>
              ))}
              <tr className="total"><td colSpan={3}>Total</td><td className="pts">{sumPoints}</td></tr>
            </tbody>
          </table>
          <p className="sub">Reasons logged by the agent: {(run.rule_reasons || []).join(", ") || "–"}</p>
        </section>
      )}

      <section>
        <h3>AI check (Amazon Bedrock)</h3>
        <p className={llmUsed ? "llm" : "llm muted"}>{run.llm_reasoning || "–"}</p>
      </section>

      <section>
        <h3>Advice sent</h3>
        {(run.advice_ids || []).length === 0 ? <p className="muted">No advice (no warning that night).</p> : (
          <ul className="advice">
            {run.advice_ids.map((id) => {
              const a = advice(id);
              return (
                <li key={id}>
                  <div className="advice-title">{a.title} <code>{id}</code></div>
                  <div className="hindi">{a.textHi}</div>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section>
        <h3>Message to the farmer</h3>
        {run.message_hi ? <p className="hindi message">{run.message_hi}</p> : <p className="muted">No message.</p>}
        <p className="sub">Sent: {yesNo(run.sent)}{run.sent_at ? ` at ${run.sent_at}` : ""}</p>
        {run.audio_url ? (
          <audio controls preload="none" src={run.audio_url} className="audio">Voice note (OGG/Opus)</audio>
        ) : <p className="muted">No voice note stored for this night.</p>}
      </section>
    </article>
  );
}

export default function FarmDetail() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const date = params.get("date") || DEFAULT_NIGHT;
  const [runs, setRuns] = useState(null);
  const [farm, setFarm] = useState(null);
  const [selected, setSelected] = useState(null);
  const [error, setError] = useState(null);

  const [farmError, setFarmError] = useState(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    setError(null); setFarmError(null); setRuns(null);
    getFarmRuns(id).then((r) => setRuns(r.runs)).catch((e) => setError(e.message));
    getFarms(date).then((d) => setFarm(d.farms.find((f) => f.farm_id === id) || null)).catch((e) => setFarmError(e.message));
  }, [id, date, attempt]);

  const run = useMemo(() => {
    if (!runs?.length) return null;
    return runs.find((r) => r.night_date === (selected || date)) || runs[0];
  }, [runs, selected, date]);

  return (
    <section>
      <p><Link to={`/?date=${date}`}>← All farms</Link></p>
      <h1>{farm?.name || id} <span className="farm-meta">{farm ? `${farm.district} · ${farm.crop}` : ""}</span></h1>
      <ErrorBox title="Could not load this farm's runs" error={error} onRetry={() => setAttempt((a) => a + 1)} />
      <ErrorBox title="Could not load the farm details" error={farmError} onRetry={() => setAttempt((a) => a + 1)} />
      {!runs && !error && <Loading text="Loading runs…" />}
      {runs && runs.length === 0 && <p>No runs yet for this farm.</p>}
      {run && <WhyPanel run={run} farm={farm} />}

      {runs && runs.length > 0 && (
        <article className="card">
          <h2>History</h2>
          <table className="history">
            <thead><tr><th>Night</th><th>Risk</th><th>Score</th><th>Warning sent</th><th>Frost observed</th><th>Action taken</th></tr></thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.night_date} className={r === run ? "selected" : ""} onClick={() => setSelected(r.night_date)}>
                  <td><button className="linklike">{r.night_date}</button></td>
                  <td><RiskBadge risk={r.risk} /></td>
                  <td>{r.rule_score ?? "–"}</td>
                  <td>{yesNo(r.sent)}</td>
                  <td>{yesNo(r.feedback?.frost_observed)}</td>
                  <td>{yesNo(r.feedback?.action_taken)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="sub">Feedback comes from the farmer's answers to the 07:30 question. Tap a row to see that night.</p>
        </article>
      )}
    </section>
  );
}
