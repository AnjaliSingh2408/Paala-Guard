# Paala Guard – Contracts

Single source of truth for P1 (agent), P2 (AWS backend) and P3 (frontend + n8n).
**This file changes only by pull request.** Items marked **(proposed)** were not in the original brief; confirm or change them in review.

**Changelog (template review PR):** the unused AdviceLibrary table is removed. The advice library is the bundled file `agent/paalaguard/data/advice_library.json` (§1.4), and `seed_tables.py` seeds only Farms.

**Changelog (backtest PR):** `/backtest` file shape (§3.12): one file per district, per-crop counts `caught`/`missed`/`false_alarms`/`quiet_ok`, ERA5 truth labelled as a reanalysis proxy.

**Changelog (demo control PR):** `/simulate/evening` and `/simulate/reply` built (§3.13–3.14); WF2 accepts an optional `farm_ids` list; `scripts/reset_demo.py` resets the demo nights.

**Changelog (morning + sign-up PR):**
- **Runs:** `crop_stage`, `sensitivity` and `offset` (already written by the evening graph and returned by `/farms/{id}/runs`).
- **Farms:** `onboarding`, `onboard_date`, `onboarded_at`. Farms still in sign-up are skipped by `/internal/farms-for-run` and `/farms`.
- **Feedback:** `no_reply`, `offset_applied`, `offset_change`, `offset_after`, `offset_reason`, `updated_at`. The learning rules are in §4.1.
- **`/agent/onboard`:** now takes every inbound message from a chat and finds the farm by `chat_id`. New chats get sign-up; known farms get their open morning question. The response gains `night_date`.
- **`/agent/morning`:** a second ask at 10:00, then a close as `no_reply`. New response fields: `asked_count`, `held`, `closed`.
- **`/agent/evening`:** during quiet hours it decides and logs but does not send (`held: "quiet_hours"`). It also closes last night's unanswered morning question.
- **Callback actions:** new `crop_<crop>`, `sow_yes`/`sow_no`, `irr_yes`/`irr_no` (§5).
- **Schedules:** new `cron(0 10 * * ? *)` that runs WF3 again (second ask).
- **Quiet hours** 21:00–07:00 IST (§8).

**Changelog (earlier PR):**
- **Tables:** Checkpoints now uses the `langgraph-checkpoint-aws` PK/SK key layout. Runs gains `morning_followup`, and AdviceLibrary gains `title_en`, with keys `adv_*` and `ask_kvk`.
- **Messages:** every message now carries `buttons[{key, text_hi, action}]`.
- **Voice:** `/voice/speak` takes an optional `chat_id` (and then sends the voice note itself). Both `/voice/*` routes answer HTTP 200 with `fallback:true` on failure.
- **New routes:** `/internal/*` for n8n, the n8n webhooks, and the schedules.
- **Secrets:** `n8n_webhook_secret` is in `paalaguard/internal`.
- **Data:** seed farms now have lat/lon, and DEMO_DATE comes from `shared/seed/demo.json`.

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
| `onboarding` | | BOOL | `true` while sign-up is not finished (no lat/lon/crop yet). Such farms get no agent-started messages and are not shown on the dashboard |
| `onboard_date` | | S | `YYYY-MM-DD` the sign-up started; part of the sign-up `thread_id` |
| `onboarded_at` | | S \| NULL | ISO 8601 with `+05:30` |

Sign-up farms get a random `farm_id` `F-TG-XXXXXX` (never derived from `chat_id`).

### 1.2 Runs

