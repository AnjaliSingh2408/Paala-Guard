import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getFarms, USE_MOCKS } from "../api/client.js";
import RiskBadge from "../components/RiskBadge.jsx";

export default function Dashboard() {
  const [date, setDate] = useState(USE_MOCKS ? "DEMO_DATE" : "");
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    setError(null);
    getFarms(date).then(setData).catch((e) => setError(e.message));
  }, [date]);

  return (
    <section>
      <h1>Dashboard</h1>
      <label className="date-row">
        Night date{" "}
        <input value={date} onChange={(e) => setDate(e.target.value)} placeholder="YYYY-MM-DD" />
      </label>

      {error && <p className="error">Could not load farms: {error}</p>}
      {!data && !error && <p>Loading…</p>}

      {data && (
        <div className="grid">
          <table>
            <thead>
              <tr><th>Farmer</th><th>District</th><th>Crop</th><th>Risk</th><th>Score</th></tr>
            </thead>
            <tbody>
              {data.farms.map((f) => (
                <tr key={f.farm_id}>
                  <td><Link to={`/farms/${f.farm_id}`}>{f.name || f.farm_id}</Link></td>
                  <td>{f.district}</td>
                  <td>{f.crop}</td>
                  <td><RiskBadge risk={f.risk} /></td>
                  <td>{f.rule_score ?? "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="placeholder map">Map placeholder (Amazon Location / Leaflet)</div>
        </div>
      )}
    </section>
  );
}
