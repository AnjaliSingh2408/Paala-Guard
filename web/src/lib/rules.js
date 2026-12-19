// The points shown come from the agent's own result (Runs.rule_points and rule_reasons), not from
// re-applying the thresholds here: forecast_summary is rounded to 0.1, so a value next to a threshold
// (e.g. a minimum of 2.04 C, shown as 2.0) would otherwise look like a different score.
// forecast_summary only supplies the values shown. Rules: agent/paalaguard/rules.py, docs/contracts.md §4.
const FIXED = { soil: 2, cloud: 2, wind: 2, dew: 1 };

export function explainRules(fs, reasons = [], rulePoints = null) {
  if (!fs) return [];
  const has = (pred) => reasons.some(pred);
  const hit = {
    soil: has((r) => r.startsWith("soil ")),
    cloud: has((r) => r === "clear sky"),
    wind: has((r) => r === "calm wind"),
    dew: has((r) => r === "small dew gap"),
    temp: has((r) => r.startsWith("min ")),
  };
  const others = Object.keys(FIXED).reduce((sum, k) => sum + (hit[k] ? FIXED[k] : 0), 0);
  const tempPoints = hit.temp ? (rulePoints != null ? rulePoints - others : null) : 0;   // +3 or +2
  return [
    { rule: "Minimum air temperature (2 m)", value: `${fs.min_temp_c} °C`, test: "≤ 2 °C: +3, ≤ 4 °C: +2", points: tempPoints },
    { rule: "Minimum soil temperature", value: `${fs.min_soil_temp_c} °C`, test: "≤ 1 °C: +2", points: hit.soil ? FIXED.soil : 0 },
    { rule: "Average cloud cover", value: `${fs.avg_cloud_pct} %`, test: "< 20 % (clear sky): +2", points: hit.cloud ? FIXED.cloud : 0 },
    { rule: "Average wind speed (10 m)", value: `${fs.avg_wind_kmh} km/h`, test: "< 7 km/h (calm): +2", points: hit.wind ? FIXED.wind : 0 },
    { rule: "Average gap air − dew point", value: `${fs.avg_dew_gap_c} °C`, test: "≤ 2 °C: +1", points: hit.dew ? FIXED.dew : 0 },
  ];
}

export const RISK_COLOURS = { NONE: "#1e8e3e", WATCH: "#e8a200", WARN: "#d93025" };
export const NO_RUN_COLOUR = "#7b8794";
