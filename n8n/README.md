# n8n/ – Paala Guard workflows

Owner: **P3**. Hosting: `docs/n8n-hosting.md`. API shapes: `docs/contracts.md`.

| File | Workflow | Status |
|---|---|---|
| `workflows/wf1_inbound.json` | WF1 Inbound (Telegram updates from the telegram-worker Lambda) | Connected to the agent and voice APIs; known chats from a Code node until F8 |
| `workflows/wf2_evening.json` | WF2 Evening run (16:30 IST, called by the schedule Lambda) | Working with seed farms; swap to `/internal/farms-for-run` in F8 |
| `workflows/wf3_morning.json` | WF3 Morning follow-up (07:30 IST, called by the schedule Lambda) | Working with seed farms; swap to `/internal/farms-for-run` in F8 |
| – | WF4 Error alerts | To do |

Rules: n8n never decides. It calls the agent and sends what the agent returns. Do not use the n8n **AI Agent** node. All user-facing Hindi comes from the agent (`shared/strings_hi.json`), never typed into n8n.

## WF1 Inbound

```
Inbound Webhook (POST /webhook/wf1-inbound, Header Auth X-N8N-Secret) → Config → Route update
  ├─ callback_query → Answer callback query → Parse callback (action|farm_id|night_date)
  │                   → /agent/resume {farm_id, night_date, flow, reply: callback_data}
  ├─ location       → /agent/onboard {chat_id, reply: "location:<lat>,<lon>"}
  ├─ voice          → Known chat? → /voice/listen → Wait 5 s → GET /voice/listen/{job_id}
  │                   (IN_PROGRESS: wait again, up to 8 tries) → text, or "" if not understood
  │                   → known farm: /agent/resume (morning, yesterday)   unknown: /agent/onboard
  ├─ text           → Known chat? → known farm: /agent/resume (morning, yesterday)
  │                                 unknown chat: /agent/onboard {chat_id, reply}
  └─ other          → ignored
every agent reply → Has reply? → Two buttons? → Telegram "Reply with buttons" / "Reply text only"
```
- **Button taps:** `answerCallbackQuery` always runs **first**, so the button stops spinning.
  - `ack`/`more` are sent to the agent as flow `evening`.
  - `frost_*`/`acted_*` are sent as flow `morning`.
- **The agent decides the reply.** It returns `message.buttons[i] = {key, text_hi, action}`, and n8n builds `callback_data = <action>|<farm_id>|<night_date>`. So "Yes" after the frost question becomes `acted_yes|…`, without n8n knowing which question it was.
- **Voice that can't be understood** (a failed job, `fallback:true`, empty text, or still running after 8 tries): n8n sends `reply: ""`. The agent answers with `voice_retry`, asking the farmer to tap the buttons.
- **Known chats:** until F8, the two **Known chat?** Code nodes hold `test chat id → farm_id`. In F8, replace both with `GET /internal/farm-by-chat` (P2).
- **Assumption for text and voice from known farms:** they're treated as an answer to the **morning** question about **yesterday**. Button taps carry their own farm and night, so they're always exact.
- **If an agent call fails,** the farmer gets no reply, and WF4 will alert.

## WF3 Morning follow-up

```
WF3 Webhook (POST /webhook/wf3-morning, X-N8N-Secret) → Config (night_date = body.night_date or YESTERDAY in Asia/Kolkata)
  → Seed farms (until F8) → Skip paused → Loop farms
       → /agent/morning {farm_id, night_date}
            ├─ error → failed
            ├─ send + 2 buttons → Telegram question with buttons frost_yes|farm|night, frost_no|farm|night → asked
            └─ otherwise → skipped
  → Summary {night_date, asked, skipped, failed, details[]}
```
- **Which farms are asked:**
  - Until F8, every seed farm is asked.
  - In F8, enable **F8: GET /internal/farms-for-run (WARN, WATCH)**, which returns only the farms whose Run for `night_date` was WARN or WATCH, and remove Seed farms.
- **Where the answers go:** they arrive in WF1 as button taps. The agent then asks `q_acted` with `acted_yes`/`acted_no` buttons, and finally says `thanks`, or `learn_earlier` when frost came on a night it hadn't warned about.

**After importing WF3:**
- Set `API_BASE` and `AGENT_BASE` in **Config**.
- Put your test chat ids in **Seed farms**.
- Pick the credentials on the Webhook, Agent morning and Send question nodes.

**Test:**
```bash
curl -s -X POST "https://<N8N_DOMAIN>/webhook/wf3-morning" -H "X-N8N-Secret: <n8n_webhook_secret>" \
  -H "Content-Type: application/json" -d '{"night_date":"<DEMO_DATE>"}'
```
Tap **हाँ** ("yes") on the question. WF1 should answer, and the next question should have new buttons.

## WF2 Evening run

