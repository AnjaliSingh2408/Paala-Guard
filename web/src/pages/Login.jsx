import { useState } from "react";
import { AUTH_CONFIGURED, setNewPassword, signIn } from "../api/auth.js";

export default function Login() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [challenge, setChallenge] = useState(false);  // first sign-in: choose a new password
  const [newPw, setNewPw] = useState("");
  const [newPw2, setNewPw2] = useState("");
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  async function run(fn) {
    setError(null); setBusy(true);
    try { await fn(); } catch (e) { setError(e.message); } finally { setBusy(false); }
  }

  const submitSignIn = (e) => {
    e.preventDefault();
    run(async () => {
      const r = await signIn(email.trim(), password);
      if (r.newPasswordRequired) { setChallenge(true); setPassword(""); }
    });
  };

  const submitNewPassword = (e) => {
    e.preventDefault();
    if (newPw !== newPw2) { setError("The two passwords do not match."); return; }
    run(() => setNewPassword(newPw));
  };

  return (
    <div className="login-page">
      <form className="card login" onSubmit={challenge ? submitNewPassword : submitSignIn}>
        <h1>Paala Guard</h1>
        <p className="sub">Team dashboard. Accounts are created by the admin; there is no public sign-up.</p>
        {!AUTH_CONFIGURED && (
          <p className="error">Set VITE_USER_POOL_ID and VITE_USER_POOL_CLIENT_ID in web/.env (stack outputs UserPoolId and
            UserPoolClientId), then restart <code>npm run dev</code>.</p>
        )}

        {!challenge ? (
          <>
            <label>Email<input type="email" autoComplete="username" required value={email}
                               onChange={(e) => setEmail(e.target.value)} /></label>
            <label>Password<input type="password" autoComplete="current-password" required value={password}
                                  onChange={(e) => setPassword(e.target.value)} /></label>
            <button type="submit" disabled={busy || !AUTH_CONFIGURED}>{busy ? "Signing in…" : "Sign in"}</button>
          </>
        ) : (
          <>
            <p>First sign-in: choose your own password (at least 12 characters, with upper case, lower case and a number).</p>
            <label>New password<input type="password" autoComplete="new-password" required minLength={12} value={newPw}
                                      onChange={(e) => setNewPw(e.target.value)} /></label>
            <label>Repeat new password<input type="password" autoComplete="new-password" required minLength={12} value={newPw2}
                                             onChange={(e) => setNewPw2(e.target.value)} /></label>
            <button type="submit" disabled={busy}>{busy ? "Saving…" : "Set password and sign in"}</button>
          </>
        )}
        {error && <p className="error" role="alert">{error}</p>}
      </form>
    </div>
  );
}
