"""Paala Guard, simple version: farmer sign-up and login, a frost check, and email alerts.

Runs on one laptop with no AWS, n8n, Cognito or Telegram:
    python simple/app.py                 -> http://localhost:8000
    python simple/app.py check-all       -> run tonight's check for every farmer now
    python simple/app.py check-all --date 2026-01-11

The frost decision is the agent's own evening graph (agent/paalaguard/graphs/evening.py):
the same rules, crop sensitivity, non-chemical advice, chemical-word guard, and at most one
warning per farm per night. Without Bedrock settings it runs rules-only (the fail-safe path).
"""
import asyncio
import html
import json
import logging
import os
import re
import sys
import time
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "agent"))   # the agent package
sys.path.insert(0, str(HERE))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(HERE / ".env")

import requests  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse  # noqa: E402

import agent_ai  # noqa: E402
import db  # noqa: E402
import i18n  # noqa: E402
import mailer  # noqa: E402
import outlook  # noqa: E402
import summary  # noqa: E402
from paalaguard.crops import CROPS  # noqa: E402
from paalaguard.graphs.evening import run_evening  # noqa: E402
from paalaguard.quiet import in_quiet_hours, now_ist  # noqa: E402
from paalaguard.store import set_store  # noqa: E402

log = logging.getLogger("paalaguard.simple")
COOKIE = "pg_session"
LANG_COOKIE = "pg_lang"
CHECK_TIME = os.environ.get("CHECK_TIME", "16:30")      # daily automatic check, IST
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"      # fallback: town names only
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"         # full addresses (OpenStreetMap)
USER_AGENT = "PaalaGuard-simple/1.0 (frost alert demo)"              # Nominatim asks for a clear User-Agent
LATLON_RE = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[,\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")
LEAFLET = "https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
INDIA = {"lat": (6.0, 37.5), "lon": (68.0, 97.5)}

db.init()
agent_ai.install()          # Bedrock first, Gemini as the agent's fallback model, and a record of who did what
STORE = db.SqliteStore()
set_store(STORE)


# ---------------- frost check + email ----------------
def check_farm(farmer: dict, night_date: str, started_by: str) -> dict:
    """Run the evening graph for one farmer and email the warning (in the farmer's language) if it says send.

    started_by: "farmer" (pressed the button: a reply, so quiet hours do not apply)
                or "schedule" (the agent starts it: quiet hours 21:00-07:00 IST hold it).
    """
    lang = i18n.valid(farmer.get("language"))
    hold = started_by == "schedule" and in_quiet_hours()
    agent_ai.start_trace()
    state = run_evening(farmer["farm_id"], night_date, hold_send=hold)
    run = STORE.get_run(farmer["farm_id"], night_date)
    risk = state.get("risk") or (run or {}).get("risk") or "NONE"
    name = farmer["name"]
    temp = summary.min_temp(state, run)
    weather_ok = bool(state.get("forecast") or (run or {}).get("forecast_summary"))
    reasons = state.get("rule_reasons") or []
    message = summary.warning_text(lang, run, name, temp)
    result = {"night_date": night_date, "risk": risk, "score": state.get("rule_score"), "reasons": reasons,
              "message": message, "summary": summary.summary(lang, risk, name, temp, weather_ok, run, reasons),
              "email": None, "already_sent": bool(state.get("already_sent")), "held": hold and not state["send"],
              "weather": (run or {}).get("forecast_summary")}
    assess_by = agent_ai.provider_for("assess")
    result["trace"] = {
        "reused": bool(state.get("already_sent")) and "rule_risk" not in state,
        "crop": farmer["crop"], "stage": state.get("crop_stage"), "sens": state.get("sensitivity"),
        "weather": bool(state.get("forecast")), "points": state.get("rule_points"), "score": state.get("rule_score"),
        "rule_risk": state.get("rule_risk"), "risk": risk, "assess_by": assess_by,
        "reasoning": state.get("llm_reasoning") if assess_by else None,
        "advice_ids": state.get("advice_ids") or [], "advice_by": agent_ai.provider_for("advice"),
        "guard_note": state.get("guard_note") or "", "summary_by": result["summary"].get("source")}
    if state["send"]:
        key = "email_subject_warn" if risk == "WARN" and weather_ok else "email_subject_noweather"
        subject = i18n.t(lang, key, date=night_date)
        body = f"{message}\n\n-- {i18n.t(lang, 'email_footer', date=night_date)}"
        status = mailer.send_email(farmer["email"], subject, body)
        db.log_email(farmer["farm_id"], night_date, farmer["email"], subject, status)
        if status != "sent":
            db.unmark_sent(farmer["farm_id"], night_date)
        result["email"] = status
    return result


def check_everyone(night_date: str, started_by: str = "schedule") -> list[tuple[str, dict | str]]:
    out = []
    for farmer in db.all_farmers():
        if farmer["paused"]:
            continue
        try:
            out.append((farmer["farm_id"], check_farm(farmer, night_date, started_by)))
        except Exception as exc:  # noqa: BLE001 - one farm failing must not stop the others
            log.exception("check failed for %s", farmer["farm_id"])
            out.append((farmer["farm_id"], f"failed: {type(exc).__name__}"))
    return out


async def daily_scheduler():
    """While the app runs, check every farmer once a day at CHECK_TIME (IST)."""
    done_for = None
    while True:
        now = now_ist()
        today = now.date().isoformat()
        if now.strftime("%H:%M") >= CHECK_TIME and done_for != today:
            done_for = today
            results = await asyncio.to_thread(check_everyone, today, "schedule")
            log.info("daily check %s: %d farmer(s)", today, len(results))
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(daily_scheduler())
    yield
    task.cancel()


app = FastAPI(title="Paala Guard (simple)", lifespan=lifespan)


# ---------------- helpers ----------------
def e(value) -> str:
    return html.escape("" if value is None else str(value))


async def form_data(request: Request) -> dict:
    body = (await request.body()).decode("utf-8", "replace")
    return {k: v[0].strip() for k, v in parse_qs(body, keep_blank_values=True).items()}


def current(request: Request) -> dict | None:
    return db.session_farm(request.cookies.get(COOKIE))


def visitor_lang(request: Request) -> str:
    """Language for pages before login: ?lang=, else the pg_lang cookie, else English."""
    return i18n.valid(request.query_params.get("lang") or request.cookies.get(LANG_COOKIE))


def with_lang_cookie(resp, lang: str):
    resp.set_cookie(LANG_COOKIE, lang, samesite="lax", max_age=365 * 24 * 3600)
    return resp


def _nominatim(query: str) -> dict | None:
    try:
        resp = requests.get(NOMINATIM_URL, params={"q": query, "format": "jsonv2", "limit": 1,
                                                   "countrycodes": "in"},
                            headers={"User-Agent": USER_AGENT}, timeout=8)
        resp.raise_for_status()
        hits = resp.json()
        if hits:
            return {"lat": float(hits[0]["lat"]), "lon": float(hits[0]["lon"]),
                    "label": hits[0].get("display_name") or query}
    except (requests.RequestException, ValueError, KeyError, TypeError):
        pass
    return None


def _open_meteo(name: str) -> dict | None:
    try:
        resp = requests.get(GEOCODE_URL, params={"name": name, "count": 1, "language": "en",
                                                 "countryCode": "IN"}, timeout=8)
        resp.raise_for_status()
        hits = resp.json().get("results") or []
        if hits:
            h = hits[0]
            label = ", ".join(x for x in (h.get("name"), h.get("admin2"), h.get("admin1")) if x)
            return {"lat": h["latitude"], "lon": h["longitude"], "label": label or name}
    except (requests.RequestException, ValueError, KeyError):
        pass
    return None


def geocode(place: str) -> dict | None:
    """The typed address -> {lat, lon, label}, or None.

    Accepts "27.1767, 78.0081" (Google Maps: right-click a spot and click the coordinates to copy them)
    or an address pasted from Google Maps. Long addresses are tried in full, then without their first
    parts (shop or plot names OpenStreetMap may not know), then the town name via Open-Meteo.
    """
    place = " ".join(place.split())
    m = LATLON_RE.match(place)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        return {"lat": lat, "lon": lon, "label": f"{lat}, {lon}"}
    parts = [p.strip() for p in place.split(",") if p.strip()]
    tries = [", ".join(parts[i:]) for i in range(min(3, len(parts)))] or [place]
    for i, query in enumerate(tries):
        if i:
            time.sleep(1)                       # Nominatim allows 1 request per second
        hit = _nominatim(query)
        if hit:
            return hit
    for name in parts[:2]:
        hit = _open_meteo(name)
        if hit:
            return hit
    return None


def in_india(lat: float, lon: float) -> bool:
    return INDIA["lat"][0] <= lat <= INDIA["lat"][1] and INDIA["lon"][0] <= lon <= INDIA["lon"][1]


CSS = """
*{box-sizing:border-box} body{margin:0;font:17px/1.5 system-ui,"Nirmala UI",sans-serif;background:#f4f6f3;color:#1d2a1f}
header{background:#1f4d2b;color:#fff;padding:12px 24px;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
header a,header button.link{color:#fff;background:none;border:0;font:inherit;cursor:pointer;text-decoration:underline}
header .nav{display:flex;gap:14px;align-items:center} header select{width:auto;padding:4px 8px;font-size:15px}
main{max-width:760px;margin:24px auto;padding:0 16px}
.card{background:#fff;border-radius:12px;padding:20px 24px;margin-bottom:18px;box-shadow:0 1px 3px #0002}
label{display:block;margin:12px 0 4px;font-weight:600} small{color:#5b675d}
input,select{width:100%;padding:10px;font:inherit;border:1px solid #b9c2ba;border-radius:8px}
input[type=checkbox]{width:auto;margin-right:8px}
.row{display:flex;gap:12px} .row>*{flex:1}
button.main{margin-top:16px;background:#1f4d2b;color:#fff;border:0;border-radius:8px;padding:12px 20px;font:inherit;cursor:pointer}
button.alt{background:#fff;color:#1f4d2b;border:1px solid #1f4d2b}
.err{background:#fde8e8;color:#8a1c1c;padding:10px 14px;border-radius:8px}
.ok{background:#e6f4ea;color:#1d5b2c;padding:10px 14px;border-radius:8px}
.band{display:inline-block;padding:2px 10px;border-radius:999px;font-weight:700}
.WARN{background:#fde2e1;color:#9b1c1c}.WATCH{background:#fff1cc;color:#7a5200}.NONE{background:#e3f1e6;color:#1d5b2c}
.msg{white-space:pre-line;font-size:19px;background:#f7f9f6;border-left:4px solid #1f4d2b;padding:10px 14px}
.summary{background:#eef4fb;border-left:4px solid #2f5f8f;padding:12px 16px;border-radius:6px;font-size:19px}
.summary h3{margin:0 0 6px;font-size:16px;color:#2f5f8f}
.map{height:320px;border-radius:10px;margin-top:12px;border:1px solid #d5dbd5}
.wx{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:8px;margin:8px 0 14px}
.wx div{background:#f7f9f6;border-radius:8px;padding:8px 10px} .wx small{display:block} .wx strong{font-size:19px}
.wxh{margin:12px 0 0;font-size:16px}
.actions{display:flex;gap:12px;flex-wrap:wrap;align-items:center}
.outlook{display:grid;grid-template-columns:repeat(7,1fr);gap:6px;margin:8px 0}
.night{border-radius:8px;padding:8px 4px;text-align:center;font-size:14px} .night strong{display:block;font-size:18px}
.night span{display:block;font-weight:700;font-size:12px}
@media(max-width:560px){.outlook{grid-template-columns:repeat(4,1fr)}}
.trace{margin-top:14px;background:#fbfaf5;border:1px solid #e6e1cf;border-radius:10px;padding:10px 16px}
.trace summary{cursor:pointer;font-weight:700;font-size:17px} .trace ol{margin:10px 0 4px;padding-left:22px}
.trace li{margin:6px 0} .trace ul{margin:4px 0} .trace em{color:#5b4a1d}
.tag{display:inline-block;font-size:12px;font-weight:700;border-radius:999px;padding:1px 8px;margin-right:4px}
.tag.ai{background:#e8e0fb;color:#4b2c95} .tag.rules{background:#e6ece6;color:#2f4d35}
table{width:100%;border-collapse:collapse} td,th{text-align:left;padding:6px 8px;border-bottom:1px solid #e3e7e3}
"""


def lang_picker(lang: str, farmer: dict | None) -> str:
    opts = "".join(f'<option value="{c}"{" selected" if c == lang else ""}>{e(n)}</option>' for c, n in i18n.names())
    label = e(i18n.t(lang, "ui_language"))
    if farmer:     # saved on the account
        return (f'<form method="post" action="/language" style="margin:0"><select name="language" aria-label="{label}" '
                f'onchange="this.form.submit()">{opts}</select></form>')
    return (f'<select aria-label="{label}" onchange="const u=new window.URL(location.href);'
            f'u.searchParams.set(\'lang\',this.value);location.href=u">{opts}</select>')


def page(lang: str, title: str, body: str, farmer: dict | None = None) -> HTMLResponse:
    if farmer:
        nav = (f'{lang_picker(lang, farmer)}<form method="post" action="/logout" style="margin:0">'
               f'<button class="link">{e(i18n.t(lang, "ui_logout"))}</button></form>')
    else:
        nav = (f'{lang_picker(lang, None)}<a href="/login">{e(i18n.t(lang, "ui_login"))}</a>'
               f'<a href="/signup">{e(i18n.t(lang, "ui_signup"))}</a>')
    return HTMLResponse(f"""<!doctype html><html lang="{e(lang)}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(title)} – Paala Guard</title>
<link rel="stylesheet" href="{LEAFLET}/leaflet.min.css">
<script src="{LEAFLET}/leaflet.min.js"></script>
<style>{CSS}</style></head><body><header><strong>🌾 Paala Guard</strong><div class="nav">{nav}</div></header>
<main>{body}</main></body></html>""")


def js(value) -> str:
    """A Python value as a JavaScript literal that is safe inside <script>."""
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


MAP_JS = """
function drawMap(id, lat, lon, label, failText){
  const el = document.getElementById(id);
  if (!window.L) { el.textContent = failText + ' ' + lat + ', ' + lon; return; }
  el.style.display = 'block';
  if (el._map) { el._map.remove(); }
  const map = L.map(el).setView([lat, lon], 12);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
    {maxZoom: 19, attribution: '&copy; OpenStreetMap contributors'}).addTo(map);
  L.marker([lat, lon]).addTo(map).bindPopup(label).openPopup();
  el._map = map;
}
"""

# Read out loud with the browser's own voices (Web Speech API): no key, no server call.
SPEAK_JS = """
function pickVoice(code){
  const vs = window.speechSynthesis ? speechSynthesis.getVoices() : [];
  const c = code.toLowerCase(), p = c.split('-')[0];
  const norm = v => v.lang.toLowerCase().replace('_', '-');
  return vs.find(v => norm(v) === c) || vs.find(v => norm(v).startsWith(p + '-') || norm(v) === p);
}
function speak(btn){
  const note = document.getElementById('novoice');
  if (!window.speechSynthesis) { note.style.display = 'block'; return; }
  if (speechSynthesis.speaking) { speechSynthesis.cancel(); btn.textContent = btn.dataset.listen; return; }
  const voice = pickVoice(btn.dataset.lang);
  if (!voice) { note.style.display = 'block'; return; }
  const u = new SpeechSynthesisUtterance(btn.dataset.text);
  u.voice = voice; u.lang = voice.lang; u.rate = 0.9;
  u.onend = u.onerror = () => { btn.textContent = btn.dataset.listen; };
  btn.textContent = btn.dataset.stop;
  speechSynthesis.speak(u);
}
if (window.speechSynthesis) { speechSynthesis.getVoices(); speechSynthesis.onvoiceschanged = () => {}; }
"""


def go(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


# ---------------- pages ----------------
@app.get("/")
def home(request: Request):
    return go("/dashboard" if current(request) else "/login")


@app.get("/health")
def health():
    return {"ok": True, "email_configured": mailer.configured(),
            "ai_summary": [p[0] for p in summary.providers()]}


def farm_fields(lang: str, values: dict) -> tuple[str, str]:
    """Name, address + map, crop, sowing date, irrigation, livestock: (form html, script). Used by sign-up and edit."""
    T = lambda key, **kw: e(i18n.t(lang, key, **kw))  # noqa: E731
    v = {k: e(values.get(k, "")) for k in ("name", "place", "lat", "lon", "sowing_date", "crop")}
    crops = "".join(f'<option value="{c}"{" selected" if v["crop"] == c else ""}>{T("crop_" + c)}</option>'
                    for c in CROPS)
    checks = "".join(f'<label><input type="checkbox" name="{k}"{" checked" if values.get(k) else ""}>{T(t)}</label>'
                     for k, t in (("irrigation", "ui_irrigation"), ("livestock", "ui_livestock")))
    words = {k: i18n.t(lang, k) for k in ("ui_address_hint", "ui_address_first", "ui_finding", "ui_found",
                                          "ui_map_not_found", "ui_map_failed")}
    fields = f"""<label>{T("ui_name")}</label><input name="name" required maxlength="60" value="{v['name']}">
<label>{T("ui_address")}</label><input name="place" id="place" required maxlength="200" value="{v['place']}"
 placeholder="{T("ui_address_ph")}">
<small id="locnote">{(T("ui_found") + " " + v['lat'] + ", " + v['lon']) if v['lat'] else T("ui_address_hint")}</small><br>
<button type="button" class="main alt" onclick="showOnMap()">🗺️ {T("ui_show_map")}</button>
<!-- CURRENT LOCATION (commented out for the video recording; to restore, remove these comment marks
<button type="button" class="main alt" onclick="useMyLocation()">📍 Use my current location</button>
-->
<div id="signupmap" class="map" style="display:none"></div>
<input type="hidden" name="lat" id="lat" value="{v['lat']}"><input type="hidden" name="lon" id="lon" value="{v['lon']}">
<div class="row"><div><label>{T("ui_crop")}</label><select name="crop">{crops}</select></div>
<div><label>{T("ui_sowing")}</label><input name="sowing_date" type="date" required value="{v['sowing_date']}"></div></div>
{checks}"""
    script = f"""<script>
{MAP_JS}
const W = {js(words)};
async function showOnMap(){{
  const note=document.getElementById('locnote');
  const q=document.getElementById('place').value.trim();
  if(!q){{note.textContent=W.ui_address_first;return;}}
  note.textContent=W.ui_finding;
  const resp=await fetch('/geocode?q='+encodeURIComponent(q));
  if(!resp.ok){{note.textContent=W.ui_map_not_found;return;}}
  const p=await resp.json();
  document.getElementById('lat').value=p.lat.toFixed(4);
  document.getElementById('lon').value=p.lon.toFixed(4);
  note.textContent=W.ui_found+' '+p.label+' ('+p.lat.toFixed(4)+', '+p.lon.toFixed(4)+')';
  drawMap('signupmap', p.lat, p.lon, p.label, W.ui_map_failed);
}}
if(document.getElementById('lat').value){{
  drawMap('signupmap', +document.getElementById('lat').value, +document.getElementById('lon').value,
          document.getElementById('place').value, W.ui_map_failed);
}}
/* CURRENT LOCATION (commented out for the video recording; to restore, remove these comment marks)
function useMyLocation(){{
  const note=document.getElementById('locnote');
  if(!navigator.geolocation){{note.textContent='This browser cannot share location; type your village instead.';return;}}
  note.textContent='Finding your location…';
  navigator.geolocation.getCurrentPosition(p=>{{
    document.getElementById('lat').value=p.coords.latitude.toFixed(4);
    document.getElementById('lon').value=p.coords.longitude.toFixed(4);
    note.textContent='Location: '+p.coords.latitude.toFixed(4)+', '+p.coords.longitude.toFixed(4);
    drawMap('signupmap', p.coords.latitude, p.coords.longitude, 'My location', W.ui_map_failed);
  }},()=>{{note.textContent='Location not allowed; we will use the address instead.';}});
}}
*/
document.getElementById('place').addEventListener('input',()=>{{
  document.getElementById('lat').value='';document.getElementById('lon').value='';
  document.getElementById('locnote').textContent=W.ui_address_hint;
}});
</script>"""
    return fields, script


def signup_form(lang: str, values: dict, error_key: str = "") -> HTMLResponse:
    T = lambda key, **kw: e(i18n.t(lang, key, **kw))  # noqa: E731
    langs = "".join(f'<option value="{c}"{" selected" if c == lang else ""}>{e(n)}</option>' for c, n in i18n.names())
    err = f'<p class="err">{T(error_key)}</p>' if error_key else ""
    fields, script = farm_fields(lang, values)
    return page(lang, i18n.t(lang, "ui_signup"), f"""<div class="card"><h1>{T("ui_signup_title")}</h1>
<p>{T("ui_signup_intro")}</p>{err}
<form method="post" action="/signup">
<label>{T("ui_language")}</label>
<select name="language" onchange="const u=new window.URL(location.href);u.searchParams.set('lang',this.value);location.href=u">{langs}</select>
<label>{T("ui_email")}</label><input name="email" type="email" required value="{e(values.get('email', ''))}">
<label>{T("ui_password")} <small>{T("ui_password_hint")}</small></label><input name="password" type="password" required minlength="8">
{fields}
<button class="main">{T("ui_signup")}</button></form>
<p>{T("ui_have_account")} <a href="/login">{T("ui_login")}</a></p></div>
{script}""")


async def farm_from_form(f: dict) -> tuple[dict | None, str]:
    """Checks the shared farm fields. Returns (clean fields, "") or (None, error key)."""
    if not f.get("name"):
        return None, "err_name_email"
    if f.get("crop") not in CROPS:
        return None, "err_crop"
    try:
        sowing = date.fromisoformat(f.get("sowing_date", ""))
    except ValueError:
        return None, "err_sowing"
    if sowing > now_ist().date():
        return None, "err_sowing_future"
    try:
        lat, lon = float(f["lat"]), float(f["lon"])
    except (KeyError, ValueError):
        found = await asyncio.to_thread(geocode, f.get("place", ""))
        if not found:
            return None, "err_address"
        lat, lon = found["lat"], found["lon"]
    if not in_india(lat, lon):
        return None, "err_india"
    return {"name": f["name"], "place": f.get("place", ""), "lat": round(lat, 4), "lon": round(lon, 4),
            "crop": f["crop"], "sowing_date": sowing.isoformat(), "irrigation": bool(f.get("irrigation")),
            "livestock": bool(f.get("livestock"))}, ""


@app.get("/geocode")
async def geocode_api(q: str = ""):
    if not q.strip() or len(q) > 200:
        return JSONResponse({"message": "address required"}, status_code=400)
    hit = await asyncio.to_thread(geocode, q)
    if not hit or not in_india(hit["lat"], hit["lon"]):
        return JSONResponse({"message": "not found in India"}, status_code=404)
    return hit


@app.get("/signup")
def signup_page(request: Request):
    if current(request):
        return go("/dashboard")
    lang = visitor_lang(request)
    return with_lang_cookie(signup_form(lang, {}), lang)


@app.post("/signup")
async def signup(request: Request):
    f = await form_data(request)
    lang = i18n.valid(f.get("language") or visitor_lang(request))
    f["email"] = f.get("email", "").lower()
    if not f.get("name") or not EMAIL_RE.match(f["email"]):
        return signup_form(lang, f, "err_name_email")
    if len(f.get("password", "")) < 8:
        return signup_form(lang, f, "err_password")
    farm, error = await farm_from_form(f)
    if error:
        return signup_form(lang, f, error)
    try:
        farm_id = db.create_farmer(email=f["email"], password=f["password"], language=lang, **farm)
    except db.EmailTaken:
        return signup_form(lang, f, "err_email_taken")
    resp = go("/dashboard")
    resp.set_cookie(COOKIE, db.new_session(farm_id), httponly=True, samesite="lax", max_age=30 * 24 * 3600)
    return with_lang_cookie(resp, lang)


def edit_form(farmer: dict, values: dict, error_key: str = "") -> HTMLResponse:
    lang = i18n.valid(farmer.get("language"))
    T = lambda key: e(i18n.t(lang, key))  # noqa: E731
    err = f'<p class="err">{T(error_key)}</p>' if error_key else ""
    fields, script = farm_fields(lang, values)
    return page(lang, i18n.t(lang, "ui_edit_farm"), f"""<div class="card"><h1>{T("ui_edit_farm")}</h1>{err}
<form method="post" action="/farm/edit">{fields}
<button class="main">{T("ui_save")}</button> &nbsp; <a href="/dashboard">{T("ui_cancel")}</a></form></div>
{script}""", farmer)


@app.get("/farm/edit")
def edit_page(request: Request):
    farmer = current(request)
    if not farmer:
        return go("/login")
    return edit_form(farmer, {**farmer, "irrigation": bool(farmer["irrigation"]), "livestock": bool(farmer["livestock"])})


@app.post("/farm/edit")
async def edit_save(request: Request):
    farmer = current(request)
    if not farmer:
        return go("/login")
    f = await form_data(request)
    farm, error = await farm_from_form(f)
    if error:
        return edit_form(farmer, f, error)
    db.update_farmer(farmer["farm_id"], farm)
    return go("/dashboard?notice=saved")


@app.post("/test-email")
def test_email(request: Request):
    farmer = current(request)
    if not farmer:
        return go("/login")
    lang = i18n.valid(farmer.get("language"))
    subject = i18n.t(lang, "test_email_subject")
    status = mailer.send_email(farmer["email"], subject, i18n.t(lang, "test_email_body", name=farmer["name"]))
    db.log_email(farmer["farm_id"], "test", farmer["email"], subject, status)
    return go("/dashboard?notice=" + ("test_sent" if status == "sent" else "test_failed"))


@app.get("/outlook")
async def outlook_api(request: Request):
    farmer = current(request)
    if not farmer:
        return JSONResponse({"message": "log in"}, status_code=401)
    lang = i18n.valid(farmer.get("language"))
    rows = await asyncio.to_thread(outlook.nights, farmer, now_ist().date())
    if rows is None:
        return JSONResponse({"message": i18n.t(lang, "ui_outlook_failed")}, status_code=502)
    return {"nights": [{**r, "label": i18n.t(lang, "risk_" + r["risk"])} for r in rows]}


def login_form(lang: str, email: str = "", error_key: str = "") -> HTMLResponse:
    T = lambda key: e(i18n.t(lang, key))  # noqa: E731
    err = f'<p class="err">{T(error_key)}</p>' if error_key else ""
    return page(lang, i18n.t(lang, "ui_login"), f"""<div class="card"><h1>{T("ui_login_title")}</h1>{err}
<form method="post" action="/login">
<label>{T("ui_email")}</label><input name="email" type="email" required value="{e(email)}">
<label>{T("ui_password")}</label><input name="password" type="password" required>
<button class="main">{T("ui_login")}</button></form>
<p>{T("ui_new_here")} <a href="/signup">{T("ui_create_account")}</a></p></div>""")


@app.get("/login")
def login_page(request: Request):
    if current(request):
        return go("/dashboard")
    lang = visitor_lang(request)
    return with_lang_cookie(login_form(lang), lang)


@app.post("/login")
async def login(request: Request):
    f = await form_data(request)
    email = f.get("email", "").lower()
    farmer = db.farmer_by_email(email)
    if not farmer or not db.check_password(f.get("password", ""), farmer["pw_hash"]):
        return login_form(visitor_lang(request), email, "err_login")
    resp = go("/dashboard")
    resp.set_cookie(COOKIE, db.new_session(farmer["farm_id"]), httponly=True, samesite="lax",
                    max_age=30 * 24 * 3600)
    return with_lang_cookie(resp, i18n.valid(farmer.get("language")))


@app.post("/logout")
def logout(request: Request):
    db.end_session(request.cookies.get(COOKIE))
    resp = go("/login")
    resp.delete_cookie(COOKIE)
    return resp


@app.post("/language")
async def change_language(request: Request):
    lang = i18n.valid((await form_data(request)).get("language"))
    farmer = current(request)
    if farmer:
        db.set_language(farmer["farm_id"], lang)
    return with_lang_cookie(go("/dashboard" if farmer else "/login"), lang)


def trace_panel(lang: str, tr: dict | None) -> str:
    """"How the agent decided": each step of the agent's graph, marked AI or Rules."""
    if not tr:
        return ""
    T = lambda key, **kw: e(i18n.t(lang, key, **kw))  # noqa: E731
    risk = lambda band: i18n.t(lang, "risk_" + (band or "NONE"))  # noqa: E731
    ai, rules = f'<span class="tag ai">✨ {T("tr_ai")}</span>', f'<span class="tag rules">⚙️ {T("tr_rules_tag")}</span>'
    if tr["reused"]:
        return f'<details class="trace" open><summary>🧠 {T("tr_title")}</summary><p>{T("tr_reused")}</p></details>'
    steps = []
    stage = i18n.t(lang, "stage_" + tr["stage"]) if tr.get("stage") else "–"
    steps.append(T("tr_farm", crop=i18n.t(lang, "crop_" + tr["crop"]), stage=stage, sens=tr.get("sens")))
    if not tr["weather"]:
        steps.append(rules + " " + T("tr_weather_none"))
    else:
        steps.append(T("tr_weather"))
        steps.append(rules + " " + T("tr_rules", points=tr["points"], sens=tr["sens"], score=tr["score"],
                                     risk=risk(tr["rule_risk"])))
        if tr["assess_by"]:
            line = (T("tr_ai_raised", provider=tr["assess_by"], before=risk(tr["rule_risk"]), after=risk(tr["risk"]))
                    if tr["risk"] != tr["rule_risk"] else T("tr_ai_kept", provider=tr["assess_by"], risk=risk(tr["risk"])))
            reasoning = (f'<br><small>{T("tr_reasoning")}</small> <em>{e(tr["reasoning"])}</em>'
                         if tr.get("reasoning") else "")
            steps.append(ai + " " + line + reasoning)
        else:
            steps.append(rules + " " + T("tr_ai_off"))
    if tr["risk"] == "WARN" and tr["advice_ids"]:
        advice = "".join(f"<li>{e(i18n.t(lang, summary.get_advice(a)['text_key']))}</li>" for a in tr["advice_ids"])
        head = (ai + " " + T("tr_advice_ai", provider=tr["advice_by"])) if tr["advice_by"] else \
               (rules + " " + T("tr_advice_rules"))
        steps.append(f"{head}<ul>{advice}</ul>")
        note = tr["guard_note"]
        steps.append(rules + " " + (T("tr_guard_note", note=note) if note.startswith("plain template")
                                    else T("tr_guard_ok")))
    steps.append(T("tr_decision_warn") if tr["risk"] == "WARN" else T("tr_decision_none"))
    steps.append((ai + " " + T("tr_summary_ai", provider=tr["summary_by"])) if tr.get("summary_by")
                 else (rules + " " + T("tr_summary_fixed")))
    items = "".join(f"<li>{s}</li>" for s in steps)
    return f'<details class="trace" open><summary>🧠 {T("tr_title")}</summary><ol>{items}</ol></details>'


def result_box(lang: str, r: dict) -> str:
    T = lambda key, **kw: e(i18n.t(lang, key, **kw))  # noqa: E731
    if r.get("error"):
        return f'<div class="card"><p class="err">{T(r["error"])}</p></div>'
    risk = r.get("risk") or "NONE"
    if r.get("email") == "sent":
        note = f'<p class="ok">✉️ {T("ui_emailed")}</p>'
    elif r.get("email"):
        note = f'<p class="err">{T("ui_email_failed", status=r["email"])}</p>'
    elif r.get("already_sent"):
        note = f'<p class="ok">{T("ui_already")}</p>'
    elif r.get("held"):
        note = f'<p>{T("ui_held")}</p>'
    else:
        note = f"<p>{T('ui_no_email')}</p>"
    reasons = ", ".join(i18n.reason(lang, x) for x in r.get("reasons") or []) or i18n.t(lang, "ui_no_signs")
    def listen(text: str, key: str = "ui_listen") -> str:
        return (f'<button type="button" class="main alt" onclick="speak(this)" data-text="{e(text)}" '
                f'data-lang="{i18n.SPEECH[lang]}" data-listen="🔊 {T(key)}" data-stop="⏹ {T("ui_stop_audio")}">'
                f'🔊 {T(key)}</button>')
    msg = f'<p class="msg">{e(r["message"])}</p>{listen(r["message"], "ui_listen_warning")}' if r.get("message") else ""
    w = r.get("weather")
    wx = ""
    if w:
        cells = [("wx_min", f"{w['min_temp_c']} °C"), ("wx_soil", f"{w['min_soil_temp_c']} °C"),
                 ("wx_cloud", f"{w['avg_cloud_pct']} %"), ("wx_wind", f"{w['avg_wind_kmh']} km/h"),
                 ("wx_dewgap", f"{w['avg_dew_gap_c']} °C")]
        wx = (f'<h3 class="wxh">{T("wx_title")}</h3><div class="wx">'
              + "".join(f'<div><small>{T(k)}</small><strong>{e(val)}</strong></div>' for k, val in cells) + "</div>")
    s = r.get("summary") or {}
    summary_html = ""
    if s.get("text"):
        title = (T("ui_summary_ai") + (f" · {e(s['source'])}" if s.get("source") else "")) if s.get("ai") else T("ui_summary")
        summary_html = f"""<div class="summary"><h3>{'✨ ' if s.get('ai') else ''}{title}</h3>
<p style="margin:0">{e(s['text'])}</p>{listen(s['text'])}</div>"""
    return f"""<div class="card"><h2>{T("ui_night_of", date=r['night_date'])}:
<span class="band {e(risk)}">{T("risk_" + risk)}</span></h2>
<p>{T("ui_score", score=r.get('score'))} · {e(reasons)}</p>{wx}{summary_html}{msg}
<p id="novoice" class="err" style="display:none">{T("ui_no_voice")}</p>{note}{trace_panel(lang, r.get("trace"))}</div>
<script>{SPEAK_JS}</script>"""


NOTICES = {"saved": ("ok", "ui_saved"), "test_sent": ("ok", "ui_test_sent"), "test_failed": ("err", "ui_test_failed")}


def dashboard(farmer: dict, result: dict | None = None, night: str | None = None,
              notice: str | None = None) -> HTMLResponse:
    lang = i18n.valid(farmer.get("language"))
    T = lambda key, **kw: e(i18n.t(lang, key, **kw))  # noqa: E731
    today = now_ist().date()
    night = night or today.isoformat()
    runs = "".join(
        f"<tr><td>{e(x['night_date'])}</td><td><span class='band {e(x['risk'])}'>{T('risk_' + x['risk'])}</span></td>"
        f"<td>{e(x.get('rule_score'))}</td><td>{T('ui_yes') if x.get('sent') else T('ui_no')}</td></tr>"
        for x in db.runs_for(farmer["farm_id"])) or f"<tr><td colspan=4>{T('ui_no_checks')}</td></tr>"
    mails = "".join(f"<tr><td>{e(m['at'][:16].replace('T', ' '))}</td><td>{e(m['subject'])}</td>"
                    f"<td>{e(m['status'])}</td></tr>"
                    for m in db.emails_for(farmer["farm_id"])) or f"<tr><td colspan=3>{T('ui_no_emails')}</td></tr>"
    paused = bool(farmer["paused"])
    label = f"{farmer['name']} – {farmer['place'] or ''}"
    note = ""
    if notice in NOTICES:
        cls, key = NOTICES[notice]
        status = (db.emails_for(farmer["farm_id"], 1) or [{}])[0].get("status", "")
        note = f'<div class="card"><p class="{cls}" style="margin:0">{T(key, email=farmer["email"], status=status)}</p></div>'
    outlook_words = {"loading": i18n.t(lang, "ui_outlook_loading"), "failed": i18n.t(lang, "ui_outlook_failed")}
    return page(lang, i18n.t(lang, "ui_check_title"), f"""{note}<div class="card"><h1>{T("ui_hello", name=farmer['name'])}</h1>
<p>{T("crop_" + farmer['crop'])} · {T("ui_sown", date=farmer['sowing_date'])} · {e(farmer['place'])}
({e(farmer['lat'])}, {e(farmer['lon'])})<br>{T("ui_alerts_to", email=farmer['email'])}
{T("ui_auto_check", time=CHECK_TIME)}</p>
<form method="post" action="/pause"><input type="hidden" name="paused" value="{'0' if paused else '1'}">
<button class="main alt">{'▶ ' + T('ui_resume') if paused else '⏸ ' + T('ui_stop')}</button>
{'<small> ' + T('ui_stopped') + '</small>' if paused else ''}</form>
<div class="actions"><a href="/farm/edit"><button type="button" class="main alt">✏️ {T("ui_edit_farm")}</button></a>
<form method="post" action="/test-email" style="margin:0"><button class="main alt">✉️ {T("ui_test_email")}</button></form></div>
<div id="farmmap" class="map"></div>
<script>{MAP_JS}
drawMap('farmmap', {float(farmer['lat'])}, {float(farmer['lon'])}, {js(label)}, {js(i18n.t(lang, 'ui_map_failed'))});</script></div>
<div class="card"><h2>{T("ui_outlook_title")}</h2>
<div id="outlook" class="outlook"><small>{T("ui_outlook_loading")}</small></div>
<small>{T("ui_outlook_note")}</small>
<script>
(async () => {{
  const box = document.getElementById('outlook'), W = {js(outlook_words)};
  try {{
    const resp = await fetch('/outlook');
    if (!resp.ok) throw new Error();
    const data = await resp.json();
    box.innerHTML = '';
    for (const n of data.nights) {{
      const d = document.createElement('div');
      d.className = 'night ' + n.risk;
      const [y, m, day] = n.night_date.split('-');
      d.innerHTML = '<small></small><strong></strong><span></span>';
      d.children[0].textContent = day + '/' + m;
      d.children[1].textContent = Math.round(n.min_temp_c) + '°C';
      d.children[2].textContent = n.label;
      box.appendChild(d);
    }}
  }} catch (err) {{ box.textContent = W.failed; }}
}})();
</script></div>
<div class="card"><h2>{T("ui_check_title")}</h2>
<form method="post" action="/check"><label>{T("ui_night")}</label>
<input type="date" name="night_date" value="{e(night)}" min="{e(farmer['sowing_date'])}"
 max="{(today + timedelta(days=7)).isoformat()}">
<small>{T("ui_night_hint")}</small><br>
<button class="main">❄️ {T("ui_check_btn")}</button></form></div>
{result_box(lang, result) if result else ''}
<div class="card"><h2>{T("ui_recent")}</h2><table><tr><th>{T("ui_col_night")}</th><th>{T("ui_col_risk")}</th>
<th>{T("ui_col_score")}</th><th>{T("ui_col_email")}</th></tr>{runs}</table></div>
<div class="card"><h2>{T("ui_emails")}</h2><table><tr><th>{T("ui_col_time")}</th><th>{T("ui_col_subject")}</th>
<th>{T("ui_col_status")}</th></tr>{mails}</table></div>""", farmer)


@app.get("/dashboard")
def dashboard_page(request: Request, notice: str = ""):
    farmer = current(request)
    return dashboard(farmer, notice=notice) if farmer else go("/login")


@app.post("/check")
async def check(request: Request):
    farmer = current(request)
    if not farmer:
        return go("/login")
    f = await form_data(request)
    today = now_ist().date()
    try:
        night = date.fromisoformat(f.get("night_date") or today.isoformat())
    except ValueError:
        return dashboard(farmer, {"error": "err_date"})
    if night > today + timedelta(days=7):
        return dashboard(farmer, {"error": "err_date_far"}, night.isoformat())
    if night.isoformat() < farmer["sowing_date"]:
        return dashboard(farmer, {"error": "err_before_sowing"}, night.isoformat())
    result = await asyncio.to_thread(check_farm, farmer, night.isoformat(), "farmer")
    return dashboard(db.session_farm(request.cookies.get(COOKIE)), result, night.isoformat())


@app.post("/pause")
async def pause(request: Request):
    farmer = current(request)
    if farmer:
        db.set_paused(farmer["farm_id"], (await form_data(request)).get("paused") == "1")
    return go("/dashboard")


# ---------------- command line ----------------
def main(argv: list[str]) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if argv and argv[0] == "check-all":
        night = argv[argv.index("--date") + 1] if "--date" in argv else now_ist().date().isoformat()
        for farm_id, r in check_everyone(night, started_by="schedule"):
            print(farm_id, r if isinstance(r, str) else f"{r['risk']} score={r['score']} email={r['email']}")
        return
    import uvicorn
    port = int(os.environ.get("PORT", "8000"))
    print(f"\n  Paala Guard (simple) at http://localhost:{port}\n"
          f"  Email: {'Gmail ready' if mailer.configured() else 'NOT set up (see simple/README.md)'}\n"
          f"  AI summary: {' -> '.join(f'{p[0]} ({p[2]})' for p in summary.providers()) or 'off'} -> fixed summary\n")
    uvicorn.run(app, host="127.0.0.1", port=port)


if __name__ == "__main__":
    main(sys.argv[1:])
