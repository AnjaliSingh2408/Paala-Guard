# API checks after `sam deploy`

Run in Git Bash from the repo root, with P2's AWS credentials.

```bash
out() { aws cloudformation describe-stacks --region us-east-1 --stack-name paalaguard \
  --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
API=$(out ApiUrl); POOL=$(out UserPoolId); CLIENT=$(out UserPoolClientId)
KEY=$(aws secretsmanager get-secret-value --region us-east-1 --secret-id paalaguard/internal \
  --query SecretString --output text | python -c 'import json,sys; print(json.load(sys.stdin)["internal_key"])')
NIGHT=<DEMO_DATE>
```

## 1. Internal routes (n8n; include chat_id)
```bash
curl -s "$API/internal/farms-for-run" -H "X-Internal-Key: $KEY"                                    # all unpaused farms
curl -s "$API/internal/farms-for-run?night_date=$NIGHT&risk=WARN,WATCH" -H "X-Internal-Key: $KEY"  # WF3's list
curl -s "$API/internal/runs?night_date=$NIGHT" -H "X-Internal-Key: $KEY"
curl -s -o /dev/null -w "%{http_code}\n" "$API/internal/runs?night_date=$NIGHT"                    # 401
```

## 2. Cognito ID token for the dashboard routes
Create a dashboard user once. There is no self sign-up.
```bash
read -r -p "Admin email: " EMAIL
read -r -s -p "New password (12+ chars, upper, lower, digit): " PW; echo
aws cognito-idp admin-create-user --region us-east-1 --user-pool-id "$POOL" --username "$EMAIL" \
  --user-attributes Name=email,Value="$EMAIL" Name=email_verified,Value=true --message-action SUPPRESS
aws cognito-idp admin-set-user-password --region us-east-1 --user-pool-id "$POOL" --username "$EMAIL" \
  --password "$PW" --permanent
```
Get an ID token. It's valid for 1 hour.
```bash
read -r -s -p "Password: " PW; echo
TOKEN=$(aws cognito-idp initiate-auth --region us-east-1 --auth-flow USER_PASSWORD_AUTH --client-id "$CLIENT" \
  --auth-parameters "USERNAME=$EMAIL,PASSWORD=$PW" --query AuthenticationResult.IdToken --output text)
unset PW
```
`read -s` keeps the password out of your shell history. The app client allows `USER_PASSWORD_AUTH` for this; the dashboard itself uses SRP.

## 3. Dashboard routes (Cognito JWT; never chat_id)
```bash
curl -s "$API/farms?date=$NIGHT" -H "Authorization: Bearer $TOKEN"
curl -s "$API/farms/F-AGR-001/runs" -H "Authorization: Bearer $TOKEN"      # newest first, audio_url, feedback
curl -s "$API/backtest" -H "Authorization: Bearer $TOKEN"                  # {} until backtest/*.json exists
curl -s -o /dev/null -w "%{http_code}\n" "$API/farms"                      # 401: no token
curl -s "$API/farms?date=$NIGHT" -H "Authorization: Bearer $TOKEN" | grep -c chat_id   # must print 0
```

## 4. Schedules → n8n
```bash
aws scheduler get-schedule --region us-east-1 --name paalaguard-evening-1630-ist \
  --query "[ScheduleExpression,ScheduleExpressionTimezone,State]"
aws scheduler get-schedule --region us-east-1 --name paalaguard-morning-0730-ist \
  --query "[ScheduleExpression,ScheduleExpressionTimezone,State]"

# Run WF3 now, for a chosen night, without waiting for 07:30
FN=$(aws cloudformation describe-stack-resource --region us-east-1 --stack-name paalaguard \
  --logical-resource-id TriggerN8nFunction --query StackResourceDetail.PhysicalResourceId --output text)
N8N=https://<N8N_DOMAIN>
aws lambda invoke --region us-east-1 --function-name "$FN" --cli-binary-format raw-in-base64-out \
  --payload "{\"url\":\"$N8N/webhook/wf3-morning\",\"body\":{\"night_date\":\"$NIGHT\"}}" /tmp/trigger.json
cat /tmp/trigger.json            # {"ok": true, "status": 200}

# Failed triggers end up here after the retries
aws sqs get-queue-attributes --region us-east-1 --queue-url "$(out SchedulerDLQUrl)" \
  --attribute-names ApproximateNumberOfMessages
```
- **Done** when the morning question arrives in Telegram, and tapping a button reaches `/agent/resume`. To confirm the tap, check the WF1 execution in n8n, or run `sam logs -n AgentFunction --stack-name paalaguard` from `infra/`.

## 5. Agent latency
```bash
time curl -s -X POST "$API/agent/evening" -H "X-Internal-Key: $KEY" -H "Content-Type: application/json" \
  -d "{\"farm_id\":\"F-AGR-001\",\"night_date\":\"$NIGHT\"}"
```
- **Done** when `real` is under 25 s.
- The first call after a deploy includes the container start; run it twice.

```bash
unset KEY TOKEN
```
