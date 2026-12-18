# voice_speak – POST /voice/speak

Owner: **P2**. Contract: `docs/contracts.md` §3.7.

`{"text_hi": "..."}` → Polly (Kajal, neural, hi-IN, MP3) → ffmpeg → OGG/Opus mono 32 kbit/s → `s3://<AudioBucket>/audio/<sha256>.ogg` + AudioCache → `{"audio_url", "audio_key", "cached"}`.

| Case | HTTP | Body |
|---|---|---|
| New text | 200 | `{"audio_url": "<presigned, 24 h>", "audio_key": "audio/<hash>.ogg", "cached": false}` |
| Same text again (and the S3 object still exists) | 200 | same, `"cached": true`, no Polly call |
| Polly, ffmpeg or S3/DynamoDB write fails | **200** | `{"error": "...", "fallback": true}`: n8n sends the text only |
| Missing/wrong `X-Internal-Key` | 401 | `{"error": "...", "fallback": false}` |
| Bad body, empty text, > 3000 chars | 400 | `{"error": "...", "fallback": false}` |

The image is `public.ecr.aws/lambda/python:3.12` plus the static ffmpeg binary from `mwader/static-ffmpeg:8.1` at `/opt/bin/ffmpeg`. `sam build` builds it; Docker must be running.

## Deploy
```bash
cd infra
sam build            # builds the voice image + zip functions
sam deploy           # samconfig has resolve_image_repos = true (SAM creates the ECR repo)
```

## curl test
```bash
API=$(aws cloudformation describe-stacks --region us-east-1 --stack-name paalaguard \
  --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text)
KEY=$(aws secretsmanager get-secret-value --region us-east-1 --secret-id paalaguard/internal \
  --query SecretString --output text | python -c 'import json,sys; print(json.load(sys.stdin)["internal_key"])')

# 1st call: cached=false
curl -s -X POST "$API/voice/speak" -H "X-Internal-Key: $KEY" -H "Content-Type: application/json" \
  --data '{"text_hi":"नमस्ते, आज रात पाला पड़ सकता है।"}' | tee /tmp/speak.json
# 2nd call, same text: cached=true
curl -s -X POST "$API/voice/speak" -H "X-Internal-Key: $KEY" -H "Content-Type: application/json" \
  --data '{"text_hi":"नमस्ते, आज रात पाला पड़ सकता है।"}'
# Download and check it is OGG/Opus
curl -s -o /tmp/speak.ogg "$(python -c 'import json; print(json.load(open("/tmp/speak.json"))["audio_url"])')"
head -c 4 /tmp/speak.ogg; echo          # prints: OggS
# Wrong key: 401
curl -s -o /dev/null -w "%{http_code}\n" -X POST "$API/voice/speak" -H "X-Internal-Key: wrong" --data '{"text_hi":"x"}'
unset KEY
```
On Windows Git Bash, write the JSON body to a UTF-8 file and use `--data @body.json` if the Hindi text comes out garbled.

## Tests (no AWS needed, needs ffmpeg on PATH)
```bash
python -m pytest lambdas/tests -q
```
