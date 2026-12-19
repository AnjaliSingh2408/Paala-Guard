# infra/ – Paala Guard SAM stack

Owner: **P2 (AWS backend lead)**. Region: `us-east-1`. Stack name: `paalaguard`. API shapes: `docs/contracts.md`. Account setup: `docs/aws-setup.md`. Endpoint checks with curl: `infra/API-CHECKS.md`.

## Deploy

```bash
bash scripts/create_secrets.sh            # once: paalaguard/telegram and paalaguard/internal
cd infra
sam build                                 # builds the agent and voice_speak images too (Docker needed)
sam deploy                                # settings in samconfig.toml; set the real URLs there first
cd ..
python scripts/seed_tables.py             # seed farms + advice library (existing farms are kept)
```
Set `AmplifyOrigin`, `N8nBaseUrl` and `N8nWf1Url` in `samconfig.toml` (`parameter_overrides`) before the first deploy. Secrets are referenced by name only. Their values never go in the template or in git.

## Parameters

| Parameter | Purpose |
|---|---|
| `AmplifyOrigin` | Dashboard origin for CORS (no trailing slash). `http://localhost:5173` is always allowed too |
| `TelegramSecretName`, `InternalSecretName` | Secrets Manager names (default `paalaguard/telegram`, `paalaguard/internal`) |
| `BedrockModelId`, `BedrockFallbackModelId` | Claude (primary) and Amazon Nova (fallback). Empty = rules only |
| `GuardrailId`, `GuardrailVersion` | Optional Bedrock guardrail. Empty = code guard only |
| `N8nBaseUrl` | `https://<n8n host>`; schedules and `/simulate/evening` only call `<base>/webhook/...` |
| `N8nWf1Url` | WF1 webhook, called by the Telegram SQS consumer |
| `AdminEmail` | Gets the evening summary and every alarm (SNS topic `paalaguard-admin`). Empty = no subscription. AWS sends a confirmation email first: click the link |

## What the stack contains

| Group | Resources |
|---|---|
| Data | DynamoDB `Farms`, `Runs` (GSI `by_night`), `Feedback`, `AdviceLibrary`, `LangGraphCheckpoints` (PK/SK, TTL), `AudioCache`. S3 audio bucket (private) |
| Auth | Cognito user pool + app client (admin-created users only) and the HTTP API JWT authorizer `CognitoJwt` |
| Telegram | `TelegramWebhookFunction` (checks the secret header, enqueues, 200) → SQS + DLQ → `SqsConsumerFunction` → n8n WF1 |
| Agent | `AgentFunction` (container image, `agent/`): `ANY /agent/{proxy+}`, 29 s, X-Internal-Key checked in the app |
| Voice | `VoiceSpeakFunction` (image: Polly + ffmpeg → OGG/Opus, sends the voice note), `VoiceListenFunction` (Transcribe, async) |
| Schedules | `TriggerN8nFunction` with EventBridge Scheduler: 16:30 IST → WF2, 07:30 and 10:00 IST → WF3. Failures retry 2× then go to `SchedulerDLQ` |
| n8n APIs | `InternalApiFunction`: `/internal/farms-for-run`, `/internal/runs` (X-Internal-Key; these include `chat_id`) |
| Dashboard | `DashboardApiFunction`: `/farms`, `/farms/{id}/runs`, `/backtest` (Cognito; never `chat_id`) |
| Demo control | `SimulateFunction`: `/simulate/evening`, `/simulate/reply` (Cognito) – see below |
| Admin | SNS topic `paalaguard-admin` (+ email subscription), `AdminSummaryFunction` at 17:30 IST, 10 CloudWatch alarms – see below |

Every function has its own role, scoped to the exact tables, secret and functions it uses.

## Outputs

`ApiUrl`, `UserPoolId`, `UserPoolClientId`, `TelegramWebhookUrl`, `AgentFunctionName`, the table names (`FarmsTableName`, `RunsTableName`, `FeedbackTableName`, `AdviceLibraryTableName`, `CheckpointsTableName`, `AudioCacheTableName`), `AudioBucket`, the queue URLs, and the secret ARN patterns.

## Demo control (`/simulate/*`)

The dashboard's Demo control page uses these routes, signed in with Cognito.

| Route | What it does |
|---|---|
| `POST /simulate/evening?date=YYYY-MM-DD`, optional body `{"farm_ids": [...]}` | Checks the date (a real date, at most 7 days ahead) and the farm ids. Then it invokes `TriggerN8nFunction` **asynchronously** for WF2 with `{"night_date", "farm_ids"?}` and returns `202 {"accepted": true, "night_date", "farm_ids"}` at once. It never calls the agent itself: WF2 calls `/agent/evening` once per farm and sends the messages. A second click sends nothing new (one warning per farm per night). Between 21:00 and 07:00 IST the response has `"quiet_hours": true`, because the agent logs the decisions but holds the messages |
| `POST /simulate/reply` `{"farm_id", "night_date", "reply"[, "flow"]}` | Acts as the farmer. It calls `POST /agent/resume` on this API with X-Internal-Key and returns the agent's answer plus `offset` (the farm's offset after the reply) and `farm_deleted`. `flow` defaults to `evening` for `ack`/`more`, else `morning`. Synchronous; the agent answers within 25 s |

