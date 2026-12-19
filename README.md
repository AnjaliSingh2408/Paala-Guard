# Paala Guard (Sard Kavach)

Paala Guard is a frost-alert agent for smallholder farmers in India, built for Winter Hacks (AWS). *Paala* (पाला) is Hindi for frost. Every evening the agent checks the night forecast for each registered farm, works out the frost risk for that farm's crop and stage, and sends a Hindi warning on Telegram, as text with two buttons and as a voice note, with simple steps to protect the crop. The next morning it asks the farmer whether frost came and whether they acted, and uses the answer to adjust that farm's warning threshold. Admins use a web dashboard to see each farm's risk and why.

## The problem

A frost night can damage winter crops such as potato, mustard and chickpea. Farmers often hear about frost too late, or not in a form they can use. Paala Guard turns the local forecast into one short, crop-specific Hindi message, sent before the cold night, and learns from the farmer's own reports.

## How it works end to end

1. **Sign-up (Telegram):** a new chat is guided through location → crop → sowing date (read back for confirmation) → irrigation. The farm is saved in DynamoDB.
2. **Evening run (16:30 IST):** EventBridge Scheduler starts the trigger Lambda, which calls n8n **WF2**. WF2 gets the farm list from `GET /internal/farms-for-run` (farms that signed up in Telegram included; paused and sign-up farms skipped) and calls `POST /agent/evening` once per farm.
3. **The agent decides:** Open-Meteo night forecast → rule points → crop-stage sensitivity and the farm's learned offset → risk band. Bedrock may only raise the risk. On WARN it picks allowed advice and builds a fixed Hindi message, checked by the code guard (and Bedrock Guardrails when configured). At most one warning per farm per night.
4. **Delivery:** WF2 sends the voice note (`/voice/speak`: Polly Kajal, Hindi) and the text with **ack / more** buttons. If the voice fails, the text is still sent.
5. **Morning follow-up (07:30 and 10:00 IST):** n8n **WF3** asks farms whose run was WARN or WATCH whether frost came. Answers (buttons, yes/no words or free text) go through WF1 to `/agent/onboard` or `/agent/resume`, are saved in Feedback, and update the farm's offset.
6. **Dashboard:** admins sign in with Cognito (email) and see the farms on a map, each farm's Why panel (forecast, rule points, advice, message, history, feedback), the Demo control page and the Backtest page.
7. **Monitoring:** WF4 alerts the team group when a workflow fails; CloudWatch alarms and the 17:30 admin summary go to SNS.

Quiet hours (21:00–07:00 IST) hold only messages the agent starts; farmer replies are always answered.

## Risk rules

Rule points for the night window (`agent/paalaguard/rules.py`):

| Condition | Points |
|---|---|
| Minimum air temperature ≤ 2 °C (≤ 4 °C: 2 points) | 3 |
| Minimum soil temperature (0 cm) ≤ 1 °C | 2 |
| Average cloud cover < 20 % | 2 |
| Average wind speed < 7 km/h | 2 |
| Average dew-point gap ≤ 2 °C | 1 |

`rule_score = rule_points × crop sensitivity + farm offset` (offset between −2 and +2).
**NONE** below 4, **WATCH** from 4, **WARN** from 7.

Advice comes from a fixed library (`agent/paalaguard/data/advice_library.json`) with its sources (IMD, ICAR-IIMR, GBPUAT agro-advisories): evening irrigation (only if the farm has irrigation), smoke on the north and west edges, covering nurseries and young plants, and keeping livestock indoors. Spray or medicine questions get a fixed reply asking the farmer to contact their KVK; the agent never gives chemical advice.

## Architecture and AWS services

