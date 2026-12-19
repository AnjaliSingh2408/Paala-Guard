# infra/ – Paala Guard SAM stack

Owner: **P2 (AWS backend lead)**.
- **Where:** region `us-east-1`, stack `paalaguard`.
- **Related docs:** API shapes are in `docs/contracts.md`, account setup is in `docs/aws-setup.md`, and endpoint checks are in `infra/API-CHECKS.md`.

The template is checked with `sam validate --lint`. Run it again after every change:
```bash
cd infra && sam validate --lint
```

## Deploy, step by step

### 0. Prerequisites (once per laptop)

| Tool | Why | Check |
|---|---|---|
| AWS account, with Bedrock model access in `us-east-1` | everything runs there; model access per `docs/aws-setup.md` | `aws sts get-caller-identity` |
| AWS CLI v2 | scripts and deploy | `aws --version` |
| AWS SAM CLI | build and deploy | `sam --version` |
| Docker Desktop (running) | `sam build` builds the agent and voice_speak **container images** for arm64. Docker Desktop's emulation handles arm64 on x86 laptops | `docker info` |
| Python 3.12 | scripts and tests | `python --version` |
| Node.js 20.19+ or 22.12+ | the dashboard (Vite) | `node --version` |
| `openssl`, `curl`, Git Bash (Windows) | `create_secrets.sh`, `set_telegram_webhook.sh` | |
| A Telegram bot token | from @BotFather | |
| An n8n server with HTTPS | `docs/n8n-hosting.md` (Lightsail + Caddy, `infra/n8n/`) | `https://<n8n domain>` opens |

```bash
aws configure          # region us-east-1
```

### 1. Secrets (once)
```bash
bash scripts/create_secrets.sh
```
It asks for the bot token and generates the rest. It creates two secrets, and never prints or saves their values:
- `paalaguard/telegram`: `bot_token`, `webhook_secret`
- `paalaguard/internal`: `internal_key`, `n8n_webhook_secret`

The template references them **by name only**.

### 2. Settings
In `infra/samconfig.toml` → `parameter_overrides`, set:
- `AmplifyOrigin`: the dashboard URL, used for CORS (`localhost:5173` is always allowed). Not known yet? Leave it and come back after step 9.
- `N8nBaseUrl`: e.g. `https://n8n.example.com`.
- `N8nWf1Url`: e.g. `https://n8n.example.com/webhook/wf1-inbound`.
- `AdminEmail`: where the evening summary and the alarms go.
- `BedrockModelId`, `BedrockFallbackModelId`, `GuardrailId`: optional; empty means rules only. See `docs/aws-setup.md`.

### 3. Build and deploy
```bash
cd infra
sam validate --lint
sam build                 # Docker must be running
sam deploy                # shows the change set; answer y
cd ..
```
- **First deploy:** SAM creates the S3 bucket and the ECR repositories for the images itself (`resolve_s3`, `resolve_image_repos`).
- **Confirm the email:** open the email "AWS Notification – Subscription Confirmation" sent to `AdminEmail` and confirm it. Until then nothing arrives.

### 4. Seed the farms
```bash
python scripts/seed_tables.py            # adds the 5 seed farms; existing farms (and learned offsets) are kept
```
- **Chat ids:** the seed farms carry no chat id (`shared/seed/farms.json` has placeholders, and real chat ids never go in git), so n8n skips them. To give a seed farm your **test** chat:
  ```bash
  aws dynamodb update-item --region us-east-1 --table-name paalaguard-Farms --key '{"farm_id":{"S":"F-AGR-001"}}' \
    --update-expression "SET chat_id = :c" --expression-attribute-values '{":c":{"N":"<your test chat id>"}}'
  ```
- **Or sign up:** message the bot from a new chat once the webhook is set (step 5). Sign-up creates a farm with that chat.

### 5. Telegram webhook
```bash
bash scripts/set_telegram_webhook.sh     # points the bot at <ApiUrl>/telegram/webhook with the secret header
```

### 6. n8n
Follow `n8n/README.md`. In short:
1. **Credentials,** with these exact names:
   - `Paala Guard Telegram` (bot token)
   - `Paala Guard WF1 Webhook Secret` (`X-N8N-Secret` = `n8n_webhook_secret`)
   - `Paala Guard Internal Key` (`X-Internal-Key` = `internal_key`)

   Read the values with `aws secretsmanager get-secret-value` on your own machine only.
