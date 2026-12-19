# agent/ – Paala Guard agent

Owner: **P1**. Python 3.12. API shapes: `docs/contracts.md` §3.3–3.6.

```
agent/
  paalaguard/
    api.py          FastAPI app: /health, /agent/onboard|evening|morning|resume, commands, quiet hours
    graphs/evening.py   evening risk graph (one warning per farm per night)
    graphs/morning.py   morning question: interrupt -> parse reply -> Feedback -> offset learning
    graphs/signup.py    sign-up: location -> crop -> sowing date (confirmed) -> irrigation
    learning.py     farm offset rules (contracts §4.1)
    quiet.py        quiet hours 21:00-07:00 IST (agent-started messages only)
    backtest.py     rules vs ERA5 for one district (reanalysis proxy, not field observations); run: scripts/run_backtest.py
    auth.py         X-Internal-Key check (Secrets Manager paalaguard/internal, cached)
    rules.py        rule score and risk band
    crops.py        crop stage + sensitivity
    weather.py      Open-Meteo night window
    advice.py       advice library filtering (data/advice_library.json)
    strings.py      Hindi strings from shared/strings_hi.json
    state.py        FarmRunState
    store.py        Farms / Runs / Feedback (DynamoDB, or seed data + memory locally)
  lambda_handler.py Mangum entry point for Lambda
  Dockerfile        Lambda container image (build from repo root)
  tests/
```

## Run locally

```bash
cd agent
py -3.12 -m venv .venv && source .venv/Scripts/activate   # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt   # dev adds moto for the DynamoDB checkpoint test
python -m pytest -q

export INTERNAL_KEY=local-dev-key          # local only; in AWS the key comes from Secrets Manager
uvicorn paalaguard.api:app --reload --port 8000
```
Then try it:
```bash
curl localhost:8000/health
curl -X POST localhost:8000/agent/evening -H "X-Internal-Key: local-dev-key" \
  -H "Content-Type: application/json" -d '{"farm_id":"F-AGR-001","night_date":"DEMO_DATE"}'
```
Interactive docs are at http://localhost:8000/docs.

## Auth

- Every `/agent/*` request needs the header `X-Internal-Key`. A missing or wrong key gets `401 {"error": "...", "fallback": false}`. `/health` is open.
- **Key source:** the `INTERNAL_KEY` env var if it is set (local runs only). Otherwise the `internal_key` field of Secrets Manager `paalaguard/internal`, read once per Lambda container. Override the secret name with `INTERNAL_SECRET_ID`.
- Never set `INTERNAL_KEY` on the deployed Lambda. Give its role `secretsmanager:GetSecretValue` on that one secret instead.

## Current behaviour

| Route | What it does |
|---|---|
| `/agent/evening` | LangGraph evening graph (weather → rules → Bedrock check → advice → fixed Hindi message → guard → Runs). One warning per farm per night. In quiet hours: logged, not sent (`held`). Also closes last night's unanswered morning question. |
| `/agent/morning` | Morning graph. 07:30 first ask, 10:00 second ask (only if no answer), later call closes as `no_reply`. |
| `/agent/resume` | Button taps and replies. Morning: buttons, yes/no words or free text (Bedrock) → Feedback → offset learning → `thanks`. Evening: `more` → the stored warning. A farm in sign-up → sign-up. |
| `/agent/onboard` | Every message from a chat, found by `chat_id`. New chat → sign-up. Known farm → this morning's question. |
| All | `stop`/`start` (pause / resume), `delete` (farm, runs, feedback, threads), spray words → `ask_kvk`, empty reply → `voice_retry`. Replies are answered at any hour. |

Every message has `buttons: [{key, text_hi, action}]`. n8n builds `callback_data = action|farm_id|night_date`.

**Checkpoints:** all three graphs use the DynamoDB checkpointer when `CHECKPOINTS_TABLE` is set (`thread_id` `<farm_id>#<night_date>#evening|morning|onboard`). Without it they use memory, which works only within one process. On Lambda the table is required, because a reply arrives in a different invocation from the question.

**Bedrock tasks** (all are optional; each failure has a fixed fallback):

| Task | Used for | If it fails |
|---|---|---|
| `assess` | may raise tonight's risk | rules decide |
| `advice` | choose up to 2 allowed advice ids | first allowed advice |
| `feedback` | free-text morning answer → `frost_observed` / `action_taken` | ask again with buttons |
| `sowing_date` | sowing dates the rules cannot read | ask again |

## Deploy (with the rest of the stack)

`infra/template.yaml` builds the agent image from `agent/Dockerfile`, with the **repo root** as build context (the root `.dockerignore` keeps that context to `agent/` and `shared/`). It runs as `AgentFunction` behind `ANY /agent/{proxy+}`: timeout 29 s, 1024 MB, arm64.

```bash
# Docker must be running. From the repo root:
cd infra
sam validate --lint
sam build
sam deploy --parameter-overrides \
  AmplifyOrigin=https://main.<app-id>.amplifyapp.com \
  N8nWf1Url=https://<N8N_DOMAIN>/webhook/wf1-inbound \
  BedrockModelId=<primary model id> \
  BedrockFallbackModelId=<Nova model id> \
  GuardrailId=<guardrail id or empty> GuardrailVersion=1
cd ..
python scripts/seed_tables.py        # seed farms (once; existing farms are kept)
```
- **Model ids:** use the ids you tested in `docs/aws-setup.md` §5.
  - **Paid plan:** inference profile ids (`us.…`) work.
  - **Free plan:** use in-Region model ids only.
  - **Empty ids:** the agent runs on rules only and still sends the fixed Hindi template.
