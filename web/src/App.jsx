import { useEffect, useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";
import Dashboard from "./pages/Dashboard.jsx";
import FarmDetail from "./pages/FarmDetail.jsx";
import DemoControl from "./pages/DemoControl.jsx";
import Backtest from "./pages/Backtest.jsx";
import Login from "./pages/Login.jsx";
import { Loading } from "./components/Status.jsx";
import { USE_MOCKS } from "./api/client.js";
import { currentUser, onAuthChange, signOut } from "./api/auth.js";

export default function App() {
  const [user, setUser] = useState(undefined);       // undefined = still checking, null = signed out
  useEffect(() => {
    currentUser().then(setUser);
    return onAuthChange(setUser);
  }, []);

  // Always signed in first: there is no flag that skips sign-in (mock data only changes where data comes from).
  if (user === undefined) return <div className="login-page"><Loading text="Checking sign-in…" light /></div>;
  if (!user) return <Login />;

  return (
    <>
      <header className="nav">
        <span className="brand">Paala Guard</span>
        <NavLink to="/" end>Dashboard</NavLink>
        <NavLink to="/demo">Demo control</NavLink>
        <NavLink to="/backtest">Backtest</NavLink>
        {USE_MOCKS && <span className="mock-tag">mock data (dev only)</span>}
        <span className="user">
          {user.email}
          <button className="signout" onClick={signOut}>Sign out</button>
        </span>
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