| Service | Job |
|---|---|
| Amazon Bedrock (Claude primary, Nova fallback) | Optional checks: may raise the risk, choose allowed advice, read free-text answers and sowing dates. If Bedrock is unavailable the rules decide and the fixed Hindi template is used |
| Bedrock Guardrails | Extra check on generated text, when a guardrail id is configured |
| AWS Lambda | Agent (LangGraph, container image), Telegram webhook, SQS consumer, voice speak/listen, internal API, dashboard API, simulate, trigger n8n, admin summary |
| Amazon API Gateway (HTTP API) | Routes for Telegram, the agent, voice, internal n8n calls, the dashboard and demo control |
| Amazon SQS (+ DLQs) | Buffers Telegram updates between the webhook and n8n |
| Amazon EventBridge Scheduler | 16:30 evening run, 07:30 and 10:00 morning asks, 17:30 admin summary (Asia/Kolkata) |
| Amazon DynamoDB | Farms, Runs (GSI `by_night`), Feedback, LangGraph checkpoints, audio cache |
| Amazon S3 | Voice notes and farmer audio (30-day expiry) and backtest results |
| AWS Secrets Manager | Telegram bot token, webhook secrets and the internal key (referenced by name only) |
| Amazon Polly (Kajal, hi-IN) | Hindi voice notes |
| Amazon Transcribe | Hindi voice messages from farmers |
| Amazon SNS + CloudWatch alarms | Admin summary and error alarms by email |
| Amazon Cognito | Email sign-in for admin-created dashboard users |
| AWS Amplify Hosting | Hosts the React dashboard |
| Amazon Location Service | Optional dashboard map (falls back to OpenStreetMap) |
| n8n on Amazon Lightsail (Docker, Caddy HTTPS) | Workflows WF1–WF4: Telegram in and out, evening and morning runs, error alerts |
| Telegram Bot API | Farmer channel for the demo |

## Repository structure

```
agent/        LangGraph agent (Python package paalaguard), tests, Lambda image
infra/        SAM template (template.yaml), deploy README, API checks, n8n hosting files
lambdas/      Telegram, SQS consumer, voice, internal/dashboard APIs, simulate, trigger, admin summary
n8n/          Workflow exports WF1–WF4 and n8n README
web/          React dashboard (Vite), Amplify build in amplify.yml
scripts/      Secrets, seed, webhook, demo reset, backtest, demo-night finder
shared/       Seed farms, demo.json (DEMO_DATE), Hindi strings
docs/         Contracts, team roles, AWS setup, n8n hosting
events/       Sample events for local Lambda tests
```

Team roles (`docs/TEAM.md`): P1 agent lead (`agent/`), P2 AWS backend lead (`infra/`, `lambdas/`), P3 frontend and n8n lead (`web/`, `n8n/`).

## Run locally

Python 3.12 and Node.js 20.19+ / 22.12+.

**Agent** (the Python package is named `paalaguard`):
```bash
cd agent
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q

export INTERNAL_KEY=local-dev-key          # local only
uvicorn paalaguard.api:app --reload --port 8000
```
```bash
curl localhost:8000/health
curl -X POST localhost:8000/agent/evening -H "X-Internal-Key: local-dev-key" \
  -H "Content-Type: application/json" -d '{"farm_id":"F-HIS-002","night_date":"DEMO_DATE"}'
```
`"DEMO_DATE"` is resolved from `shared/seed/demo.json` (currently `2026-01-11`) by `/agent/evening`, `/agent/morning` and `/agent/resume`.

**Lambda tests:**
```bash
cd lambdas && python -m pytest -q
```

**Template check:**
```bash
cd infra && sam validate --lint
```

**Dashboard** (mock data only works in `npm run dev` with `VITE_USE_MOCKS=true`; builds always use the real API):
```bash
cd web && npm ci && npm run dev      # or: npm run build
```

## Deploy

- AWS stack: `infra/README.md` (prerequisites, secrets, `sam build` / `sam deploy`, seed, Telegram webhook, dashboard user, Amplify, checks).
- n8n on Lightsail: `docs/n8n-hosting.md` and `infra/n8n/`; workflow import, credentials and export checks: `n8n/README.md`.
- Account setup: `docs/aws-setup.md`. API shapes: `docs/contracts.md`.

## Demo

- `DEMO_DATE` = `2026-01-11` (`shared/seed/demo.json`). Local agent results for that night:

