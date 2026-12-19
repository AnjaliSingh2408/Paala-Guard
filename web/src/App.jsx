import { useEffect, useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";
import Dashboard from "./pages/Dashboard.jsx";
import FarmDetail from "./pages/FarmDetail.jsx";
import DemoControl from "./pages/DemoControl.jsx";
import Backtest from "./pages/Backtest.jsx";
import Login from "./pages/Login.jsx";
import { USE_MOCKS } from "./api/client.js";
import { getSession, onAuthChange, signOut } from "./api/auth.js";

export default function App() {
  const [session, setSession] = useState(getSession);
  useEffect(() => onAuthChange(setSession), []);

  // Mock mode needs no login (no real data). Real API mode: Cognito sign-in first.
  if (!USE_MOCKS && !session) return <Login />;

  return (
    <>
      <header className="nav">
        <span className="brand">Paala Guard</span>
        <NavLink to="/" end>Dashboard</NavLink>
        <NavLink to="/demo">Demo control</NavLink>
        <NavLink to="/backtest">Backtest</NavLink>
        {USE_MOCKS && <span className="mock-tag">mock data</span>}
        {session && (
          <span className="user">
            {session.email}
            <button className="signout" onClick={signOut}>Sign out</button>
          </span>
        )}
      </header>
      <main>
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/farms/:id" element={<FarmDetail />} />
          <Route path="/demo" element={<DemoControl />} />
          <Route path="/backtest" element={<Backtest />} />
          <Route path="*" element={<p>Page not found.</p>} />
        </Routes>
      </main>
    </>
  );
}
