export default function RiskBadge({ risk, big = false }) {
  const value = risk || "NO RUN";
  const cls = `badge ${risk ? `badge-${risk.toLowerCase()}` : "badge-none-run"}${big ? " badge-big" : ""}`;
  return <span className={cls}>{value}</span>;
}