2. **Import in order:** WF4 → WF1 → WF2 → WF3. The CLI import keeps the fixed ids, so the error workflow stays linked.
3. **In each workflow's Config:**
   - `API_BASE` and `AGENT_BASE` = the stack output `ApiUrl`.
   - WF4: `TEAM_CHAT_ID` = the team group chat id.
4. **Activate all four.** Imported workflows start inactive.

### 7. Dashboard user (no self sign-up)
```bash
POOL=$(aws cloudformation describe-stacks --region us-east-1 --stack-name paalaguard \
  --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
aws cognito-idp admin-create-user --region us-east-1 --user-pool-id "$POOL" --username you@example.com \
  --user-attributes Name=email,Value=you@example.com Name=email_verified,Value=true
```
Cognito emails a temporary password. At the first sign-in the dashboard asks for a new one.

### 8. Dashboard locally
```bash
bash scripts/web_env.sh                  # writes web/.env from the stack outputs (public ids only)
cd web && npm install && npm run dev     # http://localhost:5173
```

### 9. Amplify Hosting
1. In Amplify: **Create app → GitHub** → this repo, branch `main`. `amplify.yml` (repo root, `appRoot: web`) is picked up.
2. Under **Environment variables**, set the `VITE_*` names from the table below. They are public ids only, never keys. Copy the values from `web/.env`.
3. Under **Rewrites and redirects**, add the single-page-app rule, so a reload of `/farms/F-AGR-001` works:
   - Source: `</^[^.]+$|\.(?!(css|gif|ico|jpg|js|png|txt|svg|woff|woff2|ttf|map|json|webp)$)([^.]+$)/>`
   - Target: `/index.html`
   - Type: `200 (Rewrite)`
4. Copy the app URL (e.g. `https://main.d1234abcd.amplifyapp.com`). Set it as `AmplifyOrigin` in `samconfig.toml` and run `sam deploy` again, so the API allows it (CORS).
5. If you use the Amazon Location map, add that URL to the key's allowed referers.

### 10. Check it
- `curl <ApiUrl>/health` should answer `{"ok": true}`.
- Then follow `infra/API-CHECKS.md`: internal routes, a Cognito token, the dashboard routes and `/simulate/*`.
- Before each rehearsal: `python scripts/reset_demo.py` (see *Demo control*).

### Update or remove
- **Update:** change the code or template, then `sam build && sam deploy`. Re-import a changed n8n workflow.
- **Remove:** `sam delete --stack-name paalaguard`. This **deletes the tables and their data** (farms, runs, feedback). The secrets stay; delete them by hand if wanted.

## What the stack contains

| Group | Resources |
|---|---|
| Tables | `paalaguard-Farms` (PK `farm_id`), `-Runs` (PK `farm_id`, SK `night_date`, **GSI `by_night`** on `night_date`), `-Feedback` (PK `farm_id`, SK `night_date`), `-LangGraphCheckpoints` (PK/SK, TTL `ttl`), `-AudioCache` |
| Storage | S3 audio bucket: private, HTTPS only; `audio/` and `audio-in/` expire after 30 days; `backtest/` is kept |
| Secrets | **References only** (`TelegramSecretName`, `InternalSecretName`); each role may read only its secret |
| Auth | Cognito user pool (admin-created users, email sign-in) and app client (no secret; SRP for the dashboard, password flow for CLI checks) |
| API | HTTP API with CORS for `AmplifyOrigin` + `localhost:5173` and the JWT authorizer `CognitoJwt` (issuer = the user pool, audience = the app client) |
| Queues | `TelegramQueue` + `TelegramDLQ` (3 tries); `SchedulerDLQ` for failed schedule deliveries and `trigger_n8n` calls |
| Schedules | EventBridge Scheduler, Asia/Kolkata: 16:30 → WF2 (in its own group `paalaguard-evening`), 07:30 and 10:00 → WF3, 17:30 → admin summary |
| Admin | SNS topic `paalaguard-admin` (+ email subscription), 10 CloudWatch alarms |

**Routes**

| Route | Lambda | Auth |
|---|---|---|
| `GET /health` | HealthFunction | none |
| `POST /telegram/webhook` | TelegramWebhookFunction → SQS → SqsConsumerFunction → n8n WF1 | Telegram secret header (checked in code) |
| `ANY /agent/{proxy+}` (`onboard`, `evening`, `morning`, `resume`) | AgentFunction (image) | `X-Internal-Key` (checked in code) |
| `POST /voice/speak` | VoiceSpeakFunction (image) | `X-Internal-Key` |
| `POST /voice/listen`, `GET /voice/listen/{job_id}` | VoiceListenFunction | `X-Internal-Key` |
| `GET /internal/farms-for-run`, `GET /internal/runs` | InternalApiFunction | `X-Internal-Key` (these include `chat_id`, for n8n only) |
| `GET /farms`, `GET /farms/{id}/runs`, `GET /backtest` | DashboardApiFunction | Cognito JWT (never `chat_id`) |
| `POST /simulate/evening`, `POST /simulate/reply` | SimulateFunction | Cognito JWT |

