import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { getFarms } from "../api/client.js";
import FarmMap from "../components/FarmMap.jsx";
import RiskBadge from "../components/RiskBadge.jsx";
import { DEFAULT_NIGHT } from "../lib/dates.js";
import { ErrorBox, Loading } from "../components/Status.jsx";

export default function Dashboard() {
  const [params, setParams] = useSearchParams();
  const date = params.get("date") || DEFAULT_NIGHT;
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const navigate = useNavigate();

  useEffect(() => {
    setError(null);
    setData(null);
    getFarms(date).then(setData).catch((e) => setError(e.message));
  }, [date, attempt]);

  const open = useCallback((farmId) => navigate(`/farms/${farmId}?date=${date}`), [navigate, date]);
  const counts = (data?.farms || []).reduce((c, f) => ({ ...c, [f.risk || "NO RUN"]: (c[f.risk || "NO RUN"] || 0) + 1 }), {});

  return (
    <section>
      <div className="toolbar">
        <h1>Frost risk for the night of</h1>
        <input type="date" className="date-input" value={date} aria-label="Night date"
               onChange={(e) => e.target.value && setParams({ date: e.target.value })} />
      </div>
      <p className="sub">The night starts at 18:00 on this date and ends at 08:00 the next morning (IST).</p>

      <ErrorBox title="Could not load farms" error={error} onRetry={() => setAttempt((a) => a + 1)} />
      {!data && !error && <Loading text="Loading farms…" />}
      {data && data.farms.length === 0 && <p>No farms yet. Seed them with <code>python scripts/seed_tables.py</code>.</p>}

      {data && (
        <>
          <div className="counts">
            {["WARN", "WATCH", "NONE", "NO RUN"].map((r) => (
              <div key={r} className="count"><RiskBadge risk={r === "NO RUN" ? null : r} /> <b>{counts[r] || 0}</b></div>
            ))}
          </div>
          <div className="grid">
            <FarmMap farms={data.farms} onSelect={open} />
            <ul className="farm-list">
              {data.farms.map((f) => (
                <li key={f.farm_id}>
                  <Link to={`/farms/${f.farm_id}?date=${date}`} className="farm-card">
                    <div>
                      <div className="farm-name">{f.name || f.farm_id}</div>
                      <div className="farm-meta">{f.district} · {f.crop}{f.irrigation === false ? " · no irrigation" : ""}</div>
                    </div>
                    <div className="farm-risk">
                      <RiskBadge risk={f.risk} />
                      <div className="score">{f.rule_score ?? "–"}</div>
                    </div>
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        </>
      )}
    </section>
  );
}
