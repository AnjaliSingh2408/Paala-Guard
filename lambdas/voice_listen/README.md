# voice_listen – farmer voice replies → Hindi text

Owner: **P2**. Contract: `docs/contracts.md` §3.8–3.9. Both routes need `X-Internal-Key`.

| Route | Does | Answers |
|---|---|---|
| `POST /voice/listen` `{"file_id": "<Telegram voice file_id>"}` | Telegram `getFile` → download `.oga` (Ogg Opus) → `s3://<AudioBucket>/audio-in/<file_id>.ogg` → Transcribe batch job (`hi-IN`, `ogg`) | `200 {"job_id": "pg-…"}` |
| `GET /voice/listen/{job_id}` | `GetTranscriptionJob`; when done, reads `audio-in/transcripts/<job_id>.json` | `200 {"status": "IN_PROGRESS"\|"COMPLETED"\|"FAILED", "text": "…"\|null}` |

Errors:
- **Telegram download, Transcribe or S3 failure:** **HTTP 200** `{"error": "...", "fallback": true}`. Treat it like a voice that couldn't be understood (below).
- **Wrong key:** `401`. **Bad `file_id`:** `400`. **Unknown `job_id`:** `404`.

Audio and transcripts sit under `audio-in/`, which the bucket lifecycle deletes after 30 days. Transcripts are never logged.

> **AWS plan:** Amazon Transcribe is available on the **Paid plan only**. On the Free plan, `StartTranscriptionJob` is refused and every call returns `fallback: true`. See `docs/aws-setup.md` step 0.

## n8n pattern (WF1, voice branch)

Replace the placeholder node **Call /voice/listen** with this chain:

```
HTTP Request  POST {API}/voice/listen   body {"file_id": "{{ $json.body.message.voice.file_id }}"}
   │  (Header Auth credential "Paala Guard Internal Key")
   ├─ fallback = true ───────────────────────────────► Ask for a button
   ▼
Wait 5 s ─► HTTP Request GET {API}/voice/listen/{{ job_id }} ─► IF status
   ▲                                                         ├─ COMPLETED ─► Call /agent/resume with reply = text
   │                                                         ├─ FAILED or fallback ─► Ask for a button
   └──── IN_PROGRESS and tries < 8 ◄─────────────────────────┘
                                         IN_PROGRESS and tries = 8 ─► Ask for a button
```
- **Loop:** keep a counter in a Set node (`tries = {{ ($json.tries || 0) + 1 }}`) and loop back to Wait while `status == "IN_PROGRESS" && tries < 8`. That is at most about 40 s.
- **Empty transcript:** treat `COMPLETED` with an empty `text` as "not understood".
- **Ask for a button:** `sendMessage` with the text of `voice_retry` from the agent, plus the same inline buttons as the question being answered (`frost_yes|…`, `frost_no|…`, or `acted_*`). The Hindi comes from `shared/strings_hi.json`, never typed into n8n.
- **Speed:** short voice notes usually finish in 10–30 s. Send `sendChatAction` (`typing`) first, so the farmer sees the bot is working.

## curl tests
```bash
API=$(aws cloudformation describe-stacks --region us-east-1 --stack-name paalaguard \
  --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text)
KEY=$(aws secretsmanager get-secret-value --region us-east-1 --secret-id paalaguard/internal \
  --query SecretString --output text | python -c 'import json,sys; print(json.load(sys.stdin)["internal_key"])')

# 1. Send the bot a voice note, then find its file_id in CloudWatch logs of the n8n execution,
#    or (with the webhook temporarily removed) in getUpdates: message.voice.file_id
FILE_ID="<voice file_id>"

# 2. Start
JOB=$(curl -s -X POST "$API/voice/listen" -H "X-Internal-Key: $KEY" -H "Content-Type: application/json" \
  --data "{\"file_id\":\"$FILE_ID\"}" | python -c 'import json,sys; print(json.load(sys.stdin).get("job_id",""))')
echo "job: $JOB"

# 3. Poll like n8n: every 5 s, up to 8 times
for i in $(seq 1 8); do
  sleep 5
  R=$(curl -s "$API/voice/listen/$JOB" -H "X-Internal-Key: $KEY"); echo "$R"
  echo "$R" | grep -q '"IN_PROGRESS"' || break
done

# 4. Negative tests
curl -s -o /dev/null -w "%{http_code}\n" "$API/voice/listen/pg-00000000000000000000000000000000" -H "X-Internal-Key: $KEY"  # 404
curl -s -o /dev/null -w "%{http_code}\n" -X POST "$API/voice/listen" -H "X-Internal-Key: wrong" --data '{}'                 # 401
unset KEY
```

## Tests (no AWS needed)
```bash
python -m pytest lambdas/tests -q
```
