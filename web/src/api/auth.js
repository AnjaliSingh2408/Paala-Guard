// Cognito sign-in for the dashboard (user pool from infra/template.yaml).
// No self sign-up: the pool is admin-only, accounts are created with `aws cognito-idp admin-create-user`.
// The pool client id is public by design (no client secret). Never put secrets in VITE_ variables.
// Tokens live in sessionStorage: closing the tab signs you out.

const REGION = import.meta.env.VITE_COGNITO_REGION || "us-east-1";
export const CLIENT_ID = import.meta.env.VITE_COGNITO_CLIENT_ID || "";
const ENDPOINT = `https://cognito-idp.${REGION}.amazonaws.com/`;
const KEY = "paalaguard.session";

const listeners = new Set();
export function onAuthChange(fn) { listeners.add(fn); return () => listeners.delete(fn); }
const notify = () => listeners.forEach((fn) => fn(getSession()));

function load() {
  try { return JSON.parse(sessionStorage.getItem(KEY)) || null; } catch { return null; }
}
function save(s) {
  try { s ? sessionStorage.setItem(KEY, JSON.stringify(s)) : sessionStorage.removeItem(KEY); } catch { /* storage blocked */ }
  notify();
}

export function getSession() {
  const s = load();
  return s ? { email: s.email } : null;
}

async function cognito(action, body) {
  const res = await fetch(ENDPOINT, {
    method: "POST",
    headers: {
      "Content-Type": "application/x-amz-json-1.1",
      "X-Amz-Target": `AWSCognitoIdentityProviderService.${action}`,
    },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(friendly(data.__type, data.message));
    err.code = (data.__type || "").split("#").pop();
    throw err;
  }
  return data;
}

function friendly(type = "", message = "") {
  const code = type.split("#").pop();
  if (code === "NotAuthorizedException") return message.includes("expired") ? "Session expired. Sign in again." : "Wrong email or password.";
  if (code === "UserNotFoundException") return "Wrong email or password.";
  if (code === "InvalidPasswordException") return message || "Password does not meet the rules.";
  if (code === "PasswordResetRequiredException") return "Password reset required. Ask the admin to reset it.";
  if (code === "TooManyRequestsException" || code === "LimitExceededException") return "Too many attempts. Wait a minute and try again.";
  return message || "Sign-in failed.";
}

function expiresAt(idToken) {
  try { return JSON.parse(atob(idToken.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))).exp * 1000; }
  catch { return 0; }
}

function store(email, result, refreshToken) {
  save({
    email,
    idToken: result.IdToken,
    refreshToken: result.RefreshToken || refreshToken,
    exp: expiresAt(result.IdToken),
  });
}

// Returns {done: true} or {newPasswordRequired: true, session} (first sign-in of an admin-created user).
export async function signIn(email, password) {
  if (!CLIENT_ID) throw new Error("VITE_COGNITO_CLIENT_ID is not set.");
  const out = await cognito("InitiateAuth", {
    AuthFlow: "USER_PASSWORD_AUTH",
    ClientId: CLIENT_ID,
    AuthParameters: { USERNAME: email, PASSWORD: password },
  });
  if (out.ChallengeName === "NEW_PASSWORD_REQUIRED") return { newPasswordRequired: true, session: out.Session };
  if (!out.AuthenticationResult) throw new Error(`Unsupported sign-in step: ${out.ChallengeName}`);
  store(email, out.AuthenticationResult);
  return { done: true };
}

export async function setNewPassword(email, newPassword, session) {
  const out = await cognito("RespondToAuthChallenge", {
    ChallengeName: "NEW_PASSWORD_REQUIRED",
    ClientId: CLIENT_ID,
    Session: session,
    ChallengeResponses: { USERNAME: email, NEW_PASSWORD: newPassword },
  });
  if (!out.AuthenticationResult) throw new Error(`Unsupported sign-in step: ${out.ChallengeName}`);
  store(email, out.AuthenticationResult);
}

export function signOut() { save(null); }

// ID token for "Authorization: Bearer" (docs/contracts.md §3.0). Refreshes when under 2 minutes left.
export async function getToken() {
  const s = load();
  if (!s) return null;
  if (s.exp - Date.now() > 120_000) return s.idToken;
  try {
    const out = await cognito("InitiateAuth", {
      AuthFlow: "REFRESH_TOKEN_AUTH",
      ClientId: CLIENT_ID,
      AuthParameters: { REFRESH_TOKEN: s.refreshToken },
    });
    store(s.email, out.AuthenticationResult, s.refreshToken);
    return out.AuthenticationResult.IdToken;
  } catch {
    signOut();
    return null;
  }
}
