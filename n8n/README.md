# n8n/ – Paala Guard workflows

Owner: **P3**. Hosting: `docs/n8n-hosting.md`. API shapes: `docs/contracts.md`.

| File | Workflow | Status |
|---|---|---|
| `workflows/wf1_inbound.json` | WF1 Inbound (Telegram updates from the telegram-worker Lambda) | Skeleton: echo replies, placeholder nodes |
| – | WF2 Evening run | To do |
| – | WF3 Morning follow-up | To do |
| – | WF4 Error alerts | To do |

Rules: n8n never decides. It calls the agent and sends what the agent returns. Do not use the n8n **AI Agent** node. All user-facing Hindi comes from the agent (`shared/strings_hi.json`), never typed into n8n.

## WF1 Inbound

```
Inbound Webhook (POST /webhook/wf1-inbound, Header Auth X-N8N-Secret)
  └─ Route update (Switch)
       ├─ callback_query → Answer callback query → Call /agent/resume  → Reply: echo button
       ├─ location       → Call /agent/onboard                          → Reply: starting soon
       ├─ voice          → Call /voice/listen                           → Reply: starting soon
       ├─ text           →                                                 Reply: starting soon
       └─ other          → Ignore other updates
```
- The body is one Telegram [Update](https://core.telegram.org/bots/api#update) object.
- `answerCallbackQuery` runs **first** for every button tap, so the button stops spinning.
- The three `Call …` nodes are **No Operation placeholders**. Replace each with an HTTP Request node that sends the `X-Internal-Key` header from an n8n Header Auth credential.
- The Webhook node answers `200` as soon as it receives the update.

## 1. Create the credentials (once per n8n instance)

In n8n: **Overview → Credentials → Create**. The names must match exactly, so imported nodes find them.

| Credential name | Type | Value |
|---|---|---|
| `Paala Guard Telegram` | Telegram API | Access Token = `bot_token` from Secrets Manager `paalaguard/telegram` |
| `Paala Guard WF1 Webhook Secret` | Header Auth | Name `X-N8N-Secret`, Value = a random string (`openssl rand -hex 32`) |
| `Paala Guard Internal Key` (for the later HTTP Request nodes) | Header Auth | Name `X-Internal-Key`, Value = `internal_key` from `paalaguard/internal` |

Read a secret value only on your own machine, and paste it straight into n8n:
```bash
aws secretsmanager get-secret-value --region us-east-1 --secret-id paalaguard/telegram \
  --query SecretString --output text
```
The telegram-worker Lambda must send the same `X-N8N-Secret` value. Store it in Secrets Manager, not in Lambda environment variables or in git (see *Open points*).

## 2. Import the workflow

**In the n8n UI:** **Workflows → Add workflow → ⋯ menu → Import from File** → choose `n8n/workflows/wf1_inbound.json`.
Then open each node with a credential warning (Inbound Webhook, Answer callback query, both Reply nodes) and pick the credential from §1. Save, then **Publish/Activate** the workflow.

**From the server (CLI):**
```bash
scp -i <key.pem> n8n/workflows/wf1_inbound.json ubuntu@<STATIC_IP>:~/n8n/
ssh -i <key.pem> ubuntu@<STATIC_IP>
cd ~/n8n
docker compose cp wf1_inbound.json n8n:/home/node/wf1_inbound.json
docker compose exec -u node n8n n8n import:workflow --input=/home/node/wf1_inbound.json
```
You still need to select the credentials in the UI after a CLI import.

## 3. Test

Send yourself a fake Update. Use your own test chat id, from `getUpdates`; never commit it.
```bash
curl -s -X POST "https://<N8N_DOMAIN>/webhook/wf1-inbound" \
  -H "Content-Type: application/json" \
  -H "X-N8N-Secret: <value from the credential>" \
  -d '{"update_id":1,"message":{"message_id":1,"chat":{"id":<YOUR_TEST_CHAT_ID>,"type":"private"},"date":0,"text":"hello"}}'
```
- Expected: the bot sends "Paala Guard is starting soon" to your Telegram chat.
- Without the header: `403`.
- While the workflow is not active, use `/webhook-test/wf1-inbound` and press **Listen for test event** first.

To test a button tap, tap a real inline button. A fake `callback_query.id` makes `answerCallbackQuery` fail, which is expected.

## 4. Export and check for secrets before committing

Export (see `docs/n8n-hosting.md` §7), then copy the files into `n8n/workflows/`. Before every commit:
```bash
# 1. Bot tokens look like 123456789:AA...
grep -nE '[0-9]{8,10}:[A-Za-z0-9_-]{30,}' n8n/workflows/*.json
# 2. Long hex strings (internal_key, webhook secrets)
grep -nE '[a-f0-9]{32,}' n8n/workflows/*.json
# 3. Suspicious field names and chat ids
grep -niE '"(token|password|secret|apikey|api_key|x-internal-key|x-n8n-secret)"|chat_id|"chat":\{"id"' n8n/workflows/*.json
# 4. Pinned test data can contain real messages
grep -n '"pinData"' n8n/workflows/*.json
```
- **OK to commit:** a `credentials` block that holds only a credential **name** and **id**. n8n never exports the secret itself with `export:workflow`.
- **Not OK:**
  - any match from checks 1–3 outside such a block
  - a non-empty `pinData` (clear pinned data in the editor and export again)
  - a header value typed directly into an HTTP Request node instead of using a credential
- Run `git diff` and read it before pushing.

## Open points (need a decision or a contract PR)

- **Where the `X-N8N-Secret` value lives.** I suggest adding a key `n8n_webhook_secret` to `paalaguard/internal`, which the telegram-worker and trigger Lambdas read. That isn't in `docs/contracts.md` yet.
- **Text messages from known farmers.** `/agent/resume` needs `farm_id`, `night_date` and `flow`, which n8n doesn't know from a Telegram message (and n8n has no AWS access to look them up). The contract needs either `/agent/onboard` to accept any `chat_id` and route inside the agent, or a single inbound endpoint. Until that's decided, the text branch only echoes.
