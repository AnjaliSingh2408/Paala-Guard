#!/usr/bin/env bash
# Write web/.env from the deployed stack's outputs (public values only).
# Usage (repo root, AWS credentials set): bash scripts/web_env.sh [stack-name]
set -euo pipefail
STACK="${1:-paalaguard}"
REGION=us-east-1
out() { aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
          --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
API=$(out ApiUrl); POOL=$(out UserPoolId); CLIENT=$(out UserPoolClientId)
for v in "$API" "$POOL" "$CLIENT"; do
  if [ -z "$v" ] || [ "$v" = "None" ]; then echo "Missing stack output (is $STACK deployed?)" >&2; exit 1; fi
done
DEMO=$(python -c "import json;print(json.load(open('shared/seed/demo.json'))['demo_date'])" 2>/dev/null || echo 2026-01-11)
LOC_KEY=$(grep -s '^VITE_LOCATION_API_KEY=' web/.env | cut -d= -f2- || true)   # keep an existing map key
cat > web/.env <<ENV
VITE_API_BASE_URL=${API%/}
VITE_USER_POOL_ID=$POOL
VITE_USER_POOL_CLIENT_ID=$CLIENT
VITE_USE_MOCKS=false
VITE_DEMO_DATE=$DEMO
VITE_LOCATION_API_KEY=$LOC_KEY
VITE_LOCATION_REGION=us-east-1
VITE_LOCATION_STYLE=Standard
ENV
echo "Wrote web/.env for stack $STACK (API ${API%/}). Restart npm run dev."
