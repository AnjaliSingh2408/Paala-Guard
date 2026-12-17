import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { getFarmRuns } from "../api/client.js";
import RiskBadge from "../components/RiskBadge.jsx";

export default function FarmDetail() {
  const { id } = useParams();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    getFarmRuns(id).then(setData).catch((e) => setError(e.message));
  }, [id]);

  return (
    <section>
      <p><Link to="/">← All farms</Link></p>
      <h1>Farm {id}</h1>
      {error && <p className="error">Could not load runs: {error}</p>}
      {!data && !error && <p>Loading…</p>}
      {data && data.runs.length === 0 && <p>No runs yet.</p>}
      {data &&
        data.runs.map((r) => (
          <article key={r.night_date} className="card">
            <h2>{r.night_date} <RiskBadge risk={r.risk} /></h2>
            <p>Rule points {r.rule_points} → score {r.rule_score}</p>
            <p>Reasons: {r.rule_reasons.join(", ") || "–"}</p>
            <p>Advice: {r.advice_ids.join(", ") || "–"}</p>
            <div className="placeholder">
              <strong>Why panel (placeholder)</strong>
              <p>{r.llm_reasoning || "Rules only (no LLM reasoning)."}</p>
            </div>
          </article>
        ))}
    </section>
  );
}