- **Guardrail:** leave `GuardrailId` empty to use the code guard only, for example on the Free plan, where Standard tier isn't available.
- **IAM:**
  - DynamoDB access only on the Farms, Runs (+ `by_night`), Feedback and Checkpoints tables.
  - `secretsmanager:GetSecretValue` on `paalaguard/internal` only.
  - `bedrock:InvokeModel` on the two inference profiles plus the Claude and Nova foundation models (a cross-Region profile needs the model in every destination Region).
  - `bedrock:ApplyGuardrail` on the guardrail and its US guardrail profile, and only when `GuardrailId` is set.

### Checkpoints
- LangGraph saves every step with **langgraph-checkpoint-aws** (`DynamoDBSaver`, compressed), using `thread_id = <farm_id>#<night_date>#<flow>`, for example `F-AGR-001#2026-01-12#evening`.
- **Table layout:** `PK`/`SK` (the package's key layout), with a `ttl` of 30 days.
- **Size:** an evening run writes about 120 small items, the largest about 4 KB, far below DynamoDB's 400 KB item limit.
- **No S3 offload:** the package's offload would add its own lifecycle rule to the audio bucket.
- **Local runs and tests:** without `CHECKPOINTS_TABLE`, the graph runs without a checkpointer.
- **Running the same farm and night again** reuses the thread. Per-run fields are reset, and the one-warning-per-night rule still comes from Runs.

## curl checks (after deploy)
```bash
API=$(aws cloudformation describe-stacks --region us-east-1 --stack-name paalaguard \
  --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text)
KEY=$(aws secretsmanager get-secret-value --region us-east-1 --secret-id paalaguard/internal \
  --query SecretString --output text | python -c 'import json,sys; print(json.load(sys.stdin)["internal_key"])')
H=(-H "X-Internal-Key: $KEY" -H "Content-Type: application/json")

# 1. auth: expect 401
curl -s -o /dev/null -w "%{http_code}\n" -X POST "$API/agent/evening" -d '{}'
# 2. evening for a demo night (expect WARN for Agra on a cold night; 200 within ~20 s)
time curl -s -X POST "$API/agent/evening" "${H[@]}" -d '{"farm_id":"F-AGR-001","night_date":"<DEMO_DATE>"}'
# 3. same call again: expect "send": false (one warning per farm per night)
curl -s -X POST "$API/agent/evening" "${H[@]}" -d '{"farm_id":"F-AGR-001","night_date":"<DEMO_DATE>"}'
# 4. wheat on the same night: expect NONE
curl -s -X POST "$API/agent/evening" "${H[@]}" -d '{"farm_id":"F-BAT-003","night_date":"<DEMO_DATE>"}'
# 5. morning question and an answer
curl -s -X POST "$API/agent/morning" "${H[@]}" -d '{"farm_id":"F-AGR-001","night_date":"<DEMO_DATE>"}'
curl -s -X POST "$API/agent/resume"  "${H[@]}" -d '{"farm_id":"F-AGR-001","night_date":"<DEMO_DATE>","flow":"morning","reply":"frost_yes|F-AGR-001|<DEMO_DATE>"}'
# 6. spray question: expect the fixed ask_kvk text
curl -s -X POST "$API/agent/onboard" "${H[@]}" -d '{"chat_id":1,"reply":"कौन सा कीटनाशक डालूँ?"}'
# 7. sign-up for a test chat (use a made-up chat id; delete it at the end)
curl -s -X POST "$API/agent/onboard" "${H[@]}" -d '{"chat_id":1001,"reply":"namaste"}'
curl -s -X POST "$API/agent/onboard" "${H[@]}" -d '{"chat_id":1001,"reply":"location:29.1492,75.7217"}'
curl -s -X POST "$API/agent/onboard" "${H[@]}" -d '{"chat_id":1001,"reply":"sarson"}'
curl -s -X POST "$API/agent/onboard" "${H[@]}" -d '{"chat_id":1001,"reply":"around 25 October"}'
curl -s -X POST "$API/agent/onboard" "${H[@]}" -d '{"chat_id":1001,"reply":"haan"}'
curl -s -X POST "$API/agent/onboard" "${H[@]}" -d '{"chat_id":1001,"reply":"nahin"}'      # expect "done": true
curl -s -X POST "$API/agent/onboard" "${H[@]}" -d '{"chat_id":1001,"reply":"mera data hatao"}'
unset KEY
```

**Check the results in AWS:**
```bash
aws dynamodb get-item --region us-east-1 --table-name paalaguard-Runs \
  --key '{"farm_id":{"S":"F-AGR-001"},"night_date":{"S":"<DEMO_DATE>"}}' \
  --query "Item.[risk.S,sent.BOOL,llm_reasoning.S]"
aws dynamodb query --region us-east-1 --table-name paalaguard-LangGraphCheckpoints \
  --key-condition-expression "PK = :pk" \
  --expression-attribute-values '{":pk":{"S":"CHECKPOINT_F-AGR-001#<DEMO_DATE>#evening"}}' --select COUNT
sam logs -n AgentFunction --stack-name paalaguard --tail      # from infra/
```
- **`llm_reasoning` = "rules only (LLM unavailable)":** Bedrock was refused or timed out. Check the model ids and the logs.
- **The first call after a deploy is slower,** because the container is starting. Later calls are faster.