| Attribute | Key | Type | Notes |
|---|---|---|---|
| `farm_id` | PK | S | |
| `night_date` | SK | S | See §2 |
| `forecast_summary` | | M | `{min_temp_c, min_soil_temp_c, avg_cloud_pct, avg_wind_kmh, avg_dew_gap_c}` **(proposed field names)** |
| `crop_stage` | | S | `vegetative` \| `flowering` \| `pod` that night |
| `sensitivity` | | N | Crop sensitivity that night (§4); the learning rules use it |
| `offset` | | N | Farm offset used in `rule_score` that night |
| `rule_points` | | N | Raw rule points, before sensitivity |
| `rule_score` | | N | `rule_points × sensitivity + offset` |
| `rule_reasons` | | L(S) | e.g. `["min 2C","clear sky","calm wind"]` |
| `risk` | | S | `NONE` \| `WATCH` \| `WARN` (final, after LLM; the LLM may only raise it) |
| `advice_ids` | | L(S) | From the advice library (§1.4) |
| `llm_reasoning` | | S \| NULL | `null` if the LLM failed (rules-only) |
| `message_key_list` | | L(S) | Keys in `shared/strings_hi.json` used to build the message |
| `message_hi` | | S | Final Hindi text that was sent or would be sent |
| `sent` | | BOOL | At most one `true` per farm per `night_date` |
| `sent_at` | | S \| NULL | ISO 8601 with `+05:30` |
| `audio_key` | | S \| NULL | S3 key of the OGG/Opus voice note. If null, the dashboard derives `audio/<sha256(message_hi)>.ogg` |
| `morning_followup` | | BOOL | `true` when risk is WATCH or WARN: WF3 asks the morning question |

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
| `asked_count` | | N | Times the morning question was sent (1 at 07:30, 2 after the 10:00 second ask) |
| `no_reply` | | BOOL | `true` = still no answer after the second ask (closed; no offset change) |
| `offset_applied` | | BOOL | The learning rule ran for this night (it runs once) |
| `offset_change` | | N | `-1`, `0` or `+1` |
| `offset_after` | | N | Farm offset after this night |
| `offset_reason` | | S | e.g. `frost on a WATCH night`, `3 WARN nights without frost`, `no reply` |
| `updated_at` | | S | ISO 8601 with `+05:30` |

`transcript` is not filled yet: n8n sends voice transcripts as plain `reply` text.

### 1.4 AdviceLibrary (a file, not a table)

`agent/paalaguard/data/advice_library.json`, bundled into the agent image and read by the dashboard at build time. There is no DynamoDB table: nothing read one, so it was removed from the stack. Each entry has:

| Field | Key | Type | Notes |
|---|---|---|---|
| `advice_id` | PK | S | `IRR_EVENING` \| `SMOKE_NW` \| `COVER_YOUNG` \| `LIVESTOCK_IN` \| `ASK_KVK` |
| `title_en` | | S | Short English title (dashboard, LLM prompt) |
| `crops` | | L(S) | Crops this advice applies to; `["*"]` = all |
| `requirements` | | L(S) | Subset of `["irrigation","livestock"]` (farm must have each) |
| `text_key` | | S | Key in `shared/strings_hi.json`: `adv_<ADVICE_ID>`, or `ask_kvk` |
| `source_url` | | S \| NULL | Reference for the advice (`null` for `ASK_KVK`) |

Non-chemical advice only. `ASK_KVK` is the fixed reply to any spray, medicine or dose question; it is never chosen as frost advice. At most 2 advice items per warning.

### 1.5 Checkpoints

Table `<stack>-LangGraphCheckpoints`, written by **langgraph-checkpoint-aws** (`DynamoDBSaver`, compressed, no S3 offload).

| Attribute | Key | Type | Notes |
|---|---|---|---|
| `PK` | PK | S | Set by the package; contains `thread_id` = `<farm_id>#<night_date>#<flow>`, flow = `onboard` \| `evening` \| `morning` |
| `SK` | SK | S | Set by the package |
| `ttl` | | N | Expiry (epoch seconds), 30 days |

All other attributes are owned by the package (P1). An evening run writes ~120 small items (largest ~4 KB).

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
| `DEMO_DATE` | Stored in `shared/seed/demo.json` (`{"demo_date", "why"}`), picked with `scripts/find_demo_nights.py --pick`. It must be a real past frost night chosen from data (Historical Forecast WARN + ERA5 check). Never assume that a date had frost. `/agent/*` accepts the literal `"DEMO_DATE"` and resolves it from that file |