```
WF2 Webhook (POST /webhook/wf2-evening, Header Auth X-N8N-Secret, answers at once)
  → Config (API_BASE, AGENT_BASE, night_date = body.night_date or today in Asia/Kolkata)
  → Seed farms (until F8) → Skip paused → Loop farms (1 at a time)
        → Agent evening  POST {AGENT_BASE}/agent/evening {farm_id, night_date}
             ├─ error ───────────────────────────────────────────────→ Outcome: failed ──┐
             └─ WARN and send?                                                            │
                  ├─ yes → Speak + send voice  POST {API_BASE}/voice/speak               │
                  │          {text_hi, chat_id}  (the Lambda sends the voice note)        │
                  │        → Send warning text (Telegram sendMessage + ack/more buttons)  │
                  │             ├─ ok    → Outcome: warned ───────────────────────────────┤
                  │             └─ error → Outcome: send failed ──────────────────────────┤
                  └─ no  → Outcome: watch/none (nothing sent) ────────────────────────────┤
        ◄────────────────────────────────────────────────────────────── back to Loop farms ┘
  → Summary  {night_date, warned, watch, none, failed, details[]}
```
- **Why the voice is sent by `/voice/speak`:**
  - n8n's Telegram node has no *Send Voice* operation.
  - Calling the Bot API from an HTTP Request node would put the bot token in the workflow.
  - So with `chat_id`, `/voice/speak` sends the voice note itself, first by presigned URL and, if Telegram can't fetch that, by uploading the file. It returns `sent: true|false`.
  - The text message is always sent afterwards, so if the voice fails the farmer still gets the text.
- **Buttons:**
  - The labels come from the agent (`message.buttons[i].text_hi`, taken from `strings_hi.json`).
  - The callback data is `ack|<farm_id>|<night_date>` and `more|<farm_id>|<night_date>`, at most 30 bytes.
- **WATCH or NONE:** nothing is sent. WARN with `send:false` (already sent tonight, or paused) counts as `none`, with a note.
- **One farm failing doesn't stop the others:** its outcome is `failed` and the loop goes on.
- **Where to see the summary:** the webhook answers straight away, because 5 farms can take more than 30 s. The summary is the output of the **Summary** node in the execution log. WF4 will alert on `failed > 0`.

**After importing WF2:**
1. **Config:** set `API_BASE` and `AGENT_BASE` to the stack's `ApiUrl` (both routes are on the same HTTP API).
2. **Seed farms (until F8):** replace `REPLACE_WITH_TEST_CHAT_ID` with your team's own **test** chat ids. Keep these edits only in n8n.
3. **Credentials:** select them on the Webhook, Agent evening, Speak + send voice and Send warning text nodes.
4. **In F8:**
   - Enable the disabled node **F8: GET /internal/farms-for-run**.
   - Connect it between Config and Skip paused, and delete Seed farms.
   - If the endpoint returns `{farms: [...]}`, add a *Split Out* node on `farms`.

**Test (pick a past frost night so WARN is likely):**
```bash
curl -s -X POST "https://<N8N_DOMAIN>/webhook/wf2-evening" \
  -H "X-N8N-Secret: <n8n_webhook_secret>" -H "Content-Type: application/json" \
  -d '{"night_date":"<DEMO_DATE>"}'
```
- **Expected:**
  - Test chats for WARN farms get a voice note, then the Hindi text with two buttons.
  - The Summary node shows the counts.
- **Running it again for the same night:** no new messages, because of the agent's one-warning-per-night rule, and the warned farms now count as `none`.

## 1. Create the credentials (once per n8n instance)

In n8n: **Overview → Credentials → Create**. The names must match exactly, so imported nodes find them.

| Credential name | Type | Value |
|---|---|---|
| `Paala Guard Telegram` | Telegram API | Access Token = `bot_token` from Secrets Manager `paalaguard/telegram` |
| `Paala Guard WF1 Webhook Secret` | Header Auth | Name `X-N8N-Secret`, Value = `n8n_webhook_secret` from `paalaguard/internal`. Used by **WF1 and WF2** (the name is kept so the WF1 export still matches) |
| `Paala Guard Internal Key` (WF2, and the WF1 placeholders later) | Header Auth | Name `X-Internal-Key`, Value = `internal_key` from `paalaguard/internal` |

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
- **Expected, unknown chat:** the agent's onboarding reply ("पाला गार्ड जल्द ही शुरू हो रहा है…", "Paala Guard is starting soon…").
- **Expected, chat listed in *Known chat?*:** the agent's morning-flow reply (for "hello": धन्यवाद! "Thank you!").
- Without the header: `403`.
- While the workflow is not active, use `/webhook-test/wf1-inbound` and press **Listen for test event** first.

To test a button tap, tap a real inline button (run WF3 first). With a fake `callback_query.id`, `answerCallbackQuery` fails but the workflow carries on, because that node continues on error.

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

- **`X-N8N-Secret`** now lives in `paalaguard/internal` as `n8n_webhook_secret` (created by `scripts/create_secrets.sh`). Record it in `docs/contracts.md`.
- **Chat → farm lookup (F8).** WF1 needs `GET /internal/farm-by-chat?chat_id=` and WF2/WF3 need `GET /internal/farms-for-run`. Until then, Code nodes hold test data. Better still, the agent could take every free-text message itself (`/agent/inbound {chat_id, reply}`) and work out the farm, night and flow, so n8n needs no lookup at all.
