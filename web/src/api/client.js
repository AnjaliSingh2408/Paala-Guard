// API client for the dashboard routes in docs/contracts.md §3.10–3.12.
import { getToken, signOut } from "./auth.js";
import farmsMock from "../mocks/farms.json";
import runsMock from "../mocks/runs.json";
import backtestMock from "../mocks/backtest.json";

const BASE_URL = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");
export const USE_MOCKS = import.meta.env.VITE_USE_MOCKS === "true";

async function apiGet(path) {
  const token = await getToken();
  const headers = { Accept: "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;

  const res = await fetch(`${BASE_URL}${path}`, { headers });
  const body = await res.json().catch(() => null);
  if (res.status === 401) {
    signOut();   // token rejected by the JWT authorizer: back to the sign-in page
    throw new Error("Signed out: please sign in again.");
  }
  if (!res.ok) {
    // Error format: {"error": "...", "fallback": true|false}
    throw new Error(body?.error || `HTTP ${res.status}`);
  }
  return body;
}

// GET /farms?date=YYYY-MM-DD -> {night_date, farms: [...]}
export async function getFarms(date) {
  if (USE_MOCKS) return { ...farmsMock, night_date: date || farmsMock.night_date };
  const q = date ? `?date=${encodeURIComponent(date)}` : "";
  return apiGet(`/farms${q}`);
}

// GET /farms/{id}/runs -> {farm_id, runs: [...]}  (newest first)
export async function getFarmRuns(farmId) {
  if (USE_MOCKS) return runsMock[farmId] || { farm_id: farmId, runs: [] };
  return apiGet(`/farms/${encodeURIComponent(farmId)}/runs`);
}

// GET /backtest -> newest backtest file, or {}
export async function getBacktest() {
  if (USE_MOCKS) return backtestMock;
  return apiGet("/backtest");
}
