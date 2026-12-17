# Paala Guard – Contracts

Single source of truth for P1 (agent), P2 (AWS backend) and P3 (frontend + n8n).
**This file changes only by pull request.** Items marked **(proposed)** were not in the original brief; confirm or change them in review.

Region: `us-east-1`. All times are Asia/Kolkata (IST, `+05:30`). All dates are `YYYY-MM-DD`.

---

## 1. DynamoDB tables

All tables are on-demand. In boto3, numbers come back as `Decimal`.

### 1.1 Farms

| Attribute | Key | Type | Notes |
|---|---|---|---|
| `farm_id` | PK | S | e.g. `F-AGR-001`. ASCII, max 40 chars (see §5) |
| `chat_id` | | N | Telegram chat id. **Never returned by dashboard APIs** |
| `name` | | S | Farmer name |
| `lat` | | N | WGS84 |
| `lon` | | N | WGS84 |
| `district` | | S | e.g. `Agra` |
| `crop` | | S | `potato` \| `mustard` \| `chickpea` \| `tomato` \| `peas` \| `vegetables` \| `wheat` |
| `sowing_date` | | S | `YYYY-MM-DD` |
| `irrigation` | | BOOL | Needed for `IRR_EVENING` |
| `livestock` | | BOOL | Needed for `LIVESTOCK_IN` |
| `offset` | | N | Learned farm offset, clamped `-2..+2` |
| `language` | | S | `hi` |
| `paused` | | BOOL | `true` = no agent-started messages |

### 1.2 Runs

| Attribute | Key | Type | Notes |
|---|---|---|---|
| `farm_id` | PK | S | |
| `night_date` | SK | S | See §2 |
| `forecast_summary` | | M | `{min_temp_c, min_soil_temp_c, avg_cloud_pct, avg_wind_kmh, avg_dew_gap_c}` **(proposed field names)** |
| `rule_points` | | N | Raw rule points, before sensitivity |
| `rule_score` | | N | `rule_points × sensitivity + offset` |
| `rule_reasons` | | L(S) | e.g. `["min 2C","clear sky","calm wind"]` |
| `risk` | | S | `NONE` \| `WATCH` \| `WARN` (final, after LLM; the LLM may only raise it) |
| `advice_ids` | | L(S) | From AdviceLibrary |
| `llm_reasoning` | | S \| NULL | `null` if the LLM failed (rules-only) |
| `message_key_list` | | L(S) | Keys in `shared/strings_hi.json` used to build the message |
| `message_hi` | | S | Final Hindi text that was sent or would be sent |
| `sent` | | BOOL | At most one `true` per farm per `night_date` |
| `sent_at` | | S \| NULL | ISO 8601 with `+05:30` |
| `audio_key` | | S \| NULL | S3 key of the OGG/Opus voice note |

**GSI `by_night`**: PK `night_date`, projection ALL.

### 1.3 Feedback

| Attribute | Key | Type | Notes |
|---|---|---|---|
| `farm_id` | PK | S | |
| `night_date` | SK | S | The night being asked about (yesterday at 7:30 AM) |
| `frost_observed` | | BOOL \| NULL | `null` until answered |
| `action_taken` | | BOOL \| NULL | `null` until answered |
| `raw_reply` | | S \| NULL | Text, or button callback_data |
| `transcript` | | S \| NULL | Transcribe output for voice replies |
| `asked_count` | | N | Times the morning question was sent |

### 1.4 AdviceLibrary

| Attribute | Key | Type | Notes |
|---|---|---|---|
| `advice_id` | PK | S | `IRR_EVENING` \| `SMOKE_NW` \| `COVER_YOUNG` \| `LIVESTOCK_IN` \| `ASK_KVK` |
| `crops` | | L(S) | Crops this advice applies to; `["*"]` = all **(proposed)** |
| `requirements` | | L(S) | Subset of `["irrigation","livestock"]` (farm must have each) |
| `text_key` | | S | Key in `shared/strings_hi.json` |
| `source_url` | | S | Reference for the advice |

Non-chemical advice only. `ASK_KVK` is the fixed reply to any spray, medicine or dose question.

### 1.5 Checkpoints

| Attribute | Key | Type | Notes |
|---|---|---|---|
| `thread_id` | PK | S | `<farm_id>#<night_date>#<flow>`, flow = `onboard` \| `evening` \| `morning` |

All other attributes are owned by the LangGraph checkpointer (P1).

