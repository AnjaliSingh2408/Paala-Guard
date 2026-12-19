import { useEffect, useMemo, useState } from "react";
import {
  CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Scatter, Tooltip, XAxis, YAxis,
} from "recharts";
import { getBacktest } from "../api/client.js";
import RiskBadge from "../components/RiskBadge.jsx";
import { ErrorBox, Loading } from "../components/Status.jsx";

// GET /backtest (docs/contracts.md §3.12). The truth is ERA5 reanalysis, NOT field observations:
// the page always says so next to the numbers.
const OUTCOMES = [
  ["caught", "Caught", "WARN, and the proxy says frost"],
  ["missed", "Missed", "no WARN, but the proxy says frost"],
  ["false_alarms", "False alarms", "WARN, but no frost by the proxy"],
  ["quiet_ok", "Quiet, correct", "no WARN and no frost by the proxy"],
];
const WARN_AT = 7;
const C = {   // reference palette (dataviz skill): slot 1 blue, slot 2 orange; neutral inks
  score: "#257de0", frost: "#f47230", warn: "#3e4c59", grid: "#e4e7eb", text: "#52606d", surface: "#ffffff",
};

function NightTooltip({ active, payload }) {
  if (!active || !payload?.length) return null;
  const n = payload[0].payload;
  return (
    <div className="chart-tip">
      <div className="tip-date">{n.night_date}</div>
      <div>Score <b>{n.score}</b> · <RiskBadge risk={n.risk} /></div>
      <div>ERA5 min {n.era5_min_c} °C {n.proxy_frost ? "· proxy frost" : ""}</div>
      <div className="tip-outcome">{n.outcome.replace("_", " ")}</div>
    </div>
  );
}

function FrostDot({ cx, cy }) {
  if (!Number.isFinite(cx) || !Number.isFinite(cy)) return null;   // nights without proxy frost
  return <circle cx={cx} cy={cy} r={7} fill={C.frost} stroke={C.surface} strokeWidth={2} />;
}

export default function Backtest() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [crop, setCrop] = useState(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    setError(null); setData(null);
    getBacktest().then((d) => { setData(d); setCrop(Object.keys(d?.crops || {})[0] || null); })
      .catch((e) => setError(e.message));
  }, [attempt]);

  const rows = useMemo(() => (data?.per_night || []).filter((r) => r.crop === crop)
    .sort((a, b) => a.night_date.localeCompare(b.night_date))
    .map((r) => ({ ...r, frostScore: r.proxy_frost ? r.score : null })), [data, crop]);

  if (error) return <section><h1>Backtest</h1><ErrorBox title="Could not load the backtest" error={error} onRetry={() => setAttempt((a) => a + 1)} /></section>;
  if (!data) return <section><h1>Backtest</h1><Loading text="Loading backtest…" /></section>;
  if (!data.per_night) {
    return (
      <section>
        <h1>Backtest</h1>
        <p>No backtest yet. Run <code>python scripts/run_backtest.py</code> (see docs/contracts.md §3.12).</p>
      </section>
    );
  }

  const crops = Object.keys(data.crops || {});
  const frostNights = rows.filter((r) => r.proxy_frost).length;
  const maxScore = 10 * (data.crops[crop] ?? 1);

  return (
    <section>
      <h1>Backtest: {data.district}, {data.period.from} to {data.period.to}</h1>
      <p className="warn-box truth">
        <b>Truth: {data.truth_label}.</b> {data.truth_source.replace(` (${data.truth_label})`, "")}.
        A "frost" night here is a cold ERA5 night, not frost seen on a farm.
      </p>

      <div className="toolbar">
        <span className="field-label">Crop</span>
        <div className="segmented" role="tablist" aria-label="Crop">
          {crops.map((c) => (
            <button key={c} role="tab" aria-selected={c === crop} className={c === crop ? "on" : ""} onClick={() => setCrop(c)}>
              {c} ({data.crops[c]})
            </button>
          ))}
        </div>
        <span className="sub">{data.nights} nights · {frostNights} proxy-frost nights
          {data.skipped_nights?.length ? ` · ${data.skipped_nights.length} skipped (missing data)` : ""}</span>
      </div>

      <div className="stat-row">
        {OUTCOMES.map(([key, label, help]) => (
          <div key={key} className="stat">
            <div className="stat-value">{data[key]?.[crop] ?? "–"}</div>
            <div className="stat-label">{label}</div>
            <div className="stat-help">{help}</div>
          </div>
        ))}
      </div>
      {maxScore < WARN_AT && (
        <p className="sub">With offset 0, {crop} scores at most {maxScore.toFixed(1)}, below the WARN line, so it is never
          warned: every proxy-frost night counts as missed, by design.</p>
      )}

      <article className="card">
        <h2>Score per night ({crop})</h2>
        <div className="chart-legend" aria-hidden="true">
          <span><i className="key-line" style={{ background: C.score }} /> Rule score</span>
          <span><i className="key-dot" style={{ background: C.frost }} /> Proxy-frost night (ERA5 ≤ 2 °C)</span>
          <span><i className="key-dash" /> WARN at {WARN_AT}</span>
        </div>
        <div className="chart" role="img"
             aria-label={`Rule score per night for ${crop}; ${frostNights} proxy-frost nights marked; WARN line at ${WARN_AT}. Table below.`}>
          <ResponsiveContainer width="100%" height={380}>
            <ComposedChart data={rows} margin={{ top: 16, right: 24, bottom: 8, left: 0 }}>
              <CartesianGrid stroke={C.grid} vertical={false} />
              <XAxis dataKey="night_date" tick={{ fill: C.text, fontSize: 14 }} tickLine={false} axisLine={{ stroke: C.grid }}
                     tickFormatter={(d) => d.slice(5)} minTickGap={24} />
              <YAxis domain={[0, 10]} ticks={[0, 2, 4, 6, 8, 10]} tick={{ fill: C.text, fontSize: 14 }}
                     tickLine={false} axisLine={false} width={40} />
              <Tooltip content={<NightTooltip />} cursor={{ stroke: C.warn, strokeDasharray: "3 3" }} />
              <ReferenceLine y={WARN_AT} stroke={C.warn} strokeWidth={2} strokeDasharray="6 4"
                             label={{ value: `WARN ${WARN_AT}`, position: "insideTopRight", fill: C.warn, fontSize: 14, fontWeight: 700 }} />
              <Line dataKey="score" stroke={C.score} strokeWidth={2} dot={false} activeDot={{ r: 6, stroke: C.surface, strokeWidth: 2 }}
                    isAnimationActive={false} name="Rule score" />
              <Scatter dataKey="frostScore" shape={<FrostDot />} isAnimationActive={false} name="Proxy-frost night" />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      </article>

      <article className="card">
        <details>
        <summary><h2 className="inline">Night by night ({crop}): show all {rows.length} nights</h2></summary>
        <table className="history">
          <thead><tr><th>Night</th><th>ERA5 min (°C, proxy)</th><th>Proxy frost</th><th>Risk</th><th>Score</th><th>Outcome</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.night_date} className={r.proxy_frost ? "selected" : ""}>
                <td>{r.night_date}</td><td>{r.era5_min_c}</td><td>{r.proxy_frost ? "Yes" : "No"}</td>
                <td><RiskBadge risk={r.risk} /></td><td>{r.score}</td><td>{r.outcome.replace("_", " ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
        </details>
        <p className="sub">Prediction: {data.prediction_source}.</p>
      </article>
    </section>
  );
}
