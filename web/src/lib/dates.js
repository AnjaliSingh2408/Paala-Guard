export function todayIST() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());
}
// Opens on DEMO_DATE (shared/seed/demo.json) unless VITE_DEMO_DATE is set; never on today.
export const DEFAULT_NIGHT = import.meta.env.VITE_DEMO_DATE || "2026-01-11";
