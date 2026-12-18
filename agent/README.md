# agent/ – Paala Guard agent

Owner: **P1**. Python 3.12. API shapes: `docs/contracts.md` §3.3–3.6.

```
agent/
  paalaguard/
    api.py          FastAPI app: /health, /agent/onboard|evening|morning|resume (MOCK responses for now)
    auth.py         X-Internal-Key check (Secrets Manager paalaguard/internal, cached)
    rules.py        rule score and risk band
    crops.py        crop stage + sensitivity
    weather.py      Open-Meteo night window
    advice.py       advice library filtering (data/advice_library.json)
    strings.py      Hindi strings from shared/strings_hi.json
    state.py        FarmRunState
  lambda_handler.py Mangum entry point for Lambda
  Dockerfile        Lambda container image (build from repo root)
  tests/
```

## Run locally

```bash
cd agent
py -3.12 -m venv .venv && source .venv/Scripts/activate   # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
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

## Mock behaviour (until the LangGraph agent is wired in)

| Call | Result |
|---|---|
| evening F-AGR-001 | WARN, score 10, advice `IRR_EVENING`, `SMOKE_NW`, buttons `btn_ack`, `btn_more` |
| evening F-HIS-002 | WARN, score 8, advice `SMOKE_NW`, `COVER_YOUNG` |
| evening F-BAT-003 | NONE, `send: false`, `message: null` |
| evening F-MZF-004 / F-JAI-005 | NONE (no mock given) |
| evening unknown farm | 404 |
| morning (any seed farm) | `q_frost` with `btn_yes`, `btn_no` |
| resume `frost_yes|…` / `frost_no|…` | `q_acted`; for a farm whose mock was NONE, `frost_yes` first says `learn_earlier` |
| resume `acted_*` or `ack` | `thanks`, `done: true` |
| resume `more` | the warning text again |
| resume with spray / medicine / dose words | the fixed `ask_kvk` reply |
| resume STOP / delete commands | `paused` / `deleted` text (nothing is stored yet) |
| onboard | `onboard_soon`, `done: false` |

All Hindi text is built from `shared/strings_hi.json` keys.

## Build and push the Lambda image

From the **repo root**, because the image needs `shared/`:
```bash
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REPO=$ACCOUNT.dkr.ecr.us-east-1.amazonaws.com/paalaguard-agent

aws ecr create-repository --region us-east-1 --repository-name paalaguard-agent   # once
aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin $ACCOUNT.dkr.ecr.us-east-1.amazonaws.com

docker buildx build --platform linux/arm64 --provenance=false -f agent/Dockerfile -t $REPO:dev --load .
docker push $REPO:dev
```
- `--provenance=false` is needed because Lambda rejects multi-manifest images.
- The platform is `arm64` to match `Architectures: [arm64]` in `infra/template.yaml`.
- `agent/Dockerfile.dockerignore` keeps the build context to `agent/` and `shared/` only.

Test the image locally (the Lambda base image includes the runtime emulator):
```bash
docker run --rm -p 9000:8080 -e INTERNAL_KEY=local-dev-key $REPO:dev
curl -X POST localhost:9000/2015-03-31/functions/function/invocations -d '{"version":"2.0","rawPath":"/health","requestContext":{"http":{"method":"GET","path":"/health","sourceIp":"127.0.0.1"}},"headers":{},"isBase64Encoded":false}'
```