---

## 3. Endpoints

### 3.0 Auth

| Kind | Header | Used by |
|---|---|---|
| Internal | `X-Internal-Key: <internal_key>` from Secrets Manager `paalaguard/internal` | n8n → `/agent/*`, `/voice/*`, `/internal/*` |
| Cognito JWT | `Authorization: Bearer <Cognito ID token>` (HTTP API JWT authorizer) | Dashboard → `/farms*`, `/backtest`, `/simulate/*` |
| Telegram | `X-Telegram-Bot-Api-Secret-Token` = `webhook_secret` in `paalaguard/telegram` (set by `scripts/set_telegram_webhook.sh`) | Telegram → `/telegram/webhook` |
| n8n webhooks | `X-N8N-Secret` = `n8n_webhook_secret` in `paalaguard/internal` | telegram-worker, trigger_n8n → n8n WF1/WF2/WF3 |

Never put secrets in frontend env vars. Requests and responses are `Content-Type: application/json`. **`chat_id` appears only on internal routes**, never on dashboard routes.

#### Message object (all `/agent/*` replies)
```json
{"text_hi": "...", "button_keys": ["btn_yes", "btn_no"],
 "buttons": [{"key": "btn_yes", "text_hi": "हाँ", "action": "frost_yes"},
             {"key": "btn_no",  "text_hi": "नहीं", "action": "frost_no"}]}
```
n8n builds `callback_data = <action>|<farm_id>|<night_date>` (§5) and uses `text_hi` as the button label. n8n never stores Hindi text.

### 3.1 Summary

| Method | Path | Owner | Auth | Sync/Async |
|---|---|---|---|---|
| GET | `/health` | P2 | none | Sync |
| POST | `/telegram/webhook` | P2 | Telegram secret | Sync (enqueues to SQS) |
| ANY | `/agent/{proxy+}`: `onboard`, `evening`, `morning`, `resume` | P1 | X-Internal-Key | Sync (≤ 25 s; graph budget 20 s per call) |
| POST | `/voice/speak` | P2 | X-Internal-Key | Sync |
| POST | `/voice/listen` | P2 | X-Internal-Key | Async (returns `job_id`) |
| GET | `/voice/listen/{job_id}` | P2 | X-Internal-Key | Sync (poll) |
| GET | `/internal/farms-for-run` | P2 | X-Internal-Key | Sync |
| GET | `/internal/runs?night_date=` | P2 | X-Internal-Key | Sync |
| GET | `/farms?date=` | P2 | Cognito JWT | Sync |
| GET | `/farms/{id}/runs` | P2 | Cognito JWT | Sync |
| GET | `/backtest` | P2 | Cognito JWT | Sync (newest `backtest/*.json`) |
| POST | `/simulate/evening?date=` | P2 | Cognito JWT | Async (202): starts WF2 |
| POST | `/simulate/reply` | P2 | Cognito JWT | Sync (calls `/agent/resume`, ≤ 25 s) |

n8n webhooks (header `X-N8N-Secret`, all answer at once):

| Webhook | Called by | Body |
|---|---|---|
| `POST /webhook/wf1-inbound` | telegram-worker Lambda (from SQS) | one Telegram Update |
| `POST /webhook/wf2-evening` | trigger_n8n: schedule `cron(30 16 * * ? *)` Asia/Kolkata, and `/simulate/evening` | `{}` or `{"night_date": "YYYY-MM-DD", "farm_ids": [...]}` (defaults: today IST, all farms) |
| `POST /webhook/wf3-morning` | trigger_n8n, schedules `cron(30 7 * * ? *)` and `cron(0 10 * * ? *)` Asia/Kolkata | `{}` or `{"night_date": "YYYY-MM-DD"}` (default: yesterday IST). The 10:00 run is the second ask: the agent sends only to farms that have not answered |

