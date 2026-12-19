# n8n/ – Paala Guard workflows

Owner: **P3**. Hosting: `docs/n8n-hosting.md`. API shapes: `docs/contracts.md`.

| File | Workflow | n8n id | Status |
|---|---|---|---|
| `workflows/wf4_error_alerts.json` | WF4 Error alerts (Error Trigger → team Telegram group) | `PaalaGuardWF4Err` | Error workflow of WF1–WF3 |
| `workflows/wf1_inbound.json` | WF1 Inbound (Telegram updates from the telegram-worker Lambda) | `PaalaGuardWF1Inb` | Connected to the agent and voice APIs; known chats from a Code node until F8 |
| `workflows/wf2_evening.json` | WF2 Evening run (16:30 IST, called by the schedule Lambda and `/simulate/evening`) | `PaalaGuardWF2Eve` | Uses `/internal/farms-for-run` (F8) for the farm list, so Telegram sign-ups are included; optional `farm_ids` |
| `workflows/wf3_morning.json` | WF3 Morning follow-up (07:30 and 10:00 IST, called by the schedule Lambda) | `PaalaGuardWF3Mor` | Uses `/internal/farms-for-run?night_date=…&risk=WARN,WATCH` (F8) for the farm list |

The ids are fixed so a CLI import keeps them. That is how WF1–WF3 find WF4 (`settings.errorWorkflow = "PaalaGuardWF4Err"`), and how a re-import updates a workflow instead of adding a copy.

Rules: n8n never decides. It calls the agent and sends what the agent returns. Do not use the n8n **AI Agent** node. All user-facing Hindi comes from the agent (`shared/strings_hi.json`), never typed into n8n.

## WF4 Error alerts

```
Error Trigger → Config (TEAM_CHAT_ID) → Build alert (Code) → Send alert to team (Telegram, 3 tries)
```
The alert is plain text:
```
⚠️ Paala Guard: workflow failed
Workflow: WF2 Evening run (PaalaGuardWF2Eve)
Failed node: Fail run so WF4 alerts
Error: WF2 evening 2026-01-11: 2 of 5 farm(s) failed: F-AGR-001 (agent timeout); F-BAT-003
Time: 2026-12-19 16:31:02 IST
Execution: https://<N8N_DOMAIN>/workflow/PaalaGuardWF2Eve/executions/231
Mode: webhook
```
- **When it runs:** n8n only starts an error workflow when an **automatic** run fails (webhook or schedule), never a manual test run. WF4 must be **published/active**.
- **What counts as failed:**
  - WF1: an agent call failed.
  - WF2 and WF3: one or more farms failed (one alert per run, listing them).
  - Any workflow: an unexpected node error, or a trigger that cannot start (e.g. a webhook path already in use; "Execution: not saved" then).