`TriggerN8nFunction` and `AdminSummaryFunction` are started by the schedules, not by HTTP. Each function has its own role, limited to the exact tables, index, secret, topic or function it uses.

**Removed in the template review:**
- the `AdviceLibrary` table: nothing read it. The advice library is the file `agent/paalaguard/data/advice_library.json`, bundled into the agent image (contracts §1.4).
- two unused secret-ARN outputs.

**Outputs:**
- `ApiUrl`, `TelegramWebhookUrl`
- `UserPoolId`, `UserPoolClientId`
- `FarmsTableName`, `RunsTableName`, `FeedbackTableName`, `CheckpointsTableName`, `AudioCacheTableName`, `AudioBucket`
- `TelegramQueueUrl`, `TelegramDLQUrl`, `SchedulerDLQUrl`
- `AgentFunctionName`, `AdminTopicArn`, `AdminSummaryFunctionName`

## Environment variables (names only)

Values come from the template (Lambdas), Amplify/`web/.env` (dashboard) or the n8n server `.env`. **No secret is ever an environment variable in AWS.** Functions read secrets from Secrets Manager by name. Names marked *local only* exist for local runs and tests and must never be set in AWS.

| Where | Names |
|---|---|
| AgentFunction | `FARMS_TABLE`, `RUNS_TABLE`, `FEEDBACK_TABLE`, `CHECKPOINTS_TABLE`, `BEDROCK_MODEL_ID`, `BEDROCK_FALLBACK_MODEL_ID`, `GUARDRAIL_ID`, `GUARDRAIL_VERSION`, `INTERNAL_SECRET_ID`, `COMPOSE_WITH_LLM`; set in the image: `STRINGS_PATH`; *local only:* `INTERNAL_KEY` |
| TelegramWebhookFunction | `QUEUE_URL`, `TELEGRAM_SECRET_ID`; *local only:* `TELEGRAM_WEBHOOK_SECRET` |
| SqsConsumerFunction | `N8N_WF1_URL`, `N8N_SECRET_ID`; *local only:* `N8N_WEBHOOK_SECRET` |
| VoiceSpeakFunction | `AUDIO_BUCKET`, `AUDIO_CACHE_TABLE`, `INTERNAL_SECRET_ID`, `TELEGRAM_SECRET_ID`; *local only:* `INTERNAL_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_API_BASE`, `FFMPEG_PATH` |
| VoiceListenFunction | `AUDIO_BUCKET`, `TELEGRAM_SECRET_ID`, `INTERNAL_SECRET_ID`; *local only:* `TELEGRAM_API_BASE` |
| TriggerN8nFunction | `N8N_BASE_URL`, `N8N_SECRET_ID`; *local only:* `N8N_WEBHOOK_SECRET` |
| InternalApiFunction | `FARMS_TABLE`, `RUNS_TABLE`, `INTERNAL_SECRET_ID`; *local only:* `INTERNAL_KEY` |
| DashboardApiFunction | `FARMS_TABLE`, `RUNS_TABLE`, `FEEDBACK_TABLE`, `AUDIO_BUCKET` |
| SimulateFunction | `TRIGGER_FUNCTION`, `N8N_WF2_URL`, `FARMS_TABLE`, `INTERNAL_SECRET_ID`; *local only:* `AGENT_BASE_URL`, `INTERNAL_KEY` |
| AdminSummaryFunction | `FARMS_TABLE`, `RUNS_TABLE`, `ADMIN_TOPIC_ARN` |
| Dashboard (Amplify / `web/.env`; public values only) | `VITE_API_BASE_URL`, `VITE_USER_POOL_ID`, `VITE_USER_POOL_CLIENT_ID`, `VITE_USE_MOCKS` (dev only), `VITE_DEMO_DATE`, `VITE_LOCATION_API_KEY` (public by design, restricted), `VITE_LOCATION_REGION`, `VITE_LOCATION_STYLE` |
| n8n server (`infra/n8n/.env`, never committed) | `N8N_DOMAIN`, `ACME_EMAIL`, `N8N_ENCRYPTION_KEY` |
| n8n workflow Config nodes (set in n8n, not env vars) | `API_BASE`, `AGENT_BASE` (WF1–WF3), `TEAM_CHAT_ID` (WF4) |
| Scripts (your shell) | standard AWS CLI credentials and region only |

