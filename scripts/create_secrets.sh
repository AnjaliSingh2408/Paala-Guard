#!/usr/bin/env bash
# Create (or update) the two Paala Guard secrets in Secrets Manager, us-east-1.
#   paalaguard/telegram : {"bot_token": <asked>, "webhook_secret": <random>}
#   paalaguard/internal : {"internal_key": <random>}
# Values are never printed or written to disk.
# Usage: bash scripts/create_secrets.sh
set -euo pipefail

REGION="us-east-1"
TELEGRAM_SECRET="paalaguard/telegram"
INTERNAL_SECRET="paalaguard/internal"

command -v aws >/dev/null || { echo "aws CLI not found"; exit 1; }
command -v openssl >/dev/null || { echo "openssl not found"; exit 1; }
aws sts get-caller-identity --query Arn --output text >/dev/null || { echo "AWS credentials not set (run: aws configure)"; exit 1; }

secret_exists() {
  aws secretsmanager describe-secret --region "$REGION" --secret-id "$1" >/dev/null 2>&1
}

save_secret() {  # name json
  local name="$1" json="$2"
  if secret_exists "$name"; then
    read -r -p "Secret $name already exists. Replace its value? This rotates the keys. [y/N] " ans
    if [[ "$ans" == [yY] ]]; then
      aws secretsmanager put-secret-value --region "$REGION" --secret-id "$name" \
        --secret-string "$json" >/dev/null
      echo "Updated $name"
    else
      echo "Kept existing $name"
    fi
  else
    aws secretsmanager create-secret --region "$REGION" --name "$name" \
      --description "Paala Guard" --secret-string "$json" >/dev/null
    echo "Created $name"
  fi
}

read -r -s -p "Telegram bot token (from @BotFather, input hidden): " BOT_TOKEN
echo
if [[ ! "$BOT_TOKEN" =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]]; then
  echo "That does not look like a bot token (expected <digits>:<letters>)."; exit 1
fi

WEBHOOK_SECRET="$(openssl rand -hex 32)"
INTERNAL_KEY="$(openssl rand -hex 32)"

save_secret "$TELEGRAM_SECRET" "{\"bot_token\":\"$BOT_TOKEN\",\"webhook_secret\":\"$WEBHOOK_SECRET\"}"
save_secret "$INTERNAL_SECRET" "{\"internal_key\":\"$INTERNAL_KEY\"}"

unset BOT_TOKEN WEBHOOK_SECRET INTERNAL_KEY
echo "Done. Read a value only when needed, e.g. for n8n:"
echo "  aws secretsmanager get-secret-value --region $REGION --secret-id $INTERNAL_SECRET --query SecretString --output text"
