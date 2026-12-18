// DISPLAY ONLY: explains each rule point from Runs.forecast_summary.
// The source of truth is agent/paalaguard/rules.py; keep these thresholds in sync with it.
export function explainRules(fs) {
  if (!fs) return [];
  const t = fs.min_temp_c, soil = fs.min_soil_temp_c;
  return [
    {
      rule: "Minimum air temperature (2 m)",
      value: `${t} °C`,
      test: "≤ 2 °C: +3, ≤ 4 °C: +2",
      points: t <= 2 ? 3 : t <= 4 ? 2 : 0,
    },
    { rule: "Minimum soil temperature", value: `${soil} °C`, test: "≤ 1 °C", points: soil <= 1 ? 2 : 0 },
    { rule: "Average cloud cover", value: `${fs.avg_cloud_pct} %`, test: "< 20 % (clear sky)", points: fs.avg_cloud_pct < 20 ? 2 : 0 },
    { rule: "Average wind speed (10 m)", value: `${fs.avg_wind_kmh} km/h`, test: "< 7 km/h (calm)", points: fs.avg_wind_kmh < 7 ? 2 : 0 },
    { rule: "Average gap air − dew point", value: `${fs.avg_dew_gap_c} °C`, test: "≤ 2 °C", points: fs.avg_dew_gap_c <= 2 ? 1 : 0 },
  ];
}

export const RISK_COLOURS = { NONE: "#1e8e3e", WATCH: "#e8a200", WARN: "#d93025" };
export const NO_RUN_COLOUR = "#7b8794";