Schedules: EventBridge Scheduler → `trigger_n8n` Lambda (Scheduler cannot call HTTP URLs). 2 delivery retries + 2 async-invoke retries, then SQS `<stack>-schedules-dlq`.

### 3.2 POST /telegram/webhook

Request: a raw Telegram [Update](https://core.telegram.org/bots/api#update) object.
The Lambda checks the secret header, puts the Update on SQS and returns at once. WF1 processes the queue.

Response `200`:
```json
{"ok": true}
```

### 3.3 POST /agent/onboard

Every inbound text, voice transcript or location from a chat. The agent finds the farm by `chat_id`, so n8n does not need to know who the chat is.

Request (`reply` is the text, the transcript, or `location:<lat>,<lon>` for a Telegram location):
```json
{"chat_id": 123456789, "reply": "location:29.1492,75.7217"}
```
Response `200`:
```json
{"farm_id": "F-TG-7KQ2MZ", "night_date": "2026-12-19", "done": false,
 "message": {"text_hi": "...", "button_keys": ["crop_potato", "..."],
             "buttons": [{"key": "crop_potato", "text_hi": "आलू", "action": "crop_potato"}, "..."]}}
```
- **New chat:** a farm is created (`onboarding: true`) and sign-up starts. Steps: location → crop (7 buttons) → sowing date (text or voice, read back for yes/no) → irrigation (yes/no) → `done: true`.
- **Farm in sign-up:** the reply goes to the next step. `night_date` = `onboard_date`. n8n uses it in `callback_data`.
- **Known farm:** the reply answers this morning's open question (`night_date` = yesterday). If none is open, the reply is `thanks`.
- `stop`/`start`/`delete` commands and spray questions work here as well (§3.6).
- `chat_id` is allowed here because n8n is an internal caller. It is never in a response.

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
- `send` is `false` (and `message` is `null`) when `risk` is not `WARN`, the farm is `paused`, or `Runs.sent` is already `true` for this `night_date` (at most one warning per farm per night).
- `message.buttons` actions: `ack`, `more`.
- Weather unavailable: `risk` `WATCH`, `rule_reasons` `["weather unavailable"]`, `send: true` with the fixed `fallback_weather` text and no buttons.
- If the LLM fails, `llm_reasoning` is `null`, the rules decide and `text_hi` comes from the fixed Hindi template.
- `button_keys` are keys in `shared/strings_hi.json`.
- **Quiet hours** (21:00–07:00 IST): the run is logged, `send` is `false` and `held` is `"quiet_hours"`. `Runs.sent` stays `false`, so a later call can still send.
- It also closes last night's morning question as `no_reply` if it was asked twice and never answered.

### 3.5 POST /agent/morning

Request (`night_date` = yesterday):
```json
{"farm_id": "F-AGR-001", "night_date": "DEMO_DATE"}
```
Response `200` **(proposed shape)**:
```json
{"farm_id": "F-AGR-001", "night_date": "DEMO_DATE", "send": true, "asked_count": 1,
 "message": {"text_hi": "...", "button_keys": ["btn_yes", "btn_no"],
             "buttons": [{"key": "btn_yes", "text_hi": "हाँ", "action": "frost_yes"},
                         {"key": "btn_no", "text_hi": "नहीं", "action": "frost_no"}]}}
```
| Call | Result |
|---|---|
| First call (07:30) | Starts the morning graph, `send: true`, `asked_count: 1` |
| Second call (10:00), no answer yet | Same question again, `send: true`, `asked_count: 2` |
| Second call, already answered (fully or partly) | `send: false` |
| Any later call, still no answer | Closes the thread as `no_reply`, `send: false`, `closed: "no_reply"` |
| Farm `paused` or `onboarding` | `send: false` |
| Quiet hours | `send: false`, `held: "quiet_hours"` |

Graph: `ask_followup → interrupt → parse_reply → update_memory → adjust_farm_offset → thank`. `thread_id` = `<farm_id>#<night_date>#morning`.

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
 "message": {"text_hi": "...", "button_keys": ["btn_yes", "btn_no"],
             "buttons": [{"key": "btn_yes", "text_hi": "हाँ", "action": "acted_yes"},
                         {"key": "btn_no", "text_hi": "नहीं", "action": "acted_no"}]}}
