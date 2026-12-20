"""SQLite storage for the simple version: farmers, login sessions, runs and sent emails.

SqliteStore gives the agent's evening graph the same methods as paalaguard.store.LocalStore
(get_farm, get_run, recent_runs, put_run), so the frost decision code is reused unchanged.
"""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from paalaguard.store import AlreadySent

IST = ZoneInfo("Asia/Kolkata")
SCHEMA = """
CREATE TABLE IF NOT EXISTS farmers (
    farm_id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    pw_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    place TEXT,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    crop TEXT NOT NULL,
    sowing_date TEXT NOT NULL,
    irrigation INTEGER NOT NULL DEFAULT 0,
    livestock INTEGER NOT NULL DEFAULT 0,
    paused INTEGER NOT NULL DEFAULT 0,
    created_at TEXT,
    language TEXT NOT NULL DEFAULT 'en'
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    farm_id TEXT NOT NULL,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    farm_id TEXT NOT NULL,
    night_date TEXT NOT NULL,
    item TEXT NOT NULL,
    PRIMARY KEY (farm_id, night_date)
);
CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    farm_id TEXT NOT NULL,
    night_date TEXT NOT NULL,
    to_addr TEXT NOT NULL,
    subject TEXT NOT NULL,
    status TEXT NOT NULL,
    at TEXT NOT NULL
);
"""
PBKDF2_ROUNDS = 200_000


def db_path() -> Path:
    return Path(os.environ.get("SIMPLE_DB") or Path(__file__).with_name("paalaguard.db"))


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(db_path(), timeout=10, isolation_level=None)  # autocommit; explicit BEGIN below
    con.row_factory = sqlite3.Row
    return con


@contextmanager
def opened():
    con = connect()
    try:
        yield con
    finally:
        con.close()


def init() -> None:
    with opened() as con:
        con.executescript(SCHEMA)
        cols = {r["name"] for r in con.execute("PRAGMA table_info(farmers)")}
        if "language" not in cols:          # databases made before languages were added
            con.execute("ALTER TABLE farmers ADD COLUMN language TEXT NOT NULL DEFAULT 'en'")


def now() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


# ---------------- passwords and sessions ----------------
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ROUNDS)
    return f"{salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    salt_hex, digest_hex = stored.split("$", 1)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), PBKDF2_ROUNDS)
    return hmac.compare_digest(digest.hex(), digest_hex)


def new_session(farm_id: str) -> str:
    token = secrets.token_urlsafe(32)
    with opened() as con:
        con.execute("INSERT INTO sessions VALUES (?, ?, ?)", (token, farm_id, now()))
    return token


def session_farm(token: str | None) -> dict | None:
    if not token:
        return None
    with opened() as con:
        row = con.execute("SELECT f.* FROM sessions s JOIN farmers f ON f.farm_id = s.farm_id "
                          "WHERE s.token = ?", (token,)).fetchone()
    return dict(row) if row else None


def end_session(token: str | None) -> None:
    if token:
        with opened() as con:
            con.execute("DELETE FROM sessions WHERE token = ?", (token,))


# ---------------- farmers ----------------
class EmailTaken(Exception):
    pass


def create_farmer(*, email: str, password: str, name: str, place: str, lat: float, lon: float,
                  crop: str, sowing_date: str, irrigation: bool, livestock: bool, language: str = "en") -> str:
    farm_id = "F-WEB-" + secrets.token_hex(3).upper()
    try:
        with opened() as con:
            con.execute(
                "INSERT INTO farmers (farm_id, email, pw_hash, name, place, lat, lon, crop, sowing_date, "
                "irrigation, livestock, paused, created_at, language) VALUES (?,?,?,?,?,?,?,?,?,?,?,0,?,?)",
                (farm_id, email, hash_password(password), name, place, lat, lon, crop, sowing_date,
                 int(irrigation), int(livestock), now(), language))
    except sqlite3.IntegrityError as exc:
        raise EmailTaken(email) from exc
    return farm_id


def farmer_by_email(email: str) -> dict | None:
    with opened() as con:
        row = con.execute("SELECT * FROM farmers WHERE email = ?", (email,)).fetchone()
    return dict(row) if row else None


def all_farmers() -> list[dict]:
    with opened() as con:
        return [dict(r) for r in con.execute("SELECT * FROM farmers ORDER BY farm_id")]


def set_paused(farm_id: str, paused: bool) -> None:
    with opened() as con:
        con.execute("UPDATE farmers SET paused = ? WHERE farm_id = ?", (int(paused), farm_id))