```bash
API=$(aws cloudformation describe-stacks --stack-name paalaguard --region us-east-1 \
  --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text)
TOKEN=...   # Cognito ID token, see infra/API-CHECKS.md
curl -s -X POST "$API/simulate/evening?date=2026-01-11" -H "Authorization: Bearer $TOKEN"            # 202
curl -s -X POST "$API/simulate/evening?date=2026-01-11" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"farm_ids":["F-HIS-002"]}'                                 # one farm
curl -s -X POST "$API/simulate/reply" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"farm_id":"F-AGR-001","night_date":"2026-01-11","reply":"frost_yes|F-AGR-001|2026-01-11"}'    # answer + offset
```
WF2 runs every farm unless `farm_ids` is given (its *Only requested farms* node). Re-import `n8n/workflows/wf2_evening.json` after this change.

### Resetting between rehearsals

Each farm gets at most one warning per night, so a second rehearsal of the same night sends nothing. Reset the demo nights first:

```bash
python scripts/reset_demo.py --dry-run     # show what would be deleted
python scripts/reset_demo.py               # type RESET to confirm
```
For `demo_date` in `shared/seed/demo.json` and the next day, it deletes the seed farms' Runs, Feedback and LangGraph checkpoints (evening and morning threads) and sets their offsets back to 0. It refuses any farm that is not in `shared/seed/farms.json` (sign-ups and real farmers are never touched).

The script also flags two problems it does not fix:
- **A seed farm deleted during a rehearsal:** run `python scripts/seed_tables.py` to add it back.
- **A seed farm paused with the stop command:** send `START` from that chat.

Options: `--date YYYY-MM-DD`, `--farm F-AGR-001` (repeatable), `--yes`, `--stack`.

## Admin summary and alarms

Everything goes to the SNS topic `paalaguard-admin`; set `AdminEmail` and confirm the subscription email.

**Evening summary (17:30 IST, one hour after the evening run).** `AdminSummaryFunction` reads tonight's Runs through the GSI `by_night` and compares them with the farms n8n should have run (unpaused, not signing up, with a chat id). Example:
```
Subject: Paala Guard 2026-01-11: WARN 2, WATCH 1, NONE 1 - 2 problem(s)
Farms: 5 active, 4 decided tonight.
Risk: WARN 2, WATCH 1, NONE 1.
Warned: F-AGR-001 (Agra).
Problems:
- No run tonight for 1 active farm(s): F-MZF-004 (Muzaffarpur)
- WARN but not cleared for sending (held in quiet hours, or the run had no message): F-HIS-002 (Hisar)
Info: rules only (Bedrock unavailable) for F-JAI-005.
```
- **What it never contains:** chat ids or farmer names, only farm ids and districts.
- **What "warned" means:** the agent cleared the warning for sending. Telegram delivery is checked in n8n, and problems there arrive as WF4 alerts.
- **Run it by hand:**
  ```bash
  aws lambda invoke --function-name <AdminSummaryFunctionName output> --payload '{"night_date":"2026-01-11"}' --cli-binary-format raw-in-base64-out out.json
  ```

**Alarms** (5-minute windows; "missing data" counts as OK):

| Alarm | Fires when |
|---|---|
| `paalaguard-agent-errors`, `-voice-speak-errors`, `-voice-listen-errors`, `-telegram-webhook-errors`, `-sqs-consumer-errors`, `-trigger-n8n-errors`, `-admin-summary-errors` | the Lambda had ≥ 1 error (unhandled exception or timeout) |
| `paalaguard-telegram-dlq-not-empty` | a Telegram update failed 3 times in the SQS consumer |
| `paalaguard-scheduler-dlq-not-empty` | a schedule delivery or a `trigger_n8n` call failed after its retries (evening, morning, summary) |
| `paalaguard-evening-schedule-failed` | the 16:30 schedule itself failed: target error, dropped invocation, or DLQ delivery failure |

- **Why the evening schedule has its own group:** Scheduler metrics exist only per schedule group, so the 16:30 schedule lives in `paalaguard-evening` and can be alarmed alone.
- **Who sees what:**
  - A failure inside n8n (e.g. the agent is down for one farm) is a WF4 alert.
  - A farm that never got a run shows up in the 17:30 summary.
- **No encryption on the topic, on purpose:** it isn't KMS-encrypted, because CloudWatch alarms can't publish to a topic using the AWS-managed SNS key. It carries no secrets or chat ids.

## Not in this stack

- n8n on Lightsail with Caddy (P3, `infra/n8n/`, `docs/n8n-hosting.md`)
- Amplify hosting for `web/` (P3, `amplify.yml`)
- Amazon Location API key (made by hand; public by design, restricted to the map actions and referers)
- Secret values, IAM users and budgets (by hand, `docs/aws-setup.md`)
