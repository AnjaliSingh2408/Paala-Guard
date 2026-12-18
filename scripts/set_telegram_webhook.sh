#!/usr/bin/env bash
# Point the Telegram bot at the deployed /telegram/webhook route.
# Reads bot_token and webhook_secret from Secrets Manager (never printed) and the URL from the stack.
# Usage: bash scripts/set_telegram_webhook.sh [stack-name]      (default: paalaguard)
set -euo pipefail

REGION="us-east-1"
STACK="${1:-paalaguard}"
SECRET_ID="paalaguard/telegram"
PY="$(command -v python3 || command -v python)"

URL="$(aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='TelegramWebhookUrl'].OutputValue" --output text)"
[[ "$URL" == https://* ]] || { echo "TelegramWebhookUrl output not found in stack $STACK"; exit 1; }

SECRET_JSON="$(aws secretsmanager get-secret-value --region "$REGION" --secret-id "$SECRET_ID" \
  --query SecretString --output text)"
BOT_TOKEN="$(printf '%s' "$SECRET_JSON" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["bot_token"])')"
WEBHOOK_SECRET="$(printf '%s' "$SECRET_JSON" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["webhook_secret"])')"
unset SECRET_JSON

# The token is part of the Bot API URL. Pass it to curl via a config on stdin, so it does not
# appear in the process list or shell history.
tg() {  # method, then curl data args
  local method="$1"; shift
  printf 'url = "https://api.telegram.org/bot%s/%s"\n' "$BOT_TOKEN" "$method" | curl -sS -K - "$@"
}

echo "Setting webhook to $URL"
tg setWebhook \
  --data-urlencode "url=$URL" \
  --data-urlencode "secret_token=$WEBHOOK_SECRET" \
  --data-urlencode 'allowed_updates=["message","callback_query"]' \
  --data-urlencode "drop_pending_updates=true"
echo
echo "Webhook info:"
tg getWebhookInfo
echo
unset BOT_TOKEN WEBHOOK_SECRET
