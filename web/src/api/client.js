// API client for the dashboard routes in docs/contracts.md §3.10–3.14.
// Every call carries the signed-in user's Cognito ID token. No keys live in VITE_ variables.
import { getToken, signOut } from "./auth.js";
import farmsMock from "../mocks/farms.json";
import runsMock from "../mocks/runs.json";
import backtestMock from "../mocks/backtest.json";
import { hi } from "../lib/strings.js";

const BASE_URL = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");
// Mock data only in `npm run dev`: a production build (Amplify) always calls the real API.
export const USE_MOCKS = import.meta.env.DEV && import.meta.env.VITE_USE_MOCKS === "true";

async function request(method, path, body) {
  if (!BASE_URL) throw new Error("VITE_API_BASE_URL is not set (the stack output ApiUrl).");
  const token = await getToken();
  if (!token) {
    await signOut();
    throw new Error("Signed out: please sign in again.");
  }
  const headers = { Accept: "application/json", Authorization: `Bearer ${token}` };
  if (body !== undefined) headers["Content-Type"] = "application/json";

  let res;
  try {
    res = await fetch(`${BASE_URL}${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new Error("Cannot reach the API. Check the network, VITE_API_BASE_URL, and that this site's address is allowed by CORS.");
  }
  const data = await res.json().catch(() => null);
  if (res.status === 401) {
    await signOut();   // token rejected by the JWT authorizer: back to the sign-in page
    throw new Error("Signed out: please sign in again.");
  }
  if (!res.ok) {
    // Our Lambdas: {"error": "...", "fallback": bool}. API Gateway itself: {"message": "..."} (e.g. 503, 504 timeout).
    throw new Error(data?.error || data?.message || `HTTP ${res.status}`);
  }
  return { status: res.status, data };
}

const apiGet = async (path) => (await request("GET", path)).data;

// ---------- mock state (VITE_USE_MOCKS=true): a simulated run fills in farm by farm ----------
const MOCK_STEP_MS = 4000;
const mockRuns = {};      // night_date -> time the mock evening run started
const mockOffsets = {};   // farm_id -> offset after mock replies
const delay = (ms) => new Promise((r) => setTimeout(r, ms));

function mockFarms(date) {
  const started = mockRuns[date];
  return farmsMock.farms.map((f, i) => {
    const farm = { ...f, offset: mockOffsets[f.farm_id] ?? f.offset };
    if (started && Date.now() - started < (i + 1) * MOCK_STEP_MS) return { ...farm, risk: null, rule_score: null, sent: null };
    return farm;
  });
}

function mockMessage(textKeys, buttons = []) {
  return {
    text_hi: textKeys.map((k) => hi(k)).join("\n"),
    button_keys: buttons.map((b) => b.key),
    buttons: buttons.map((b) => ({ ...b, text_hi: hi(b.key) })),
  };
}

function mockReply({ farm_id, night_date, reply }) {
  const action = reply.split("|")[0];
  const farm = farmsMock.farms.find((f) => f.farm_id === farm_id);
  if (!farm) throw new Error(`unknown farm_id ${farm_id}`);
  const before = mockOffsets[farm_id] ?? farm.offset ?? 0;
  const acted = [{ key: "btn_yes", action: "acted_yes" }, { key: "btn_no", action: "acted_no" }];
  let message, done = false, offset = before;
  if (action === "frost_yes" && farm.risk !== "WARN") {        // frost on a WATCH/NONE night: learn
    offset = Math.min(2, before + 1);
    message = mockMessage(["learn_earlier", "q_acted"], acted);
  } else if (action === "frost_yes" || action === "frost_no") {
    message = mockMessage(["q_acted"], acted);
  } else {
    message = mockMessage(["thanks"]);
    done = true;
  }
  mockOffsets[farm_id] = offset;
  return { farm_id, night_date, flow: "morning", done, message, offset, farm_deleted: false };
}

// ---------- routes ----------
// GET /farms?date=YYYY-MM-DD -> {night_date, farms: [...]}
export async function getFarms(date) {
  if (USE_MOCKS) return { night_date: date || farmsMock.night_date, farms: mockFarms(date) };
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

// POST /simulate/evening?date= -> 202 {accepted, night_date, farm_ids, quiet_hours?}
export async function simulateEvening(date, farmIds) {
  if (USE_MOCKS) {
    await delay(300);
    mockRuns[date] = Date.now();
    return { accepted: true, night_date: date, farm_ids: farmIds || null };
  }
  const { status, data } = await request("POST", `/simulate/evening?date=${encodeURIComponent(date)}`,
    farmIds?.length ? { farm_ids: farmIds } : undefined);
  if (status !== 202 || !data?.accepted) throw new Error(`Expected 202 accepted, got HTTP ${status}`);
  return data;
}

// POST /simulate/reply {farm_id, night_date, reply} -> the /agent/resume answer + offset, farm_deleted
export async function simulateReply(body) {
  if (USE_MOCKS) {
    await delay(600);
    return mockReply(body);
  }
  return (await request("POST", "/simulate/reply", body)).data;
}