```
`message` may be `null` when there is nothing to send. Replies are answered at any hour (quiet hours apply only to messages the agent starts).
- `reply: ""` (a voice note that could not be understood) returns the `voice_retry` text.
- Spray/medicine/dose words in any reply return the fixed `ask_kvk` text and do not move any flow forward.
- **Commands, in every flow:** `cmd_stop` sets `paused: true` (`paused` text), and `cmd_start` sets it back (`resumed` text). `cmd_delete` deletes the farm's Farms, Runs and Feedback items and its LangGraph threads (`deleted` text).
- **Morning replies:** buttons (`frost_*`, `acted_*`), yes/no words, or free Hindi/Hinglish text read by Bedrock into `{"frost_observed": true|false|null, "action_taken": true|false|null}`. An unclear answer repeats the question with the `use_buttons` text. Bedrock failing counts as unclear.
- **Farm in sign-up:** the reply goes to sign-up whatever `flow` says, and the response has `flow: "onboard"` and `night_date` = `onboard_date`. WF1 sends sign-up button taps here with `flow: "morning"`.

### 3.7 POST /voice/speak

Request (`chat_id` optional):
```json
{"text_hi": "...", "chat_id": 123456789}
```
Response `200`:
```json
{"audio_url": "https://...presigned...", "audio_key": "audio/<sha256(text_hi)>.ogg", "cached": true,
 "sent": true, "sent_by": "url"}
```
- Polly (Kajal, neural, hi-IN) → ffmpeg → OGG/Opus mono 32 kbit/s. `cached` = from AudioCache.
- With `chat_id`, the Lambda sends the voice note with Telegram `sendVoice` (by URL, else by upload). `sent` and `sent_by` (`url` \| `upload` \| `none`) are present only when `chat_id` is given.
- Polly/ffmpeg/storage failure: **HTTP 200** `{"error": "...", "fallback": true}`, so n8n sends text only. WF2 always sends the text with its buttons after this call, and it is the only message when the voice is missing (`fallback: true`, `sent: false`, or no answer). See `n8n/README.md` → WF2.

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
`status` = `IN_PROGRESS` \| `COMPLETED` \| `FAILED`. `text` is a string only when `COMPLETED`. Transcribe runs as a batch job (`hi-IN`, `ogg`); audio and transcripts under `audio-in/` expire after 30 days.

Telegram download, Transcribe or S3 failure on either route: **HTTP 200** `{"error": "...", "fallback": true}`. n8n polls every 5 s, up to 8 times, then sends `reply: ""` to the agent (→ `voice_retry`).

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
Each run also has `audio_url` (presigned, 1 h; `null` if there is no voice note or it expired). `feedback` is `null` if there is no Feedback item. At most 30 runs.

### 3.12 GET /backtest

Returns the newest `s3://<AudioBucket>/backtest/*.json` as is, or `{}` if there is none. The files are written by `scripts/run_backtest.py` (logic in `agent/paalaguard/backtest.py`, P1), one per district: `backtest/<district>.json`.

**Truth is a reanalysis proxy, not field observations.** "Frost" here means ERA5 (Open-Meteo Historical Weather API) minimum `temperature_2m` from 18:00 to 08:00 IST ≤ 2 °C. ERA5 is a ~25–30 km grid of air temperature at 2 m. Ground frost can form above that, and a field can differ from its grid cell. Every screen and file that shows these numbers says so.

**Prediction:** the Historical Forecast API (same hourly fields as the agent) → rule score with offset 0, for potato (sensitivity 1.0) and wheat (0.3). Predicted frost = **WARN**; WATCH counts as not warned. The Historical Forecast API is stitched from the first hours of past model runs, so it is closer to what happened than a real 16:30 forecast would be.

