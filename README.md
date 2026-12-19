# Paala Guard (Sard Kavach)

Paala Guard is a frost-alert agent for smallholder farmers in India, built for Winter Hacks (AWS × WeMakeDevs). *Paala* (पाला) is Hindi for frost.

- **Evening:** the agent checks the night forecast for each registered farm and works out the frost risk for that farm's crop and growth stage. When the risk is high, it sends a Hindi warning on Telegram, as text with two buttons and as a voice note, with simple non-chemical steps to protect the crop.
- **Next morning:** it asks the farmer whether frost came and whether they acted, and uses the answer to adjust that farm's warning threshold.
- **Dashboard:** admins see each farm's risk and the reasons behind it.

## The problem

A frost night (*paala*) can damage winter crops such as potato, mustard and chickpea. Farmers often hear about frost too late, or not in a form they can use. A general district forecast doesn't say whether *this* crop, at *this* stage, is at risk tonight.

Paala Guard turns the local forecast into one short, crop-specific Hindi message, sent before the cold night, and learns from each farmer's own reports.

## How it works end to end

1. **Sign-up (Telegram).** A new chat is guided through location → crop → sowing date → irrigation. The sowing date is read back for confirmation. The farm is saved in DynamoDB.
2. **Evening run (16:30 IST).**
   - EventBridge Scheduler starts the trigger Lambda, which calls n8n **WF2**.
   - WF2 gets the farm list from `GET /internal/farms-for-run`. Farms that signed up in Telegram are included; paused farms and farms still signing up are skipped.
   - WF2 calls `POST /agent/evening` once per farm.
3. **The agent decides.**
   - It turns the Open-Meteo night forecast into rule points, then applies the crop-stage sensitivity and the farm's learned offset to get a risk band.
   - Bedrock may only **raise** the risk, never lower it.
   - On WARN it picks allowed advice and builds a Hindi message from fixed strings, checked by the code guard (and Bedrock Guardrails when configured).
   - At most one warning per farm per night.
4. **Delivery.** WF2 sends the voice note (`/voice/speak`: Polly Kajal, Hindi) and then the text with **ack / more** buttons. The text is always sent, so if the voice fails the farmer still gets the warning.
5. **Morning follow-up (07:30, second ask at 10:00 IST).**
   - n8n **WF3** asks the farms whose run was WARN or WATCH whether frost came.
   - The farmer can answer with buttons, yes/no words, or free Hindi/Hinglish text. Answers go through WF1 to the agent.
   - The agent saves them in Feedback and updates the farm's offset.
6. **Dashboard.** Admins sign in with Cognito (email and password) and see:
   - the farms on a map
   - each farm's **Why** panel: forecast, rule points, advice, message, history and feedback
   - the **Demo control** page
   - the **Backtest** page
7. **Monitoring.**
   - **WF4** alerts the team's Telegram group when a workflow fails.
   - CloudWatch alarms and a 17:30 admin summary go to an SNS topic by email.

**Quiet hours** (21:00–07:00 IST) hold only the messages the agent starts. Farmer replies are always answered.

## Architecture

![Paala Guard architecture](docs/architecture.png)

Diagram source: `docs/architecture.mmd` (Mermaid). To re-export the PNG: `npx -y @mermaid-js/mermaid-cli -i docs/architecture.mmd -o docs/architecture.png -s 3 -b white`. Text summary:

```
Telegram ──▶ API Gateway /telegram/webhook ──▶ Lambda ──▶ SQS ──▶ Lambda ──▶ n8n WF1 ──▶ /agent/* , /voice/*
EventBridge Scheduler ──▶ trigger Lambda ──▶ n8n WF2 (16:30) / WF3 (07:30, 10:00)
n8n WF2/WF3 ──▶ /internal/* (farm lists) ──▶ /agent/evening|morning (LangGraph on Lambda) ──▶ DynamoDB
Dashboard (Amplify, Cognito) ──▶ /farms, /farms/{id}/runs, /backtest, /simulate/* (JWT)
Scheduler 17:30 ──▶ admin summary Lambda ──▶ SNS (email)      CloudWatch alarms ──▶ SNS
```

