import { useEffect, useRef, useState } from "react";
import { NO_RUN_COLOUR, RISK_COLOURS } from "../lib/rules.js";

const KEY = import.meta.env.VITE_LOCATION_API_KEY;
const REGION = import.meta.env.VITE_LOCATION_REGION || "us-east-1";
const STYLE = import.meta.env.VITE_LOCATION_STYLE || "Standard";
const INDIA_CENTER = [79.0, 25.5]; // lon, lat

const colour = (risk) => RISK_COLOURS[risk] || NO_RUN_COLOUR;

function markerElement(farm, onSelect) {
  const el = document.createElement("button");
  el.className = "map-marker";
  el.style.background = colour(farm.risk);
  el.title = `${farm.name || farm.farm_id}: ${farm.risk || "no run"}`;
  el.setAttribute("aria-label", el.title);
  el.addEventListener("click", () => onSelect(farm.farm_id));
  const label = document.createElement("span");
  label.textContent = farm.name || farm.farm_id;
  el.appendChild(label);
  return el;
}

// Each engine builds the map once and returns {setFarms, remove}. setFarms swaps only the markers,
// so polling (Demo control) updates colours without reloading tiles or losing the zoom.
async function amazonLocationMap(container) {
  const maplibregl = (await import("maplibre-gl")).default;
  await import("maplibre-gl/dist/maplibre-gl.css");
  const map = new maplibregl.Map({
    container,
    style: `https://maps.geo.${REGION}.amazonaws.com/v2/styles/${STYLE}/descriptor?key=${KEY}`,
    center: INDIA_CENTER,
    zoom: 4.6,
  });
  map.addControl(new maplibregl.NavigationControl(), "top-right");
  await new Promise((resolve, reject) => {          // a bad key or referer fails here -> Leaflet fallback
    map.once("load", resolve);
    map.once("error", (e) => reject(e.error || new Error("map style failed")));
  });
  let markers = [];
  let fitted = false;
  return {
    setFarms(farms, onSelect) {
      markers.forEach((m) => m.remove());
      const placed = farms.filter((f) => f.lat != null && f.lon != null);
      markers = placed.map((f) => new maplibregl.Marker({ element: markerElement(f, onSelect) }).setLngLat([f.lon, f.lat]).addTo(map));
      if (!fitted && placed.length > 1) {
        const b = new maplibregl.LngLatBounds();
        placed.forEach((f) => b.extend([f.lon, f.lat]));
        map.fitBounds(b, { padding: 70, maxZoom: 7, duration: 0 });
        fitted = true;
      }
    },
    remove: () => map.remove(),
  };
}

async function leafletMap(container) {
  const L = (await import("leaflet")).default;
  await import("leaflet/dist/leaflet.css");
  const map = L.map(container, { zoomControl: true }).setView([INDIA_CENTER[1], INDIA_CENTER[0]], 5);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 18,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);
  const layer = L.layerGroup().addTo(map);
  let fitted = false;
  return {
    setFarms(farms, onSelect) {
      layer.clearLayers();
      const placed = farms.filter((f) => f.lat != null && f.lon != null);
      placed.forEach((f) => {
        const icon = L.divIcon({ className: "", html: markerElement(f, () => {}).outerHTML, iconSize: null });
        L.marker([f.lat, f.lon], { icon, title: f.name || f.farm_id }).on("click", () => onSelect(f.farm_id)).addTo(layer);
      });
      if (!fitted && placed.length > 1) {
        map.fitBounds(placed.map((f) => [f.lat, f.lon]), { padding: [50, 50], maxZoom: 7 });
        fitted = true;
      }
    },
    remove: () => map.remove(),
  };
}

export default function FarmMap({ farms, onSelect }) {
  const ref = useRef(null);
  const engineRef = useRef(null);
  const latest = useRef({ farms, onSelect });
  latest.current = { farms, onSelect };
  const [engine, setEngine] = useState(KEY ? "Amazon Location Service" : "OpenStreetMap (Leaflet)");
  const [failed, setFailed] = useState(null);

  useEffect(() => {                                  // build the map once
    if (!ref.current) return undefined;
    let cancelled = false;
    const ready = (e) => {
      if (cancelled) { e.remove(); return; }
      engineRef.current = e;
      e.setFarms(latest.current.farms, latest.current.onSelect);
    };
    (KEY ? amazonLocationMap(ref.current) : leafletMap(ref.current))
      .then(ready)
      .catch((e) => {
        if (!KEY) { setFailed(e.message); return; }
        // Amazon Location failed (bad key, referer): fall back to Leaflet.
        setEngine("OpenStreetMap (Leaflet) – Amazon Location failed");
        ref.current.innerHTML = "";
        leafletMap(ref.current).then(ready).catch((e2) => setFailed(e2.message));
      });
    return () => { cancelled = true; engineRef.current?.remove(); engineRef.current = null; };
  }, []);

  useEffect(() => {                                  // new data: swap the markers only
    engineRef.current?.setFarms(farms, onSelect);
  }, [farms, onSelect]);

  const missing = farms.filter((f) => f.lat == null || f.lon == null).length;
  return (
    <div className="map-wrap">
      <div ref={ref} className="map" role="region" aria-label="Farm map" />
      <div className="map-foot">
        <span className="legend"><i style={{ background: RISK_COLOURS.WARN }} /> WARN</span>
        <span className="legend"><i style={{ background: RISK_COLOURS.WATCH }} /> WATCH</span>
        <span className="legend"><i style={{ background: RISK_COLOURS.NONE }} /> NONE</span>
        <span className="legend"><i style={{ background: NO_RUN_COLOUR }} /> no run</span>
        <span className="map-engine">{engine}</span>
      </div>
      {missing > 0 && <p className="hint">{missing} farm(s) have no coordinates yet.</p>}
      {failed && <p className="error">Map could not load: {failed}</p>}
    </div>
  );
}