Response `200`:
```json
{"district": "Agra", "period": {"from": "2025-12-01", "to": "2026-02-28"},
 "truth_source": "Open-Meteo Historical Weather API (ERA5): minimum temperature_2m 18:00-08:00 IST <= 2 C (reanalysis proxy, not field observations)",
 "truth_label": "reanalysis proxy, not field observations",
 "prediction_source": "Open-Meteo Historical Forecast API, ...; rule score with offset 0; WARN = predicted frost",
 "crops": {"potato": 1.0, "wheat": 0.3},
 "location": {"lat": 27.1523, "lon": 77.8647},
 "nights": 90,
 "caught": {"potato": 4, "wheat": 0},
 "missed": {"potato": 2, "wheat": 6},
 "false_alarms": {"potato": 3, "wheat": 0},
 "quiet_ok": {"potato": 81, "wheat": 84},
 "skipped_nights": [],
 "per_night": [{"night_date": "2026-01-11", "crop": "potato", "score": 8.0, "risk": "WARN",
                "era5_min_c": 1.6, "proxy_frost": true, "outcome": "caught"}]}
```
- `caught` = WARN and proxy frost; `missed` = not WARN and proxy frost; `false_alarms` = WARN and no proxy frost; `quiet_ok` = neither. The counts are per crop.
- `nights` counts nights with data in both sources. Nights missing either are in `skipped_nights`.
- With offset 0, wheat scores at most 10 × 0.3 = 3.0, so it is never WARN, and every proxy frost night is `missed` for wheat. That is by design: wheat tolerates light frost.
- The numbers in the example are made up.

### 3.13 POST /simulate/evening?date=YYYY-MM-DD

Starts the evening flow (n8n WF2) for that `night_date` in the background. Optional body `{"farm_ids": ["F-AGR-001", ...]}` (1–50 known farm ids) limits the run to those farms.

The Lambda invokes `trigger_n8n` asynchronously with `{"url": ".../webhook/wf2-evening", "body": {"night_date", "farm_ids"?}}`. It never calls the agent itself: WF2 calls `/agent/evening` once per farm, so the agent runs only once per farm.

Response `202`:
```json
{"accepted": true, "night_date": "2026-01-11", "farm_ids": null}
```
- `farm_ids` is the sorted list that was sent, or `null` for all farms.
- `quiet_hours: true` is added between 21:00 and 07:00 IST: the agent logs the decisions but holds the messages (§3.4).

Errors:
- `400`: the date is not `YYYY-MM-DD`, not a real date, or more than 7 days ahead; or `farm_ids` is not a list of farm ids.
- `404`: one of the `farm_ids` does not exist.

### 3.14 POST /simulate/reply

Acts as the farmer for the demo. It calls `POST /agent/resume` on the same API (X-Internal-Key) and adds the farm's offset after the reply.

Request (`flow` is optional: `ack`/`more` replies → `evening`, anything else → `morning`):
```json
{"farm_id": "F-AGR-001", "night_date": "DEMO_DATE", "reply": "frost_yes|F-AGR-001|DEMO_DATE"}
```
Response `200`: the `/agent/resume` response plus `offset` and `farm_deleted`:
```json
{"farm_id": "F-AGR-001", "night_date": "2026-01-11", "flow": "morning", "done": false,
 "message": {"text_hi": "...", "button_keys": ["btn_yes", "btn_no"], "buttons": ["..."]},
 "offset": 1, "farm_deleted": false}
```
- `offset` is `null` and `farm_deleted` is `true` when the reply was the delete command.
- `night_date` may be `YYYY-MM-DD` or `"DEMO_DATE"`; `reply` is at most 500 characters.

Errors:
- `400`/`404`: from the checks or from the agent.
- `502 {"error", "fallback": true}`: the agent did not answer.

### 3.15 GET /internal/farms-for-run