### 1.6 AudioCache

| Attribute | Key | Type | Notes |
|---|---|---|---|
| `message_hash` | PK | S | SHA-256 hex of `text_hi` **(proposed)** |
| `s3_key` | | S | S3 key of the cached OGG/Opus file |

---

## 2. Dates

| Term | Rule |
|---|---|
| `night_date` | The date of the **evening** a night starts. The risk window is 18:00 on `night_date` to 08:00 on `night_date + 1`, IST |
| Evening flow (16:30 IST) | `night_date` = today |
| Morning flow (07:30 IST) | `night_date` = **yesterday** |
| `DEMO_DATE` | `TBD` – filled in step T5b. It must be a real past frost night chosen from data. Never assume that a date had frost |

---

## 3. Endpoints

### 3.0 Auth

| Kind | Header | Used by |
|---|---|---|
| Internal | `X-Internal-Key: <value>`, value in Secrets Manager `paalaguard/internal` | n8n → `/agent/*`, `/voice/*` |
| Cognito JWT | `Authorization: Bearer <Cognito ID token>` | Dashboard → `/farms*`, `/backtest`, `/simulate/*` |
| Telegram | `X-Telegram-Bot-Api-Secret-Token` (the `secret_token` set in `setWebhook`, stored in Secrets Manager `paalaguard/telegram`) **(proposed)** | Telegram → `/telegram/webhook` |

Never put secrets in frontend env vars. Requests and responses are `Content-Type: application/json`.

### 3.1 Summary

| Method | Path | Owner | Auth | Sync/Async |
|---|---|---|---|---|
| POST | `/telegram/webhook` | P2 | Telegram secret | Sync (enqueues to SQS) |
| POST | `/agent/onboard` | P1 | X-Internal-Key | Sync |
| POST | `/agent/evening` | P1 | X-Internal-Key | Sync |
| POST | `/agent/morning` | P1 | X-Internal-Key | Sync |
| POST | `/agent/resume` | P1 | X-Internal-Key | Sync |
| POST | `/voice/speak` | P2 | X-Internal-Key | Sync |
| POST | `/voice/listen` | P2 | X-Internal-Key | Async (returns `job_id`) |
| GET | `/voice/listen/{job_id}` | P2 | X-Internal-Key | Sync (poll) |
| GET | `/farms?date=` | P2 | Cognito JWT | Sync |
| GET | `/farms/{id}/runs` | P2 | Cognito JWT | Sync |
| GET | `/backtest` | P2 | Cognito JWT | Sync |
| POST | `/simulate/evening?date=` | P2 | Cognito JWT | Async (202) |
| POST | `/simulate/reply` | P2 | Cognito JWT | Sync |

### 3.2 POST /telegram/webhook

