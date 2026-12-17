# Paala Guard – AWS account setup

One shared AWS account, region **us-east-1**. Work through the steps in order and tick each box.
Never commit passwords, access keys or secret values.

> **Read step 0 first.** On the AWS **Free plan**, three parts of our stack are blocked:
> Amazon Transcribe, Bedrock cross-Region inference profiles, and Guardrails Standard tier (which needs cross-Region inference). The team must decide in step 0 before P1 and P2 build on them.

---

## 0. Check the account plan (decision needed)

- [ ] Console: account menu (top right) → **AWS Settings** / **Billing** → see "Free plan" or "Paid plan".

| Needed by Paala Guard | Free plan | Paid plan |
|---|---|---|
| Lambda, API Gateway, DynamoDB, S3, SQS, SNS, Secrets Manager, EventBridge, Cognito, Amplify, Polly, CloudWatch, ECR | Yes | Yes |
| Bedrock (in-Region models) | Yes | Yes |
| Bedrock cross-Region inference profiles (`us.` / `global.` ids) | **No** (no cross-Region features) | Yes |
| Guardrails **Standard** tier (needed for Hindi; Classic covers only English, French, Spanish) | **No** (needs cross-Region inference) | Yes |
| Amazon Transcribe (voice replies) | **No** (Paid plan only) | Yes |
| Lightsail, Location Service, Bedrock AgentCore | Yes | Yes |
| AWS Organizations | No – joining upgrades to Paid **and ends Free Tier credits at once** | – |

Options:
- **A. Upgrade to Paid plan** (Console → **Upgrade plan**). Remaining credits keep applying. You can set a monthly spend limit (from USD 20). **Cannot be undone.** Do this only by the console upgrade, never by joining AWS Organizations.
- **B. Stay on Free plan** and change the design: in-Region Bedrock models only, Guardrails Classic tier, no Transcribe (button replies only).

Record the decision here: `Plan: ____  Decided by: ____  Date: ____`

---

## 1. Root user

- [ ] Sign in as root → account menu → **Security credentials** → **Multi-factor authentication (MFA)** → **Assign MFA device** (authenticator app or passkey).
- [ ] Delete any root access keys on the same page. Root has none by default; keep it that way.
- [ ] Use root only for billing and plan changes. Daily work uses IAM users.

## 2. One IAM user per teammate

Do **not** use AWS Organizations or IAM Identity Center (see step 0).

- [ ] Console: **IAM → User groups → Create group** – one per role: `pg-p1-agent`, `pg-p2-backend`, `pg-p3-frontend` (policies in §8).
- [ ] Console: **IAM → Users → Create user** – `p1-<name>`, `p2-<name>`, `p3-<name>`; tick **Provide user access to the console**, **Users must create a new password at next sign-in**; add to the matching group.
- [ ] Each teammate, after first sign-in: **Security credentials → Assign MFA device**.
- [ ] Each teammate who uses the CLI or SAM: **Security credentials → Create access key → Command Line Interface**, then on their own laptop:
  ```bash
  aws configure          # paste key id + secret, region us-east-1, output json
  aws sts get-caller-identity
  ```
  Keys stay in `~/.aws/credentials` only. Never in the repo, `.env` files, n8n or chat.

CLI alternative for an admin:
```bash
aws iam create-group --group-name pg-p2-backend
aws iam create-user --user-name p2-<name>
aws iam add-user-to-group --user-name p2-<name> --group-name pg-p2-backend
aws iam create-login-profile --user-name p2-<name> --password-reset-required --password '<temporary, share privately>'
```

## 3. Budgets

Console: **Billing and Cost Management → Budgets → Create budget**.

- [ ] **Zero-spend budget**: **Use a template → Zero spend budget**, add every teammate's email.
- [ ] **USD 25 monthly cost budget**: **Customize → Cost budget**, amount 25, alerts at 50 %, 80 % (actual) and 100 % (forecasted).
- [ ] In both, under **Advanced options**, untick **Credits** so alerts show real usage while credits pay the bill.

CLI (replace `<ACCOUNT_ID>` and email):
```bash
aws budgets create-budget --account-id <ACCOUNT_ID> \
  --budget '{"BudgetName":"pg-zero-spend","BudgetLimit":{"Amount":"0.01","Unit":"USD"},"TimeUnit":"MONTHLY","BudgetType":"COST","CostTypes":{"IncludeCredit":false}}' \
  --notifications-with-subscribers '[{"Notification":{"NotificationType":"ACTUAL","ComparisonOperator":"GREATER_THAN","Threshold":0.01,"ThresholdType":"ABSOLUTE_VALUE"},"Subscribers":[{"SubscriptionType":"EMAIL","Address":"team@example.com"}]}]'

aws budgets create-budget --account-id <ACCOUNT_ID> \
  --budget '{"BudgetName":"pg-usd-25","BudgetLimit":{"Amount":"25","Unit":"USD"},"TimeUnit":"MONTHLY","BudgetType":"COST","CostTypes":{"IncludeCredit":false}}' \
  --notifications-with-subscribers '[{"Notification":{"NotificationType":"ACTUAL","ComparisonOperator":"GREATER_THAN","Threshold":80,"ThresholdType":"PERCENTAGE"},"Subscribers":[{"SubscriptionType":"EMAIL","Address":"team@example.com"}]},{"Notification":{"NotificationType":"FORECASTED","ComparisonOperator":"GREATER_THAN","Threshold":100,"ThresholdType":"PERCENTAGE"},"Subscribers":[{"SubscriptionType":"EMAIL","Address":"team@example.com"}]}]'
```