## Demo control (`/simulate/*`)

The dashboard's Demo control page uses these routes, signed in with Cognito.

| Route | What it does |
|---|---|
| `POST /simulate/evening?date=YYYY-MM-DD`, optional body `{"farm_ids": [...]}` | Checks the date (a real date, at most 7 days ahead) and the farm ids, then starts `TriggerN8nFunction` **asynchronously** for WF2 and returns `202 {"accepted": true, "night_date", "farm_ids"}` at once. It never calls the agent itself: WF2 calls `/agent/evening` once per farm. A second click sends nothing new (one warning per farm per night). Between 21:00 and 07:00 IST the response has `"quiet_hours": true` |
| `POST /simulate/reply` `{"farm_id", "night_date", "reply"[, "flow"]}` | Acts as the farmer: calls `POST /agent/resume` on this API with `X-Internal-Key` and returns the agent's answer plus `offset` and `farm_deleted`. `flow` defaults to `evening` for `ack`/`more`, else `morning` |

Each farm gets at most one warning per night, so a second rehearsal of the same night sends nothing. Reset first:
```bash
python scripts/reset_demo.py --dry-run     # what would be deleted
python scripts/reset_demo.py               # type RESET to confirm
```
- **What it resets:** for `demo_date` and the next day, it deletes the **seed farms'** Runs, Feedback and LangGraph checkpoints and sets their offsets back to 0. It refuses any farm not in `shared/seed/farms.json`.
- **What it only reports:** a seed farm deleted in a rehearsal (re-run `seed_tables.py`) or one paused with "stop" (send START from that chat).

## Admin summary and alarms

Everything goes to the SNS topic `paalaguard-admin`. Confirm the subscription email first.

**Evening summary (17:30 IST).** `AdminSummaryFunction` reads tonight's Runs through the GSI `by_night` and compares them with the farms n8n should have run (unpaused, not signing up, with a chat id). Example:
```
Subject: Paala Guard 2026-01-11: WARN 2, WATCH 1, NONE 1 - 2 problem(s)
Farms: 5 active, 4 decided tonight.
Risk: WARN 2, WATCH 1, NONE 1.
Warned: F-AGR-001 (Agra).
Problems:
- No run tonight for 1 active farm(s): F-MZF-004 (Muzaffarpur)
- WARN but not cleared for sending (held in quiet hours, or the run had no message): F-HIS-002 (Hisar)
```
- **What it never contains:** chat ids or farmer names.
- **What "warned" means:** the agent cleared the warning for sending. Telegram delivery problems arrive as WF4 alerts from n8n.
- **Run it by hand:**
  ```bash
  aws lambda invoke --function-name <AdminSummaryFunctionName output> --payload '{"night_date":"2026-01-11"}' --cli-binary-format raw-in-base64-out out.json
  ```

**Alarms** (5-minute windows; missing data counts as OK):

| Alarm | Fires when |
|---|---|
| `paalaguard-agent-errors`, `-voice-speak-errors`, `-voice-listen-errors`, `-telegram-webhook-errors`, `-sqs-consumer-errors`, `-trigger-n8n-errors`, `-admin-summary-errors` | the Lambda had ≥ 1 error (unhandled exception or timeout) |
| `paalaguard-telegram-dlq-not-empty` | a Telegram update failed 3 times in the SQS consumer |
| `paalaguard-scheduler-dlq-not-empty` | a schedule delivery or a `trigger_n8n` call failed after its retries |
| `paalaguard-evening-schedule-failed` | the 16:30 schedule failed: target error, dropped invocation, or DLQ delivery failure (Scheduler metrics exist only per schedule group, hence its own group) |

- **Failures inside n8n** are WF4 alerts.
- **A farm that never got a run** shows in the 17:30 summary.
- **The topic is not KMS-encrypted, on purpose:** CloudWatch alarms can't publish to a topic using the AWS-managed SNS key. It carries no secrets or chat ids.

## Not in this stack
- n8n on Lightsail with Caddy (P3; `infra/n8n/`, `docs/n8n-hosting.md`)
- Amplify Hosting for `web/` (P3; `amplify.yml`)
- The Amazon Location API key (made by hand; public by design, restricted to the map actions and referers)
- Secret values, IAM users and budgets (by hand; `docs/aws-setup.md`)