Auth: X-Internal-Key. For n8n WF2/WF3. **Includes `chat_id`.** Skips paused farms and farms without `chat_id`.

| Query | Result |
|---|---|
| none | all such farms (WF2) |
| `?night_date=YYYY-MM-DD&risk=WARN,WATCH` | only farms whose Run for that night has one of those risks (WF3) |

Response `200`: a JSON **array**. n8n turns it into one item per farm.
```json
[{"farm_id": "F-AGR-001", "chat_id": 123456789, "name": "Ramesh", "district": "Agra",
  "crop": "potato", "language": "hi", "paused": false}]
```

### 3.16 GET /internal/runs?night_date=YYYY-MM-DD

Auth: X-Internal-Key. That night's Runs (GSI `by_night`), each with the farm's `chat_id`, `name` and `paused`. Response `200`: JSON array of Run items.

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

### 4.1 Learning the farm offset (`agent/paalaguard/learning.py`)

It runs once per farm and night, after the morning answer.

| Answer | Change |
|---|---|
| Frost observed on a WATCH or NONE night | offset **+1**, and the reply starts with `learn_earlier` |
| Three WARN nights in a row (consecutive dates), each `frost_observed: false` | offset **−1**, but never below 0 for sensitivity 1.0 crops. Nights already used for a −1 do not count again |
| No reply after the second ask | `no_reply: true`, no change |
| Anything else (frost on a WARN night, no frost on NONE/WATCH, unclear) | no change |

The offset is always clamped to −2..+2. Sensitivity is taken from that night's Run.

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
| `crop_<crop>` | `crop_vegetables\|F-TG-7KQ2MZ\|2026-12-19` | 38 |
| `sow_yes` / `sow_no` | `sow_yes\|F-TG-7KQ2MZ\|2026-12-19` | 30 |
| `irr_yes` / `irr_no` | `irr_yes\|F-TG-7KQ2MZ\|2026-12-19` | 30 |

The longest action (`crop_vegetables`, 15) plus two `|` and the date is 27 bytes, so `farm_id` must be ≤ 37 ASCII chars (sign-up ids are 11). Always call `answerCallbackQuery` for every button tap.

The action comes from `message.buttons[i].action` (§3.0). WF1 sends `ack`/`more` to `/agent/resume` with flow `evening`, and `frost_*`/`acted_*` with flow `morning`.

---

## 6. Seed farms

Source: `shared/seed/farms.json` (sowing dates in the 2025 rabi season; coordinates approximate, check on a map).

| farm_id | Farmer | District, State | Crop | Notes | lat | lon |
|---|---|---|---|---|---|---|
| F-AGR-001 | Ramesh | near Agra, UP | potato |  | 27.1523 | 77.8647 |
| F-HIS-002 | Sunita | Hisar, Haryana | mustard | no irrigation, livestock | 29.2047 | 75.6553 |
| F-BAT-003 | Gurpreet | Bathinda, Punjab | wheat |  | 30.2651 | 74.8703 |
| F-MZF-004 | TBD | Muzaffarpur, Bihar | potato |  | 26.0554 | 85.3302 |
| F-JAI-005 | TBD | Jaipur, Rajasthan | chickpea | no irrigation | 26.6807 | 75.9296 |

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

**Exception:** `/voice/speak` and `/voice/listen*` answer **HTTP 200** with `{"error": "...", "fallback": true}` when Polly, ffmpeg, Telegram or Transcribe fails, so n8n can carry on with text or buttons.

---

## 8. Time limits

| Rule | Value |
|---|---|
| Every synchronous endpoint answers within | **25 s** (API Gateway HTTP API hard limit is 30 s) |
| Slower work | Async: return `202` or a `job_id` and let the caller poll |
| Async endpoints | `POST /voice/listen`, `POST /simulate/evening` |
| Quiet hours | 21:00–07:00 IST, only for messages the agent starts (evening warning, morning question). Replies are always sent |