## 4. Region

- [ ] Console: region selector (top right) → **US East (N. Virginia) us-east-1**. Check it every session.
- [ ] CLI: `aws configure set region us-east-1`
- [ ] Every SAM, CLI and SDK call uses `us-east-1`. No resources in any other region.

## 5. Bedrock models

There is no Model access page any more; serverless models are enabled on first use. Anthropic models still need the one-time **First Time Use** form.

- [ ] Console: **Amazon Bedrock → Model catalog** → pick an Anthropic Claude model → submit the use-case form (a GitHub or project URL is fine as the website).
- [ ] List what this account can call (P1 picks; Nova as fallback):
  ```bash
  # In-Region (on-demand) model ids
  aws bedrock list-foundation-models --region us-east-1 \
    --query "modelSummaries[?contains(inferenceTypesSupported,'ON_DEMAND')].[modelId,providerName]" --output table

  # Inference profile ids (us./global. = cross-Region; Paid plan only, see step 0)
  aws bedrock list-inference-profiles --region us-east-1 \
    --query "inferenceProfileSummaries[].[inferenceProfileId,status]" --output table
  ```
- [ ] Test each chosen id:
  ```bash
  aws bedrock-runtime converse --region us-east-1 --model-id <ID> \
    --messages '[{"role":"user","content":[{"text":"Say OK"}]}]'
  ```
- [ ] Record the ids. They become SAM parameters, never hard-coded:

| Use | Parameter | Id | Tested by / date |
|---|---|---|---|
| Primary (Claude) | `BedrockModelId` | | |
| Fallback (Amazon Nova) | `BedrockFallbackModelId` | | |

## 6. Free-plan checks for Lightsail, Location, AgentCore (and Transcribe)

Run each one. An `AccessDenied` error that mentions a service control policy (SCP) means the plan blocks the service.

```bash
aws lightsail get-instances --region us-east-1                          # n8n host (P3)
aws location list-maps --region us-east-1                               # dashboard map (P3); Leaflet if blocked
aws bedrock-agentcore-control list-agent-runtimes --region us-east-1    # optional extra (P1)
aws transcribe list-transcription-jobs --region us-east-1               # voice replies (P2)
```

| Service | Result (OK / blocked) | Checked by |
|---|---|---|
| Lightsail | | |
| Location Service | | |
| Bedrock AgentCore | | |
| Transcribe | | |

## 7. Secrets (Secrets Manager, us-east-1)

| Secret name | JSON keys | Read by |
|---|---|---|
| `paalaguard/telegram` | `bot_token`, `webhook_secret` | Telegram ingest Lambda, voice Lambdas, n8n (bot token only) |
| `paalaguard/internal` | `internal_key` | `/agent/*` and `/voice/*` auth check; n8n sends it as `X-Internal-Key` |

- `bot_token`: from @BotFather.
- `webhook_secret`: `openssl rand -hex 32` (Telegram allows `A-Z a-z 0-9 _ -`, 1–256 chars).
- `internal_key`: `openssl rand -hex 32`.

Create from a file **outside the repo**, so values never reach shell history or git:
```bash
cd ~ && umask 077
printf '{"bot_token":"%s","webhook_secret":"%s"}' "<BOT_TOKEN>" "$(openssl rand -hex 32)" > pg-telegram.json
printf '{"internal_key":"%s"}' "$(openssl rand -hex 32)" > pg-internal.json
aws secretsmanager create-secret --region us-east-1 --name paalaguard/telegram --secret-string file://pg-telegram.json
aws secretsmanager create-secret --region us-east-1 --name paalaguard/internal --secret-string file://pg-internal.json
rm pg-telegram.json pg-internal.json
```
Console alternative: **Secrets Manager → Store a new secret → Other type of secret → Key/value**.

The SAM stack only **references** these secrets by name and never creates them.

## 8. Least-privilege notes

- **Root**: billing and plan changes only, MFA on, no access keys.
- **Groups** (attach AWS managed policies for the hackathon, tighten later):

| Group | Needs |
|---|---|
| `pg-p1-agent` | Bedrock invoke + Guardrails, ECR push for the agent image, CloudWatch Logs read, DynamoDB read on Paala Guard tables |
| `pg-p2-backend` | Deploy the SAM stack: CloudFormation, IAM roles **for the stack only**, Lambda, API Gateway, DynamoDB, S3, SQS, SNS, EventBridge Scheduler, Cognito, Secrets Manager, ECR, CloudWatch |
| `pg-p3-frontend` | Amplify, Lightsail, Location Service, Cognito read, CloudWatch Logs read |

- **Lambda execution roles** (in the SAM template): one role per function, scoped to exact ARNs, such as named tables, the audio bucket, the queue and the two secret ARNs. No `*` resources except where AWS requires it.
- **Bedrock**: allow `bedrock:InvokeModel` / `Converse` only on the chosen model and profile ARNs, plus `bedrock:ApplyGuardrail` on the one guardrail.
- **n8n never gets AWS credentials.** It calls the API with `X-Internal-Key` only.
- **Frontend gets no secrets.** Cognito JWT only. Dashboard responses never include `chat_id`.
- **Audio bucket** is private; clients get short-lived presigned URLs.
- Remove all teammate IAM users and access keys after the hackathon.