def update_farmer(farm_id: str, farm: dict) -> None:
    """Edit my farm: name, address, location, crop, sowing date, irrigation, livestock."""
    with opened() as con:
        con.execute("UPDATE farmers SET name=?, place=?, lat=?, lon=?, crop=?, sowing_date=?, irrigation=?, livestock=? "
                    "WHERE farm_id=?", (farm["name"], farm["place"], farm["lat"], farm["lon"], farm["crop"],
                                         farm["sowing_date"], int(farm["irrigation"]), int(farm["livestock"]), farm_id))


def set_language(farm_id: str, language: str) -> None:
    with opened() as con:
        con.execute("UPDATE farmers SET language = ? WHERE farm_id = ?", (language, farm_id))


def as_farm(row: dict) -> dict:
    """A farmers row in the Farms shape the agent reads (docs/contracts.md §1.1 fields it uses)."""
    return {"farm_id": row["farm_id"], "name": row["name"], "lat": row["lat"], "lon": row["lon"],
            "district": row.get("place") or "", "crop": row["crop"], "sowing_date": row["sowing_date"],
            "irrigation": bool(row["irrigation"]), "livestock": bool(row["livestock"]),
            "offset": 0, "language": row.get("language") or "en", "paused": bool(row["paused"])}


# ---------------- runs and emails ----------------
def runs_for(farm_id: str, limit: int = 10) -> list[dict]:
    with opened() as con:
        rows = con.execute("SELECT item FROM runs WHERE farm_id = ? ORDER BY night_date DESC LIMIT ?",
                           (farm_id, limit)).fetchall()
    return [json.loads(r["item"]) for r in rows]


def log_email(farm_id: str, night_date: str, to_addr: str, subject: str, status: str) -> None:
    with opened() as con:
        con.execute("INSERT INTO emails (farm_id, night_date, to_addr, subject, status, at) "
                    "VALUES (?,?,?,?,?,?)", (farm_id, night_date, to_addr, subject, status, now()))


def unmark_sent(farm_id: str, night_date: str) -> None:
    """The email did not go out: clear sent, so a later check of the same night can try again."""
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT item FROM runs WHERE farm_id = ? AND night_date = ?",
                          (farm_id, night_date)).fetchone()
        if row:
            item = {**json.loads(row["item"]), "sent": False, "sent_at": None}
            con.execute("UPDATE runs SET item = ? WHERE farm_id = ? AND night_date = ?",
                        (json.dumps(item, ensure_ascii=False), farm_id, night_date))
        con.execute("COMMIT")
    finally:
        con.close()


def emails_for(farm_id: str, limit: int = 10) -> list[dict]:
    with opened() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM emails WHERE farm_id = ? ORDER BY id DESC LIMIT ?", (farm_id, limit))]


class SqliteStore:
    """The store interface the evening graph uses."""

    def get_farm(self, farm_id):
        with opened() as con:
            row = con.execute("SELECT * FROM farmers WHERE farm_id = ?", (farm_id,)).fetchone()
        return as_farm(dict(row)) if row else None

    def get_run(self, farm_id, night_date):
        with opened() as con:
            row = con.execute("SELECT item FROM runs WHERE farm_id = ? AND night_date = ?",
                              (farm_id, night_date)).fetchone()
        return json.loads(row["item"]) if row else None

    def recent_runs(self, farm_id, before_night, limit=3):
        with opened() as con:
            rows = con.execute("SELECT item FROM runs WHERE farm_id = ? AND night_date < ? "
                               "ORDER BY night_date DESC LIMIT ?", (farm_id, before_night, limit)).fetchall()
        return [json.loads(r["item"]) for r in rows]

    def put_run(self, item, only_if_not_sent=False):
        con = connect()
        try:
            con.execute("BEGIN IMMEDIATE")          # one writer at a time: at most one warning per night
            if only_if_not_sent:
                old = con.execute("SELECT item FROM runs WHERE farm_id = ? AND night_date = ?",
                                  (item["farm_id"], item["night_date"])).fetchone()
                if old and json.loads(old["item"]).get("sent"):
                    con.execute("ROLLBACK")
                    raise AlreadySent()
            con.execute("INSERT OR REPLACE INTO runs VALUES (?, ?, ?)",
                        (item["farm_id"], item["night_date"], json.dumps(item, ensure_ascii=False)))
            con.execute("COMMIT")
        finally:
            con.close()