Request: a raw Telegram [Update](https://core.telegram.org/bots/api#update) object.
The Lambda checks the secret header, puts the Update on SQS and returns at once. WF1 processes the queue.

Response `200`:
```json
{"ok": true}
```

### 3.3 POST /agent/onboard **(proposed shape)**

Request:
```json
{"chat_id": 123456789, "reply": "text or callback_data from the farmer"}
```
Response `200`:
```json
{"farm_id": "F-AGR-001", "done": false,
 "message": {"text_hi": "...", "button_keys": ["..."]}}
```
`done: true` means the Farms item is complete. Onboarding is multi-turn: later turns go through `/agent/resume` with `flow: "onboard"`. `chat_id` is allowed here because n8n is an internal caller.

### 3.4 POST /agent/evening

Request:
```json
{"farm_id": "F-AGR-001", "night_date": "DEMO_DATE"}
```
Response `200`:
```json
{"farm_id": "F-AGR-001", "night_date": "DEMO_DATE", "risk": "WARN",
 "rule_score": 10, "rule_reasons": ["min 2C", "clear sky", "calm wind"],
 "llm_reasoning": "...", "advice_ids": ["IRR_EVENING", "SMOKE_NW"],
 "send": true,
 "message": {"text_hi": "...", "button_keys": ["btn_ack", "btn_more"]}}
```
- `send` is `false` (and `message` is `null`) when `risk` is `NONE`, the farm is `paused`, or `Runs.sent` is already `true` for this `night_date`.
- If the LLM fails, `llm_reasoning` is `null`, the rules decide and `text_hi` comes from the fixed Hindi template.
- `button_keys` are keys in `shared/strings_hi.json`.

### 3.5 POST /agent/morning

Request (`night_date` = yesterday):
```json
{"farm_id": "F-AGR-001", "night_date": "DEMO_DATE"}
```
Response `200` **(proposed shape)**:
```json
{"farm_id": "F-AGR-001", "night_date": "DEMO_DATE", "send": true,
 "message": {"text_hi": "...", "button_keys": ["btn_frost_yes", "btn_frost_no"]}}
```

### 3.6 POST /agent/resume

Request:
```json
{"farm_id": "F-AGR-001", "night_date": "DEMO_DATE", "flow": "morning",
 "reply": "frost_yes|F-AGR-001|DEMO_DATE"}
```
`flow` = `onboard` \| `evening` \| `morning`. `reply` is the farmer's text, the transcript of a voice note, or the button callback_data.

Response `200` **(proposed shape)**:
```json
{"farm_id": "F-AGR-001", "night_date": "DEMO_DATE", "flow": "morning",
 "done": false,
 "message": {"text_hi": "...", "button_keys": ["btn_acted_yes", "btn_acted_no"]}}
```
`message` may be `null` when there is nothing to send.

### 3.7 POST /voice/speak

Request:
```json
{"text_hi": "..."}
```
Response `200`:
```json
{"audio_url": "https://...presigned...", "audio_key": "audio/<message_hash>.ogg", "cached": true}
```
The audio is Polly (Kajal, neural, hi-IN), converted to OGG/Opus by ffmpeg. `audio_url` is a presigned S3 GET URL. `cached` is `true` when the audio came from AudioCache.

### 3.8 POST /voice/listen

Request (`file_id` = Telegram voice `file_id`):
```json
{"file_id": "AwACAgUAAxkBAA..."}
```
Response `200`:
```json
{"job_id": "..."}
```

### 3.9 GET /voice/listen/{job_id}

Response `200`:
```json
{"status": "IN_PROGRESS", "text": null}
```
`status` = `IN_PROGRESS` \| `COMPLETED` \| `FAILED`. `text` is a string only when `COMPLETED`.

### 3.10 GET /farms?date=YYYY-MM-DD

`date` is a `night_date` (default: today). Never includes `chat_id`.

Response `200`:
```json
{"night_date": "DEMO_DATE",
 "farms": [
  {"farm_id": "F-AGR-001", "name": "Ramesh", "district": "Agra",
   "lat": 0, "lon": 0, "crop": "potato", "sowing_date": "YYYY-MM-DD",
   "irrigation": true, "livestock": false, "offset": 0, "paused": false,
   "risk": "WARN", "rule_score": 10, "sent": true}
 ]}
```
`risk`, `rule_score` and `sent` are `null` when no Runs item exists for that night.

### 3.11 GET /farms/{id}/runs

Response `200` (newest first; never includes `chat_id`):
```json
{"farm_id": "F-AGR-001",
 "runs": [
  {"night_date": "DEMO_DATE", "forecast_summary": {}, "rule_points": 10,
   "rule_score": 10, "rule_reasons": [], "risk": "WARN", "advice_ids": [],
   "llm_reasoning": "...", "message_hi": "...", "sent": true,
   "sent_at": "YYYY-MM-DDT16:31:00+05:30", "audio_key": "...",
   "feedback": {"frost_observed": true, "action_taken": true} }
 ]}
```
`feedback` is `null` if there is no Feedback item **(proposed join)**.

### 3.12 GET /backtest **(proposed shape)**

Response `200`:
```json
{"from": "YYYY-MM-DD", "to": "YYYY-MM-DD",
 "results": [
  {"farm_id": "F-AGR-001", "night_date": "YYYY-MM-DD", "risk": "WARN",
   "rule_score": 10, "observed_min_temp_c": 1.2, "frost": true}
 ],
 "summary": {"tp": 0, "fp": 0, "fn": 0, "tn": 0}}
```
P1 defines how `frost` is judged from Historical Weather data in `agent/` before the backtest goes in.

### 3.13 POST /simulate/evening?date=YYYY-MM-DD

Runs the evening flow for all farms for that `night_date`, in the background.

Response `202`:
```json
{"accepted": true, "night_date": "DEMO_DATE"}
```

### 3.14 POST /simulate/reply

Request:
```json
{"farm_id": "F-AGR-001", "night_date": "DEMO_DATE", "reply": "frost_yes|F-AGR-001|DEMO_DATE"}
```
Response `200`: same shape as `/agent/resume` **(proposed)**.

---

## 4. FarmRunState (LangGraph state, P1)

| Field | Type | Notes |
|---|---|---|
| `farm_id` | str | |
| `night_date` | str | `YYYY-MM-DD` |
| `farm` | dict | The Farms item |
| `crop_stage` | str | `vegetative` \| `flowering` \| `pod`, worked out by P1 from `sowing_date` |
| `sensitivity` | float | See table below |
| `forecast` | dict | Open-Meteo hourly data for the 18:00–08:00 window |
| `rule_points` | int | |
| `rule_score` | float | |
| `rule_reasons` | list[str] | |
| `risk` | str | `NONE` \| `WATCH` \| `WARN` |
| `llm_reasoning` | str \| None | |
| `advice_ids` | list[str] | |
| `message_hi` | str \| None | |
| `send` | bool | |

Sensitivity:

| Crop / stage | Sensitivity |
|---|---|
| potato | 1.0 |
| mustard, chickpea – flowering or pod | 1.0 |
| tomato, peas, vegetables | 1.0 |
| mustard, chickpea – vegetative | 0.7 |
| wheat | 0.3 |

Rules (hourly, 18:00 on `night_date` to 08:00 next day, IST):

| Condition | Points |
|---|---|
| min `temperature_2m` ≤ 2 °C | +3 |
| else min `temperature_2m` ≤ 4 °C | +2 |
| min `soil_temperature_0cm` ≤ 1 °C | +2 |
| avg `cloud_cover` < 20 % | +2 |
| avg `wind_speed_10m` < 7 km/h | +2 |
| avg (`temperature_2m` − `dew_point_2m`) ≤ 2 °C | +1 |

`rule_score = rule_points × sensitivity + offset` (offset clamped −2..+2).
Bands: `< 4` NONE, `4 – <7` WATCH, `≥ 7` WARN. The LLM may raise risk, never lower it.

---

## 5. Telegram callback_data

Format: `<action>|<farm_id>|<night_date>`. Hard limit: **64 bytes**.

| Action | Example | Bytes |
|---|---|---|
| `ack` | `ack\|F-AGR-001\|2026-12-18` | 24 |
| `more` | `more\|F-AGR-001\|2026-12-18` | 25 |
| `frost_yes` | `frost_yes\|F-AGR-001\|2026-12-18` | 30 |
| `frost_no` | `frost_no\|F-AGR-001\|2026-12-18` | 29 |
| `acted_yes` | `acted_yes\|F-AGR-001\|2026-12-18` | 30 |
| `acted_no` | `acted_no\|F-AGR-001\|2026-12-18` | 29 |

The longest action plus two `|` and the date is 21 bytes, so `farm_id` must be ≤ 40 ASCII chars. Always call `answerCallbackQuery` for every button tap.

---

## 6. Seed farms

| farm_id | Farmer | District, State | Crop | Notes | lat | lon |
|---|---|---|---|---|---|---|
| F-AGR-001 | Ramesh | near Agra, UP | potato | | TBD (T5) | TBD (T5) |
| F-HIS-002 | Sunita | Hisar, Haryana | mustard | no irrigation | TBD (T5) | TBD (T5) |
| F-BAT-003 | Gurpreet | Bathinda, Punjab | wheat | | TBD (T5) | TBD (T5) |
| F-MZF-004 | TBD | Muzaffarpur, Bihar | potato | | TBD (T5) | TBD (T5) |
| F-JAI-005 | TBD | Jaipur, Rajasthan | chickpea | | TBD (T5) | TBD (T5) |

---

## 7. Error format

Every non-2xx response body:
```json
{"error": "short English message", "fallback": false}
```

| Status | When |
|---|---|
| 400 | Bad or missing input |
| 401 / 403 | Missing or wrong X-Internal-Key / JWT / Telegram secret |
| 404 | Unknown `farm_id` or `job_id` |
| 500 | Internal error |

`fallback: true` means the fail-safe path already ran (rules decided, fixed Hindi template), so the caller must not retry the send.

---

## 8. Time limits

| Rule | Value |
|---|---|
| Every synchronous endpoint answers within | **25 s** (API Gateway HTTP API hard limit is 30 s) |
| Slower work | Async: return `202` or a `job_id` and let the caller poll |
| Async endpoints | `POST /voice/listen`, `POST /simulate/evening` |
