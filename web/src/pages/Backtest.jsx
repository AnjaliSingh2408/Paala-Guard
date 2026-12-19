import { useEffect, useState } from "react";
import { getBacktest } from "../api/client.js";
import RiskBadge from "../components/RiskBadge.jsx";

// GET /backtest (docs/contracts.md §3.12). The truth is ERA5 reanalysis, NOT field observations:
// the page must always say so next to the numbers.
const OUTCOMES = [
  ["caught", "Caught", "WARN, and the proxy says frost"],
  ["missed", "Missed", "no WARN, but the proxy says frost"],
  ["false_alarms", "False alarms", "WARN, but no frost by the proxy"],
  ["quiet_ok", "Quiet, correct", "no WARN and no frost by the proxy"],
];

export default function Backtest() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    getBacktest().then(setData).catch((e) => setError(e.message));
  }, []);

  if (error) return <section><h1>Backtest</h1><p className="error">Could not load backtest: {error}</p></section>;
  if (!data) return <section><h1>Backtest</h1><p>Loading…</p></section>;
  if (!data.per_night) {
    return (
      <section>
        <h1>Backtest</h1>
        <p>No backtest yet. Run <code>python scripts/run_backtest.py</code> (see docs/contracts.md §3.12).</p>
      </section>
    );
  }

  const crops = Object.keys(data.crops || {});
  const byNight = {};
  for (const row of data.per_night) (byNight[row.night_date] ||= { era5: row.era5_min_c, frost: row.proxy_frost })[row.crop] = row;
  const nights = Object.keys(byNight).sort();

  return (
    <section>
      <h1>Backtest: {data.district}, {data.period.from} to {data.period.to}</h1>
      <p className="warn-box">
        <b>Truth is a {data.truth_label}.</b> {data.truth_source}. A "frost" night here is a cold ERA5 night,
        not frost seen on a farm.
      </p>
      <p className="sub">Prediction: {data.prediction_source}. {data.nights} nights
        {data.skipped_nights?.length ? `, ${data.skipped_nights.length} skipped (missing data)` : ""}.</p>

      <article className="card">
        <h2>Results per crop</h2>
        <table className="rules">
          <thead><tr><th>Crop (sensitivity)</th>{OUTCOMES.map(([k, label, help]) => <th key={k} title={help}>{label}</th>)}</tr></thead>
          <tbody>
            {crops.map((c) => (
              <tr key={c}>
                <td>{c} ({data.crops[c]})</td>
                {OUTCOMES.map(([k]) => <td key={k} className="pts">{data[k]?.[c] ?? "–"}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
        <p className="sub">{OUTCOMES.map(([, label, help]) => `${label}: ${help}`).join(" · ")}.
          With offset 0 a crop with sensitivity 0.3 scores at most 3.0, so it is never WARN.</p>
      </article>

      <article className="card">
        <h2>Night by night</h2>
        <table className="history">
          <thead>
            <tr><th>Night</th><th>ERA5 min (°C, proxy)</th><th>Proxy frost</th>
              {crops.map((c) => <th key={c}>{c}: risk (score)</th>)}</tr>
          </thead>
          <tbody>
            {nights.map((n) => (
              <tr key={n} className={byNight[n].frost ? "selected" : ""}>
                <td>{n}</td>
                <td>{byNight[n].era5}</td>
                <td>{byNight[n].frost ? "Yes" : "No"}</td>
                {crops.map((c) => (
                  <td key={c}>{byNight[n][c] ? <><RiskBadge risk={byNight[n][c].risk} /> {byNight[n][c].score} · {byNight[n][c].outcome.replace("_", " ")}</> : "–"}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </article>
    </section>
  );
}
