# Paala Guard: writeup

## Problem

On clear, calm winter nights in north India, frost (*paala*) damages potato, mustard, chickpea and vegetables. District forecasts don't say whether one farmer's crop, at its current stage, is at risk tonight. Warnings also arrive late, or in a language or form the farmer can't act on.

## Users

- **Smallholder farmers.** They get one warning on the nights their crop is actually at risk, in their own language: English, Hindi, Bengali, Punjabi, Tamil or Gujarati.
- **A small team** (KVK staff or volunteers) that sets up farmers and needs to see *why* each warning was or wasn't sent.

## What we built

Paala Guard is a frost agent with two ways to run it.

**1. Laptop version (`simple/`), the one in our demo.** It runs with one command (`python simple\app.py`) and needs no AWS deploy, n8n, Cognito or Telegram:
- **Sign-up and login:** name, email, password, language, farm address, crop, sowing date, irrigation and livestock. Passwords are stored hashed (PBKDF2) in SQLite.
- **Location:** a pasted address or coordinates is looked up with OpenStreetMap and shown on a map before saving. "Use my current location" exists in the code but is switched off for the recording. Farms can be edited later.
- **Check a night** (tonight or any past night), plus an automatic check of every farmer at 16:30 IST while the app runs.
- **Email alerts** through Gmail, in the farmer's language, at most one per farm per night. A failed email is retried on the next check.
- **Each check shows:**
  - the night's weather (lowest air and soil temperature, cloud, wind, dew-point gap)
  - the warning, and a short summary in the farmer's language
  - 🔊 **Listen** buttons that read both aloud with the browser's own voices
  - a 🧠 **"How the agent decided"** panel
- **A 7-night outlook** strip (Safe / Watch / Frost warning). It is display only: it never sends email.

**2. Full AWS version (`agent/`, `lambdas/`, `infra/`, `n8n/`, `web/`).** It adds:
- Telegram warnings with a Hindi voice note and buttons
- a morning follow-up ("did frost come? did you act?") that pauses and resumes the conversation
- per-farm learning from those answers
- sign-up in the chat
- a team dashboard with demo control and a backtest page

The SAM template passes `sam validate --lint`, but **this stack is not deployed for this submission.**

## Agent design

Both versions run the **same LangGraph evening graph** (`agent/paalaguard/graphs/evening.py`):

1. **Load the farm**, its crop stage and the last three decisions.
2. **Fetch the night forecast** from Open-Meteo (18:00–08:00 IST).
3. **Score with rules.** Points come from minimum air ≤ 2 °C (+3) or ≤ 4 °C (+2), soil ≤ 1 °C (+2), average cloud < 20 % (+2), wind < 7 km/h (+2) and dew-point gap ≤ 2 °C (+1). The points are multiplied by crop and stage sensitivity: potato, tomato, peas and vegetables 1.0; mustard and chickpea 0.7, or 1.0 when flowering; wheat 0.3, so wheat never warns. The farm's offset is added. The bands are NONE below 4, WATCH from 4 and WARN from 7.
4. **AI review.** The AI may **raise** the risk, never lower it, and must give its reasoning.
5. **AI advice choice.** It picks up to two steps, only from the farm's allowed list (irrigation and livestock steps only where the farm has them). Any other ID is dropped.
6. **Build and check the message.** It is built from fixed sentences. A guard allows only those sentences and no chemical words, and the plain template is sent after two failures.
7. **Decide and log.** At most one warning per farm per night, and quiet hours (21:00–07:00) for agent-started messages.

**Which AI.** Each AI step tries **Amazon Bedrock** first (`BEDROCK_MODEL_ID`, e.g. Amazon Nova Micro). When Bedrock refuses or fails, the step uses the agent's fallback model slot. In the laptop version that slot is **Google Gemini** (`gemini-3.5-flash-lite`, set up in `simple/agent_ai.py` without changing the agent's code). With no AI available, the rules decide: the agent is designed to be **safe with no AI at all**.

**The summary.** The farmer's summary is written by the same Bedrock → Gemini chain in the farmer's language, from the night's facts and the advice the agent chose. It falls back to a fixed summary.

**Visible reasoning.** The decision panel lists every step, tagged **✨ AI** (Bedrock or Gemini) or **⚙️ Rules**. It shows the rule score, the AI's reasoning, whether the AI raised the risk, which advice it chose, the safety check and the decision.

## AWS usage

