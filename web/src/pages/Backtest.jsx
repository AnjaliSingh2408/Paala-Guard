import { useEffect, useState } from "react";
import { getBacktest } from "../api/client.js";

export default function Backtest() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    getBacktest().then(setData).catch((e) => setError(e.message));
  }, []);

  return (
    <section>
      <h1>Backtest</h1>
      {error && <p className="error">Could not load backtest: {error}</p>}
      {data && (
        <p>
          {data.from} to {data.to}: {data.results.length} results. TP {data.summary.tp}, FP{" "}
          {data.summary.fp}, FN {data.summary.fn}, TN {data.summary.tn}.
        </p>
      )}
      <div className="placeholder">Placeholder: charts and table of backtest results.</div>
    </section>
  );
}
