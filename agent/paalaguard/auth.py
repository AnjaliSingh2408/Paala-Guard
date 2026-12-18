"""X-Internal-Key check for /agent/* routes."""
import hmac
import json
import os
from functools import lru_cache

import boto3

SECRET_ID = os.environ.get("INTERNAL_SECRET_ID", "paalaguard/internal")
REGION = os.environ.get("AWS_REGION", "us-east-1")


@lru_cache(maxsize=1)
def internal_key() -> str:
    """INTERNAL_KEY env var for local runs; otherwise Secrets Manager (cached per Lambda container)."""
    local = os.environ.get("INTERNAL_KEY")
    if local:
        return local
    client = boto3.client("secretsmanager", region_name=REGION)
    secret = json.loads(client.get_secret_value(SecretId=SECRET_ID)["SecretString"])
    return secret["internal_key"]


def key_matches(given: str | None) -> bool:
    if not given:
        return False
    return hmac.compare_digest(given.encode(), internal_key().encode())
