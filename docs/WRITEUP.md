# Paala Guard (Sard Kavach): writeup

## Problem

On clear, calm winter nights in north India, frost (*paala*) damages potato, mustard, chickpea and vegetables. District forecasts don't say whether one farmer's crop, at its current stage, is at risk tonight, and warnings arrive late or in a form farmers can't act on.

## Users

- **Smallholder farmers** who prefer Hindi (seed farms in Agra, Hisar, Bathinda, Muzaffarpur, Jaipur).
- **A small admin team** that watches the evening run and explains decisions.

## Solution

At 16:30 IST Paala Guard checks each farm's night forecast.
- **Only when that crop is at risk,** it sends one Hindi warning on Telegram (a voice note plus text with two buttons) with one or two non-chemical steps.
- **Next morning** it asks whether frost came and whether the farmer acted, and adjusts that farm's threshold.

Farmers sign up in the chat. Admins get a dashboard with a map, a "Why" panel per decision, demo control and a backtest page.

## Agent design

Three LangGraph graphs run on Lambda: evening, morning and sign-up. Their state is checkpointed in DynamoDB under `farm_id#night_date#flow`, so a conversation paused with `interrupt()` resumes in a later invocation.

The evening graph is rules first:
- **Scoring.** Five rule points come from the night window: minimum air and soil temperature, cloud, wind, and dew-point gap. They are multiplied by the crop's stage sensitivity, and the farm's learned offset (−2 to +2) is added. The bands are NONE below 4, WATCH from 4, WARN from 7.
- **Bedrock's role.** Bedrock (Claude, Nova as fallback) may raise the risk but never lower it, and picks only from a fixed, sourced advice library. Advice needing irrigation or livestock is removed for farms without them.
- **The message.** It comes from fixed Hindi strings, and a conditional write allows one warning per farm per night.

The morning graph reads buttons, yes/no words or free Hindi/Hinglish text (through Bedrock), saves Feedback, and learns:
- frost on a NONE or WATCH night raises the offset by 1
- three WARN nights in a row without frost lower it by 1 (never below 0 for the most sensitive crops)
- no reply changes nothing

n8n (WF1–WF4) moves messages and runs schedules, but never decides.

## AWS usage

One SAM template, which passes `sam validate --lint`:
- **Compute and APIs:** Lambda (the agent as an ECR container image), API Gateway HTTP API with a Cognito JWT authorizer, SQS with dead-letter queues for Telegram updates, and EventBridge Scheduler for the four daily jobs.
- **Data:** DynamoDB, S3 and Secrets Manager.
- **Language:** Polly (Hindi voice), Transcribe, Bedrock and Guardrails.
- **Dashboard:** Cognito, Amplify Hosting, Location Service.
- **Operations:** SNS and CloudWatch (admin summary, 10 alarms), and Lightsail for n8n.

## Backtest results and their limits

`scripts/run_backtest.py` replays the rules on Open-Meteo Historical Forecast data against ERA5 reanalysis. Frost means an ERA5 night minimum at 2 m ≤ 2 °C: a **reanalysis proxy, not field observations**.

**Potato, four winters (2022–23 to 2025–26), five districts:**
- **No proxy-frost night at all,** so nothing was caught or missed.
- **Six WARN nights** in 1,805 district-nights, all counted as false alarms. In 2025–26 they were Hisar 11 Jan (3.8 °C), Hisar 25 Jan (5.5 °C) and Bathinda 11 Jan (3.0 °C). Two of these were near-frost, and leaves can frost above 2 °C air.
- **Wheat** (sensitivity 0.3) is never warned, by design.

We kept the thresholds: there were no misses, and a higher WARN line would drop the Bathinda 3.0 °C night.

The backtest shows the rules rarely cry wolf. It cannot show they catch frost, and historical forecasts beat a real 16:30 forecast.

## Safety

- **No chemical or dose advice.** Spray questions get a fixed "ask your KVK" reply.
- **Fixed strings, checked.** The LLM writes no messages in the deployed stack. A code guard allows only the chosen strings and no chemical words; after two failures the plain template is sent.
- **Bedrock Guardrails,** Standard tier (needed for Hindi), when configured.
- **Fail-safe.** Weather or Bedrock failures fall back to the rules or a fixed message.
- **Quiet hours** (21:00–07:00) hold agent-started messages only.
- **Access.** Internal routes need a secret key, and the dashboard needs Cognito; chat ids never reach it. Farmers can pause or delete their data.

## Limitations

- The backtest truth is a proxy, and the recent winters had no proxy frost.
- Telegram is for the demo; WhatsApp isn't built.
- The seed farms are demo farms; no real farmers are onboarded yet.
- On the AWS Free plan, Transcribe and Guardrails Standard tier are unavailable. TODO: record the plan decision and whether a guardrail is configured.
- The sign-up crop question shows its 7 options as text, because WF1 displays only two-button messages.

## Next steps

WhatsApp; a backtest against farmer and KVK frost reports; more districts and crops; all crop buttons in WF1; a `chat_id` index as farms grow.

## Who built what

From `CONTRIBUTIONS.md` (git history; check names before submission):

- **P1, agent lead (Anjali Singh):** contracts, rules, advice and Hindi strings, the agent API, the three graphs with guard and Guardrails, learning, the backtest and agent tests.
- **P2, AWS backend lead (Anjali060111):** AWS setup, the SAM stack, n8n hosting, the Telegram and voice paths, schedules and APIs, demo control and reset, alarms and admin summary.
- **P3, frontend and n8n lead (Aanchalkanwar):** the React dashboard and its Amplify sign-in, and n8n WF1–WF4.

TODO: non-code work (testing, writeup, diagram, demo video).
