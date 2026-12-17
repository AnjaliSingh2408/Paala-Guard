import { NavLink, Route, Routes } from "react-router-dom";
import Dashboard from "./pages/Dashboard.jsx";
import FarmDetail from "./pages/FarmDetail.jsx";
import DemoControl from "./pages/DemoControl.jsx";
import Backtest from "./pages/Backtest.jsx";
import { USE_MOCKS } from "./api/client.js";

export default function App() {
  return (
    <>
      <header className="nav">
        <span className="brand">Paala Guard</span>
        <NavLink to="/" end>Dashboard</NavLink>
        <NavLink to="/demo">Demo control</NavLink>
        <NavLink to="/backtest">Backtest</NavLink>
        {USE_MOCKS && <span className="mock-tag">mock data</span>}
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
