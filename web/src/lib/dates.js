export function todayIST() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());
}
export const DEFAULT_NIGHT = import.meta.env.VITE_DEMO_DATE || todayIST();