- **Not in the alert:** stack traces, node input data or chat ids. The error message is clipped at 700 characters.
- **Execution link:** it needs `N8N_EDITOR_BASE_URL` (set in `infra/n8n/docker-compose.yml`) and saved failed executions (n8n's default).
- **After importing:**
  - In **Config**, set `TEAM_CHAT_ID` to the team group's chat id: a negative number like `-100…`. Add the bot to the group, then open the group in Telegram Web (`web.telegram.org/k/`): the address ends with `#-100…`, and that number is the chat id. Don't use `getUpdates` (the bot uses a webhook) and don't message the bot in the group (WF1 would start a sign-up for the group). Keep the id only in n8n, never in git.
  - Pick `Paala Guard Telegram` on **Send alert to team**.

**Test** (manual runs do not alert, so break a production call on purpose):
```bash
# 1. In WF2 → Config, set AGENT_BASE to https://example.invalid and save. 2. Then:
curl -s -X POST "https://<N8N_DOMAIN>/webhook/wf2-evening" -H "X-N8N-Secret: <n8n_webhook_secret>" \
  -H "Content-Type: application/json" -d '{"night_date":"<DEMO_DATE>","farm_ids":["F-AGR-001"]}'
```
The team group should get one alert naming F-AGR-001. Put `AGENT_BASE` back afterwards.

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
- **Known chats:** the two **Known chat?** Code nodes hold `test chat id → farm_id`. They are optional now: `/agent/onboard` finds the farm by `chat_id` itself (contracts §3.3), so they can be left empty and all text goes there.
- **Assumption for text and voice from known farms:** they're treated as an answer to the **morning** question about **yesterday**. Button taps carry their own farm and night, so they're always exact.
- **If an agent call fails,** the farmer gets no reply. The run stops at **Agent call failed** (a *Stop and Error* node), so WF4 alerts the team.

## WF3 Morning follow-up

```
WF3 Webhook (POST /webhook/wf3-morning, X-N8N-Secret) → Config (night_date = body.night_date or YESTERDAY in Asia/Kolkata)
  → F8: GET /internal/farms-for-run (WARN, WATCH) → Skip paused → Loop farms
       → /agent/morning {farm_id, night_date}
            ├─ error → failed
            ├─ send + 2 buttons → Telegram question with buttons frost_yes|farm|night, frost_no|farm|night → asked
            └─ otherwise → skipped
  → Summary {night_date, asked, skipped, failed, details[]}
```
- **Which farms are asked:**
  - **F8: GET /internal/farms-for-run (WARN, WATCH)** returns only the farms whose Run for `night_date` was WARN or WATCH (paused and sign-up farms skipped). The old **Seed farms (until F8)** list is removed.
- **Alerts:** like WF2, a run with any failed farm fails after the Summary, so WF4 sends one alert.
- **Where the answers go:** they arrive in WF1 as button taps. The agent then asks `q_acted` with `acted_yes`/`acted_no` buttons, and finally says `thanks`, or `learn_earlier` when frost came on a night it hadn't warned about.

**After importing WF3:**
- Set `API_BASE` and `AGENT_BASE` in **Config**.
- Pick the credentials on the Webhook, **F8: GET /internal/farms-for-run (WARN, WATCH)** (`Paala Guard Internal Key`), Agent morning and Send question nodes.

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
  → F8: GET /internal/farms-for-run → Skip paused → Loop farms (1 at a time)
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
  - The text message is always sent afterwards. It carries the ack/more buttons, so it can never be dropped.
- **What the farmer gets, by `/voice/speak`'s answer** (checked in the workflow JSON; the outcome note in the Summary says which):

  | `/voice/speak` answer | Voice note | Text + buttons | Summary note |
  |---|---|---|---|
  | `sent: true` | yes | yes | `voice + text` |
  | `fallback: true` (Polly, ffmpeg or S3 failed) | no | yes, **text only** | `text only (voice fallback: <reason>)` |
  | `sent: false` (Telegram refused the voice) | no | yes | `text only (voice not delivered)` |
  | HTTP error or timeout (the node continues on error) | no | yes | `text only (voice not delivered)` |

  So `fallback: true` always ends as a text-only warning, and no answer from `/voice/speak` can stop the text.
- **Buttons:**
  - The labels come from the agent (`message.buttons[i].text_hi`, taken from `strings_hi.json`).
  - The callback data is `ack|<farm_id>|<night_date>` and `more|<farm_id>|<night_date>`, at most 30 bytes.
- **WATCH or NONE:** nothing is sent. WARN with `send:false` (already sent tonight, or paused) counts as `none`, with a note.
- **One farm failing doesn't stop the others:** its outcome is `failed` and the loop goes on.
- **Where to see the summary:** the webhook answers straight away, because 5 farms can take more than 30 s. The summary is the output of the **Summary** node in the execution log.
- **Alerts:** if any farm failed, **Any farm failed?** → **Fail run so WF4 alerts** makes the run fail after all farms are done. WF4 then sends one alert listing the failed farm ids.

**After importing WF2:**
1. **Config:** set `API_BASE` and `AGENT_BASE` to the stack's `ApiUrl` (both routes are on the same HTTP API).
2. **Credentials:** select them on the Webhook, **F8: GET /internal/farms-for-run** (`Paala Guard Internal Key`), Agent evening, Speak + send voice and Send warning text nodes.
3. **Farm list (F8):** already wired as `Config → F8: GET /internal/farms-for-run → Skip paused`. The endpoint returns a JSON array, and n8n turns it into one item per farm, so no Split Out node is needed. The seed farms must have real **test** chat ids in the Farms table (seeded with `scripts/seed_tables.py`; never commit real chat ids).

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
| `Paala Guard Internal Key` (WF2 and WF3 F8 nodes, and the WF1 placeholders later) | Header Auth | Name `X-Internal-Key`, Value = `internal_key` from `paalaguard/internal` |

Read a secret value only on your own machine, and paste it straight into n8n:
```bash
aws secretsmanager get-secret-value --region us-east-1 --secret-id paalaguard/telegram \
  --query SecretString --output text
```
The telegram-worker Lambda must send the same `X-N8N-Secret` value. Store it in Secrets Manager, not in Lambda environment variables or in git (see *Open points*).

## 2. Import the workflows (in this order)

1. **WF4 Error alerts** first, because the other three point to it as their error workflow.
2. **WF1 Inbound**
3. **WF2 Evening run**
4. **WF3 Morning follow-up**

Then, in each of the four: pick the credentials (§1), fill in **Config**, save and **Publish/Activate**. Imported workflows always start inactive. Activate WF4 too, or nothing alerts.

**From the server (CLI, recommended):** keeps the fixed ids, so WF1–WF3 are already linked to WF4.
```bash
scp -i <key.pem> n8n/workflows/wf*.json ubuntu@<STATIC_IP>:~/n8n/
ssh -i <key.pem> ubuntu@<STATIC_IP>
cd ~/n8n
for f in wf4_error_alerts wf1_inbound wf2_evening wf3_morning; do
  docker compose cp $f.json n8n:/home/node/$f.json
  docker compose exec -u node n8n n8n import:workflow --input=/home/node/$f.json
done
```
A CLI import **overwrites** a workflow with the same id: export your edits in n8n first if you want to keep them. If you imported WF1–WF3 earlier through the UI, they have other ids: delete those old copies first, because two workflows with the same webhook path cannot both be active.

**In the n8n UI:** **Workflows → Add workflow → ⋯ menu → Import from File**, in the same order. The UI gives each workflow a new id, so afterwards open WF1, WF2 and WF3 → **⋯ → Settings → Error workflow** → choose **WF4 Error alerts** → **Save**.

**Check the link:** WF1–WF3 → Settings shows *Error workflow: WF4 Error alerts*.

## 3. Test

Send yourself a fake Update. Use your own test chat id, from `getUpdates`; never commit it.
```bash
curl -s -X POST "https://<N8N_DOMAIN>/webhook/wf1-inbound" \
  -H "Content-Type: application/json" \
  -H "X-N8N-Secret: <value from the credential>" \
  -d '{"update_id":1,"message":{"message_id":1,"chat":{"id":<YOUR_TEST_CHAT_ID>,"type":"private"},"date":0,"text":"hello"}}'
```
- **Expected, unknown chat:** the first sign-up message (welcome, then "send your farm's location").
- **Expected, chat listed in *Known chat?*:** the agent's morning-flow reply (for "hello": धन्यवाद! "Thank you!").
- Without the header: `403`.
- While the workflow is not active, use `/webhook-test/wf1-inbound` and press **Listen for test event** first.

To test a button tap, tap a real inline button (run WF3 first). With a fake `callback_query.id`, `answerCallbackQuery` fails but the workflow carries on, because that node continues on error.

## 4. Export and check for secrets before committing

Export all four with their fixed ids, then copy the files into `n8n/workflows/` under the same names:
```bash
docker compose exec -u node n8n sh -c 'mkdir -p /home/node/export && for id in PaalaGuardWF4Err PaalaGuardWF1Inb PaalaGuardWF2Eve PaalaGuardWF3Mor; do n8n export:workflow --id=$id --pretty --output=/home/node/export/$id.json; done'
docker compose cp n8n:/home/node/export ./export      # then scp to your laptop and rename:
# PaalaGuardWF4Err.json -> wf4_error_alerts.json, ...WF1Inb -> wf1_inbound.json, ...WF2Eve -> wf2_evening.json, ...WF3Mor -> wf3_morning.json
```
Before committing, put the placeholders back (test chat ids in **Known chat?**, `TEAM_CHAT_ID` in WF4, the API ids in **Config**). Then, before every commit:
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
- **Chat → farm lookup.** `/agent/onboard` now takes every text, voice transcript and location and finds the farm by `chat_id` itself (contracts §3.3). WF1's **Known chat?** Code nodes can be emptied so all text goes to `/agent/onboard`. `GET /internal/farms-for-run` exists (P2), and WF2/WF3 now use it instead of **Seed farms**.
