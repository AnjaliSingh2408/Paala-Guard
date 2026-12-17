# infra/ – Paala Guard SAM stack

Owner: **P2 (AWS backend lead)**. Region: `us-east-1`. API shapes: `docs/contracts.md`. Account setup: `docs/aws-setup.md`.

No template yet. This file lists what the stack **will** contain.

## Parameters

| Parameter | Purpose |
|---|---|
| `Stage` | e.g. `dev` |
| `BedrockModelId` | Primary Claude id (from `docs/aws-setup.md` §5) |
| `BedrockFallbackModelId` | Amazon Nova id |
| `N8nBaseUrl` | `https://<lightsail-host>` (Caddy HTTPS) for WF1–WF3 webhooks |
| `AlertEmail` | SNS subscription for alerts |

## Resources

| Group | Resource | Notes |
|---|---|---|
| Data | DynamoDB `Farms` | PK `farm_id` |
| | DynamoDB `Runs` | PK `farm_id`, SK `night_date`; GSI `by_night` (PK `night_date`) |
| | DynamoDB `Feedback` | PK `farm_id`, SK `night_date` |
| | DynamoDB `AdviceLibrary` | PK `advice_id` |
| | DynamoDB `Checkpoints` | PK `thread_id` |
| | DynamoDB `AudioCache` | PK `message_hash` |
| | S3 audio bucket | Private, block public access, presigned URLs only |
| Secrets | `paalaguard/telegram`, `paalaguard/internal` | **Referenced by name only, created by hand** |
| API | API Gateway HTTP API | All routes in `docs/contracts.md` §3.1 |
| | Cognito JWT authorizer | `/farms*`, `/backtest`, `/simulate/*` |
| | Lambda authorizer (X-Internal-Key) | `/agent/*`, `/voice/*` |
| Cognito | User pool + app client | Dashboard sign-in (used by Amplify app) |
| Telegram | `telegram-ingest` Lambda | Checks secret header, enqueues, returns 200 |
| | SQS queue + DLQ | Telegram updates |
| | `telegram-worker` Lambda | SQS consumer → n8n WF1 webhook |
| Agent | `agent` Lambda (container image, ECR) | `/agent/onboard`, `/evening`, `/morning`, `/resume`; code in `agent/` (P1) |
| | Bedrock Guardrail | Standard tier (needs Paid plan, see `docs/aws-setup.md` step 0) |
| Voice | `voice-speak` Lambda | Polly Kajal neural hi-IN → ffmpeg OGG/Opus → S3 + AudioCache |
| | `voice-listen-start` / `voice-listen-status` Lambdas | Async Transcribe hi-IN job (Paid plan only) |
| Dashboard | `farms-list`, `farm-runs`, `backtest` Lambdas | Never return `chat_id` |
| | `simulate-evening` Lambda | Returns 202, runs the evening flow async |
| | `simulate-reply` Lambda | Same result shape as `/agent/resume` |
| Schedules | EventBridge Scheduler `evening` | `cron(30 16 * * ? *)`, timezone `Asia/Kolkata` |
| | EventBridge Scheduler `morning` | `cron(30 7 * * ? *)`, timezone `Asia/Kolkata` |
| | `schedule-trigger` Lambda | Calls n8n WF2 (evening) / WF3 (morning) |
| Alerts | SNS topic | Email to `AlertEmail`; used by WF4 and alarms |
| | CloudWatch alarms | DLQ not empty, Lambda errors, agent duration > 25 s |
| | Log groups | 7-day retention |

One IAM execution role per Lambda, scoped to exact ARNs (`docs/aws-setup.md` §8).

## Outputs

`ApiUrl`, `UserPoolId`, `UserPoolClientId`, `AudioBucketName`, `AlertTopicArn`.

## Not in this stack

- n8n on Lightsail with Caddy (P3)
- Amplify hosting for `web/` (P3)
- Amazon Location map / API key, or Leaflet fallback (P3)
- AgentCore Runtime + proxy Lambda (optional extra, P1)
- Secrets values, IAM users, budgets (by hand, `docs/aws-setup.md`)