| Farm | District | Crop | Risk | Score | Warning sent |
|---|---|---|---|---|---|
| F-AGR-001 Ramesh | Agra | potato | WATCH | 4.0 | no |
| F-HIS-002 Sunita | Hisar | mustard | WARN | 8.0 | yes (advice: smoke on the north and west edges; no irrigation advice, the farm has no irrigation) |
| F-BAT-003 Gurpreet | Bathinda | wheat | NONE | 2.1 | no |
| F-MZF-004 | Muzaffarpur | potato | WATCH | 5.0 | no |
| F-JAI-005 | Jaipur | chickpea | WATCH | 4.0 | no |

- Before the demo, the seed farms need the team's own Telegram **test** chat ids in the Farms table (`shared/seed/README.md`).
- Rehearse from the dashboard's Demo control page (`POST /simulate/evening`, `POST /simulate/reply`). Reset the demo nights first: `python scripts/reset_demo.py`.
- The mock files in `web/src/mocks/` (dev only) hold these same `2026-01-11` results.

## Tests

On `main` before this change and after it: **287 agent tests** and **69 Lambda tests** pass, and `sam validate --lint` reports a valid SAM template.

## Backtest (honest results)

`scripts/run_backtest.py` compares the rules with ERA5 reanalysis. A night counts as frost when the ERA5 minimum `temperature_2m` from 18:00 to 08:00 IST is ≤ 2 °C. This is a **reanalysis proxy, not field observations**. Predicted frost means WARN.

Real results from `python scripts/run_backtest.py --district <district> --no-upload`, potato (sensitivity 1.0), as caught / missed / false alarms / quiet:

| Winter | Agra | Hisar | Bathinda | Muzaffarpur | Jaipur |
|---|---|---|---|---|---|
| 2025-12-01 to 2026-02-28 | 0 / 0 / 0 / 90 | 0 / 0 / 2 / 88 | 0 / 0 / 1 / 89 | 0 / 0 / 0 / 90 | 0 / 0 / 0 / 90 |
| 2024-12-01 to 2025-02-28 | 0 / 0 / 0 / 90 | 0 / 0 / 0 / 90 | 0 / 0 / 0 / 90 | 0 / 0 / 0 / 90 | 0 / 0 / 0 / 90 |
| 2023-12-01 to 2024-02-29 | 0 / 0 / 0 / 91 | 0 / 0 / 1 / 90 | 0 / 0 / 0 / 91 | 0 / 0 / 0 / 91 | 0 / 0 / 0 / 91 |
| 2022-12-01 to 2023-02-28 | 0 / 0 / 0 / 90 | 0 / 0 / 1 / 89 | 0 / 0 / 0 / 90 | 0 / 0 / 0 / 90 | 0 / 0 / 1 / 89 |

None of the five districts had a proxy-frost night in any of these four winters, so there was nothing to catch or miss; the few WARN nights count as false alarms. The lowest ERA5 night minimum in each district and winter was above 2 °C (for example Agra: 4.7, 5.8, 5.2 and 3.2 °C). For wheat, caught, missed and false alarms are 0 in every district and winter above (every night is quiet), because wheat (sensitivity 0.3) is never WARN by design. `web/src/mocks/backtest.json` holds the real Agra 2025-12-01 to 2026-02-28 output, not simulated numbers.

## Safety

- No chemical advice: spray questions get the fixed KVK reply.
- Messages are built from fixed Hindi strings; the code guard checks them, plus Bedrock Guardrails when configured.
- Fail-safe: if Bedrock or the weather fails, the agent falls back to rules or a fixed fallback message.
- `/agent/*`, voice and internal routes need `X-Internal-Key`; dashboard and simulate routes need a Cognito JWT. The dashboard never receives `chat_id`.
- No secrets in the repo; n8n exports keep placeholders only.

## Limitations and next steps

- The backtest truth is a reanalysis proxy, not field observations, and the recent winters checked had no proxy-frost nights in these districts.
- The Historical Forecast data used for past nights is closer to what happened than a real 16:30 forecast would be.
- Telegram is used for the demo; WhatsApp is a possible next channel.
- TODO: architecture diagram (`docs/architecture.mmd`), writeup (`docs/WRITEUP.md`) and demo video.