- **Laptop version:** Amazon Bedrock (Converse API, through boto3) for the review, advice and summary, and optionally Bedrock Guardrails. Region and model are set in `simple/.env` (we used `ap-southeast-2` with `apac.amazon.nova-micro-v1:0`).
- **Full version** (defined, not deployed):
  - **Compute and APIs:** Lambda (the agent as a container image), API Gateway HTTP API with a Cognito authorizer, SQS with dead-letter queues, EventBridge Scheduler
  - **Data:** DynamoDB (including LangGraph checkpoints), S3, Secrets Manager
  - **Language:** Polly (Hindi voice), Transcribe, Bedrock and Guardrails
  - **Dashboard:** Cognito, Amplify, Location Service
  - **Operations:** SNS and CloudWatch alarms, Lightsail for n8n

**Honest status:** during the hackathon our IAM users did not yet have `bedrock:InvokeModel` permission, so Bedrock returned `AccessDeniedException`. The Gemini fallback and the rules kept every feature working. `python simple\bedrock_check.py` shows which model answers.

## Languages

All farmer-facing text lives in `shared/strings_<lang>.json`, and the code uses keys only:
- **Hindi:** the agent's Hindi message is unchanged; the page text is in a `_simple` section.
- **Other languages:** they reuse the same keys, and the warning is rebuilt from the same sentences the agent chose.
- **Read aloud:** uses the browser's Web Speech voices, so there is no key and no cost. Microsoft Edge has the most Indian-language voices.

## Backtest results and their limits

`scripts/run_backtest.py` replays the rules on Open-Meteo Historical Forecast data against ERA5 reanalysis. Frost means an ERA5 night minimum at 2 m ≤ 2 °C: a **reanalysis proxy, not field observations**.

**Potato, four winters (2022–23 to 2025–26), five districts:**
- **No proxy-frost night,** so nothing was caught or missed.
- **Six WARN nights** in 1,805 district-nights, all counted as false alarms. In 2025–26 they were Hisar 11 Jan (3.8 °C), Hisar 25 Jan (5.5 °C) and Bathinda 11 Jan (3.0 °C). Two of these were near-frost, and leaves can frost above 2 °C air.

We kept the thresholds: there were no misses, and a higher WARN line would drop the Bathinda 3.0 °C night. The backtest shows the rules rarely cry wolf. It cannot show that they catch frost.

## Safety

- **No chemical or dose advice, ever.** Advice comes only from a fixed, non-chemical library. Spray and medicine questions are sent to the nearest KVK.
- **Every AI text is checked.** Any text an AI writes, from Bedrock or Gemini, must pass a chemical-word check in all six languages, a dose check (numbers with ml, g or litre), and Bedrock Guardrails when configured. Otherwise the fixed text is shown.
- **The AI is bounded.** It can only raise risk and can only choose listed advice.
- **Privacy:** the AI never receives a farmer's name or email.
- **Fail-safe.** A weather failure gives a fixed "weather unavailable" message and the risk is treated as WATCH, never "safe".
- **No secrets in code.** Gmail, Gemini and AWS keys live in `simple/.env` (git-ignored) or `aws configure`.

## Limitations

- The backtest truth is a proxy, and recent winters had no proxy frost.
- Bengali, Punjabi, Tamil and Gujarati text was machine-written, and needs review by native speakers.
- The laptop version keeps its data in local SQLite, and the 16:30 check runs only while the app is open.
- Free Gemini tiers may use the data they are sent to improve their products. We send only weather facts and advice IDs.
- Gmail limits daily sending; a real rollout needs a proper email or SMS/WhatsApp service.
- The full AWS stack is not deployed yet.

## Next steps

Grant Bedrock access and deploy the AWS stack. Add WhatsApp or SMS. Have native speakers review the translations. Bring the morning follow-up and learning to the laptop version. Backtest against farmer and KVK frost reports.

## Who built what

From `CONTRIBUTIONS.md` (git history; check names before submission):

- **P1, agent lead (Anjali Singh):** contracts, rules, advice and strings, the agent API, the three graphs with guard and Guardrails, learning, the backtest and agent tests.
- **P2, AWS backend lead (Anjali060111):** AWS setup, the SAM stack, n8n hosting, the Telegram and voice paths, schedules and APIs, demo control and reset, alarms and admin summary.
- **P3, frontend and n8n lead (Aanchalkanwar):** the React dashboard and its Amplify sign-in, and n8n WF1–WF4.

TODO: who built the laptop version (`simple/`), and non-code work (testing, diagram, demo video).

## Tools

We used Claude (Anthropic) as an AI coding assistant for writing and testing code. The problem framing, safety rules, design decisions and testing were done by our team. (Paala Guard itself uses Amazon Bedrock, with Google Gemini as a fallback, not Claude.)