| Service | Its one job here |
|---|---|
| Amazon Bedrock (Claude primary, Amazon Nova fallback) | Optional judgement: may raise the risk, chooses among allowed advice, reads free-text answers and unclear sowing dates. Without Bedrock the rules decide |
| Bedrock Guardrails | Extra check on outgoing text when a guardrail id is configured |
| AWS Lambda | Runs the agent (LangGraph, container image) and every backend function |
| Amazon ECR | Stores the agent and voice container images |
| Amazon API Gateway (HTTP API) | All HTTP routes, with a Cognito JWT authorizer for the dashboard routes |
| Amazon SQS (+ DLQs) | Buffers Telegram updates; dead-letter queues for failed updates and failed schedule deliveries |
| Amazon EventBridge Scheduler | 16:30 evening run, 07:30 and 10:00 morning asks, 17:30 admin summary (Asia/Kolkata) |
| Amazon DynamoDB | Farms, Runs (GSI `by_night`), Feedback, LangGraph checkpoints, audio cache |
| Amazon S3 | Voice notes and farmer audio (30-day expiry), backtest results |
| AWS Secrets Manager | Telegram bot token, webhook secrets and the internal key (referenced by name only) |
| Amazon Polly (Kajal, hi-IN, neural) | Hindi voice notes (converted to OGG/Opus with ffmpeg) |
| Amazon Transcribe (hi-IN) | Hindi voice messages from farmers |
| Amazon SNS | Admin email: evening summary and alarms |
| Amazon CloudWatch | Logs, and 10 alarms (Lambda errors, DLQ messages, evening schedule failures) |
| Amazon Cognito | Email sign-in for admin-created dashboard users (no self sign-up) |
| AWS Amplify Hosting | Hosts the React dashboard |
| Amazon Location Service | Optional dashboard map (falls back to OpenStreetMap) |
| Amazon Lightsail | Hosts n8n in Docker behind Caddy (HTTPS) |
| n8n (WF1–WF4) | Telegram in and out, evening and morning runs, error alerts. n8n never decides; it calls the agent |
| Telegram Bot API | The farmers' channel for the demo |

Details:
- **Stack:** `infra/template.yaml` and `infra/README.md`.
- **API shapes:** `docs/contracts.md`.

## Risk rules

Rule points for the night window, 18:00 to 08:00 IST (`agent/paalaguard/rules.py`):

| Condition | Points |
|---|---|
| Minimum air temperature ≤ 2 °C (≤ 4 °C: 2 points) | 3 |
| Minimum soil temperature (0 cm) ≤ 1 °C | 2 |
| Average cloud cover < 20 % | 2 |
| Average wind speed < 7 km/h | 2 |
| Average gap between air temperature and dew point ≤ 2 °C | 1 |

`rule_score = rule_points × crop sensitivity + farm offset`, with the offset kept between −2 and +2. The bands are **NONE** below 4, **WATCH** from 4 and **WARN** from 7. Only WARN sends a warning.

Crop sensitivity by stage (`agent/paalaguard/crops.py`):

| Crop | Vegetative | Flowering | Pod |
|---|---|---|---|
| Potato, tomato, peas, vegetables | 1.0 | 1.0 | 1.0 |
| Mustard, chickpea | 0.7 | 1.0 | 1.0 |
| Wheat | 0.3 | 0.3 | 0.3 |

With offset 0, wheat scores at most 10 × 0.3 = 3.0, so it is never warned: it tolerates light frost.

**Learning the offset** (`agent/paalaguard/learning.py`, once per farm and night):

| Morning answer | Change to the offset |
|---|---|
| Frost on a WATCH or NONE night | +1, and the reply says "we should have warned you earlier" |
| Three WARN nights in a row without frost | −1, but never below 0 for sensitivity 1.0 crops |
| No reply after the second ask | none |

## Advice library and sources

The agent can only choose from this fixed, non-chemical list (`agent/paalaguard/data/advice_library.json`). The Hindi text for each item is in `shared/strings_hi.json`.

