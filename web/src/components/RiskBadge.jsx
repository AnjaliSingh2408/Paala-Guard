export default function RiskBadge({ risk }) {
  const value = risk || "NO RUN";
  const cls = risk ? `badge badge-${risk.toLowerCase()}` : "badge badge-none-run";
  return <span className={cls}>{value}</span>;
}