| Advice | Given when | Source |
|---|---|---|
| Light irrigation in the evening (`IRR_EVENING`) | the farm has irrigation | [IMD cold-wave guidance](https://mausam.imd.gov.in/mumbai/mcdata/eng_cwave.pdf) |
| Smoke on the north and west edges (`SMOKE_NW`) | any farm | [ICAR-IIMR agro-advisory, January 2025](https://iimr.icar.gov.in/wp-content/uploads/2025/01/Agroadvisories_January-2025-Final.pdf) |
| Cover nurseries and young plants (`COVER_YOUNG`) | any farm | [GBPUAT agromet advisory, Nainital, 31.12.2021](https://gbpuat.ac.in/agromet/31.12.2021_AAB_Nainital_English.pdf) |
| Keep livestock indoors (`LIVESTOCK_IN`) | the farm has livestock | [IMD cold-wave guidance](https://mausam.imd.gov.in/mumbai/mcdata/eng_cwave.pdf) |
| Ask your KVK (`ASK_KVK`) | the farmer asks about sprays or medicine | fixed reply, no source needed: the agent never gives chemical or dose advice |

## Repository structure and team roles

```
agent/        LangGraph agent (Python package paalaguard): graphs (evening, morning, sign-up), rules, learning, tests, Lambda image
infra/        SAM template (template.yaml), deploy README, API checks, n8n server files (Docker Compose, Caddy)
lambdas/      Telegram webhook, SQS consumer, voice speak/listen, internal/dashboard APIs, simulate, trigger, admin summary
n8n/          Workflow exports WF1–WF4 and the n8n README
web/          React dashboard (Vite, Amplify Auth); Amplify build in amplify.yml
scripts/      Secrets, seeding, Telegram webhook, web .env, demo reset, backtest, demo-night finder
shared/       Seed farms, demo.json (DEMO_DATE), Hindi strings
docs/         Contracts, team roles, AWS setup, n8n hosting, writeup
events/       Sample events for local Lambda tests
```

Team roles (`docs/TEAM.md`):
- **P1, agent lead:** `agent/`
- **P2, AWS backend lead:** `infra/`, `lambdas/`
- **P3, frontend and n8n lead:** `web/`, `n8n/`

Who built what: `CONTRIBUTIONS.md`. `docs/contracts.md` changes only by pull request.

## Setup and deploy

Full steps are in `infra/README.md`. In order:
1. **Prerequisites:** an AWS account in `us-east-1` with Bedrock model access, AWS CLI v2, AWS SAM CLI, Docker Desktop (the agent and voice functions are container images), Python 3.12, Node.js 20.19+ or 22.12+, and a Telegram bot token.
2. **Account setup:** `docs/aws-setup.md`, including the Free/Paid plan decision; see *Safety* and *TODO*.
3. **Secrets:** `bash scripts/create_secrets.sh`.
4. **Deploy:** set `infra/samconfig.toml` → `parameter_overrides`, then `cd infra && sam build && sam deploy`. Confirm the SNS subscription email.
5. **Seed farms:** `python scripts/seed_tables.py`, then give the seed farms the team's **test** chat ids (`shared/seed/README.md`).
6. **Telegram webhook:** `bash scripts/set_telegram_webhook.sh`.
7. **n8n:** host it on Lightsail (`docs/n8n-hosting.md`). Create the three credentials, import WF4 → WF1 → WF2 → WF3, fill in the Config nodes and activate all four (`n8n/README.md`).
8. **Dashboard:** create a user with `aws cognito-idp admin-create-user`, then run `bash scripts/web_env.sh && cd web && npm ci && npm run dev`. On Amplify, set the same `VITE_*` variables (public ids only) and the single-page-app rewrite rule, then set `AmplifyOrigin` to the Amplify URL and run `sam deploy` again.

## Run locally

Python 3.12 and Node.js 20.19+ / 22.12+.

**Agent** (the Python package is `paalaguard`):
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
`/agent/evening`, `/agent/morning` and `/agent/resume` resolve `"DEMO_DATE"` from `shared/seed/demo.json` (currently `2026-01-11`).

**Dashboard:** `cd web && npm ci && npm run dev`. Sign-in is always required. Mock data works only in `npm run dev` with `VITE_USE_MOCKS=true`; builds always use the real API.

## How to run the demo

`DEMO_DATE` = `2026-01-11` (`shared/seed/demo.json`). It was chosen from data, as the night closest to the ideal demo. Local agent results for that night:

| Farm | District | Crop | Risk | Score | Warning sent |
|---|---|---|---|---|---|
| F-AGR-001 Ramesh | Agra | potato | WATCH | 4.0 | no |
| F-HIS-002 Sunita | Hisar | mustard | WARN | 8.0 | yes (advice: smoke on the north and west edges; no irrigation advice, the farm has no irrigation) |
| F-BAT-003 Gurpreet | Bathinda | wheat | NONE | 2.1 | no |
| F-MZF-004 | Muzaffarpur | potato | WATCH | 5.0 | no |
| F-JAI-005 | Jaipur | chickpea | WATCH | 4.0 | no |

1. **Before the demo:** give the seed farms the team's own Telegram **test** chat ids in the Farms table. Never use real farmers' chat ids in the repo.
2. **Reset the demo nights:** `python scripts/reset_demo.py`. It shows the plan, and you type `RESET` to confirm. Each farm gets at most one warning per night, so a rehearsal needs a reset. The script only touches the seed farms.
3. **Run the evening:** sign in to the dashboard, open **Demo control** and press **Run evening for this date** (`POST /simulate/evening`, 202). The map and list update every 5 s for up to 2 minutes as WF2 calls the agent for each farm. The warning arrives on Telegram.
4. **Reply as the farmer:** pick a farm and an answer (`frost_yes`, `frost_no`, `acted_yes`, `acted_no`) and press **Send reply** (`POST /simulate/reply`). The page shows the agent's Hindi answer and the farm's new offset.
5. **Explain a decision:** open a farm's **Why** panel.
6. **Show the backtest:** open the **Backtest** page (see below).

Record the demo between 07:00 and 21:00 IST. Inside quiet hours, the agent logs the decisions but holds the messages.

## Tests

On `main` (19 Dec 2026): **287 agent tests** and **69 Lambda tests** pass, and `sam validate --lint` reports a valid SAM template. They cover:
- each rule point and boundary, the bands, and the offset and its clamp
- sensitivity for every crop and stage
- the LLM raising but never lowering the risk; invalid LLM JSON and weather failures falling back
- advice filtering by irrigation and livestock, and every chemical word in the guard
- the template after two guard failures, and one warning per farm per night
- the learning rules, sign-up date parsing and quiet hours
- the backtest counting, and DynamoDB (moto)

```bash
cd agent && python -m pytest -q
cd lambdas && python -m pytest -q
cd infra && sam validate --lint
```

## Backtest (honest results)

`scripts/run_backtest.py` compares the rules with ERA5 reanalysis:
- **Prediction:** Open-Meteo Historical Forecast data, then the rule score for potato (1.0) and wheat (0.3), with offset 0. Predicted frost means WARN.
- **Truth:** a night counts as frost when the ERA5 minimum `temperature_2m` from 18:00 to 08:00 IST is ≤ 2 °C. This is a **reanalysis proxy, not field observations**.

Real results from `python scripts/run_backtest.py --district <district> --no-upload`, potato (sensitivity 1.0), as caught / missed / false alarms / quiet:

| Winter | Agra | Hisar | Bathinda | Muzaffarpur | Jaipur |
|---|---|---|---|---|---|
| 2025-12-01 to 2026-02-28 | 0 / 0 / 0 / 90 | 0 / 0 / 2 / 88 | 0 / 0 / 1 / 89 | 0 / 0 / 0 / 90 | 0 / 0 / 0 / 90 |
| 2024-12-01 to 2025-02-28 | 0 / 0 / 0 / 90 | 0 / 0 / 0 / 90 | 0 / 0 / 0 / 90 | 0 / 0 / 0 / 90 | 0 / 0 / 0 / 90 |
| 2023-12-01 to 2024-02-29 | 0 / 0 / 0 / 91 | 0 / 0 / 1 / 90 | 0 / 0 / 0 / 91 | 0 / 0 / 0 / 91 | 0 / 0 / 0 / 91 |
| 2022-12-01 to 2023-02-28 | 0 / 0 / 0 / 90 | 0 / 0 / 1 / 89 | 0 / 0 / 0 / 90 | 0 / 0 / 0 / 90 | 0 / 0 / 1 / 89 |

**What the numbers show:**
- **No frost nights to test against.** None of the five districts had a proxy-frost night in any of these four winters, so there was nothing to catch or miss, and the few WARN nights count as false alarms. The lowest ERA5 night minimum in each district and winter was above 2 °C (for example Agra: 4.7, 5.8, 5.2 and 3.2 °C).
- **Two of the 2025–26 false alarms were near-frost nights.** For winter 2025–26 the WARN nights were Hisar 11 Jan (ERA5 3.8 °C), Hisar 25 Jan (5.5 °C) and Bathinda 11 Jan (3.0 °C).
- **Wheat is always quiet.** Caught, missed and false alarms are 0 for wheat in every district and winter above, because wheat (sensitivity 0.3) is never WARN by design.

**Decision after the feature freeze:** no threshold or sensitivity change. There were no missed nights. Raising the WARN line to 8 would also drop the Bathinda 3.0 °C night, the most likely real frost.

`web/src/mocks/backtest.json` holds the real Agra 2025-12-01 to 2026-02-28 output, not simulated numbers.

## Safety

- **No chemical advice, ever.** The agent can only choose from the five fixed, non-chemical advice items above. Any spray, medicine or dose question gets the fixed "ask your KVK" reply, in every flow.
- **Messages are built from fixed Hindi strings** (`shared/strings_hi.json`). The deployed stack sets `COMPOSE_WITH_LLM=0`, so the LLM does not write farmer messages.
- **Code guard** (`agent/paalaguard/guard.py`). A message must consist only of the chosen strings and contain no chemical word. If it fails twice, the plain template is sent.
- **Bedrock Guardrails, Standard tier.** When a guardrail id is configured, outgoing text is also checked with `ApplyGuardrail`. Hindi needs the Standard tier, which needs the Paid plan (`docs/aws-setup.md`). TODO: record whether the guardrail is configured in the deployed stack.
- **Fail-safe.**
  - If the weather fails, a fixed Hindi fallback message is sent.
  - If Bedrock fails or returns invalid JSON, the rules decide.
  - Bedrock can raise the risk but never lower it.
  - Warnings are limited to one per farm per night by a conditional write.
  - All agent calls stay under the 30 s API limit (a 20 s graph budget); slow work such as transcription is asynchronous.
- **Auth and privacy.**
  - `/agent/*`, `/voice/*` and `/internal/*` need `X-Internal-Key` (from Secrets Manager). The dashboard and `/simulate/*` need a Cognito JWT, and accounts are created by an admin only.
  - The dashboard and the admin summary never include `chat_id`.
  - No secrets in the repo or in `VITE_` variables. n8n exports hold placeholders only, and each Lambda can read only its own tables and secret.
  - Farmers can send "stop" (pause), "start" or "delete" (removes their farm, runs, feedback and conversation state).

## Honest limitations

- **The backtest truth is a reanalysis proxy, not field observations.** ERA5 is a 25–30 km grid of air temperature at 2 m, and ground frost can form above 2 °C. The recent winters checked had no proxy-frost nights in these districts, so the backtest shows few false alarms but cannot show that frost would be caught.
- **The historical forecast is better than a real one.** Historical Forecast data is closer to what happened than a real 16:30 forecast would be.
- **Telegram is for the demo.** WhatsApp is the planned next channel; it isn't built.
- **The seed farms are demo farms** with approximate coordinates; no real farmers have been onboarded.
- **The sign-up crop question has 7 buttons, but WF1 only shows messages with 2 buttons.** The question lists the crops as text, so farmers can type the crop.
- **Some AWS features depend on the plan.** On the AWS Free plan, Transcribe (voice replies), cross-Region inference profiles and Guardrails Standard tier are blocked. TODO: record the plan decision in `docs/aws-setup.md`.

## Future work

- WhatsApp as the farmer channel.
- A field-observation backtest: farmer reports from the morning answers, or KVK frost records, instead of the reanalysis proxy.
- More districts and crops, and checking the seed coordinates on a map.
- Showing all 7 crop buttons in WF1.
- A GSI on `chat_id` once there are more farms (the agent scans the Farms table today).

## TODO before submission

- Demo video link (script: `docs/VIDEO_SCRIPT.md`).
- The deployed URLs (API and Amplify) and the stack's Bedrock model ids.
- Plan decision and Guardrails status (see *Safety*).
- Non-code contributions in `CONTRIBUTIONS.md`.
