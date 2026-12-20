"""Check the AI model setup step by step (Bedrock, then the Gemini fallback):  python simple/bedrock_check.py

Uses the same settings as the app (simple/.env: AWS_REGION, BEDROCK_MODEL_ID) and your `aws configure` keys.
Prints no secrets.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))
import boto3  # noqa: E402
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError  # noqa: E402

HINTS = {
    "AccessDeniedException": "Model access is not enabled in this region, or your IAM user lacks bedrock:InvokeModel. "
                             "Console -> this region -> Bedrock -> Model access; IAM -> attach AmazonBedrockFullAccess.",
    "ValidationException": "The model ID is not valid in this region. Run: aws bedrock list-inference-profiles "
                           "--region <region> and copy the exact ID.",
    "ResourceNotFoundException": "The model ID does not exist in this region.",
    "ThrottlingException": "Too many calls; wait a minute and try again.",
    "UnrecognizedClientException": "The AWS access key is wrong. Run aws configure again.",
}



def check_bedrock() -> None:
    region = os.environ.get("AWS_REGION", "us-east-1")
    model = os.environ.get("BEDROCK_MODEL_ID")
    print(f"Region:   {region}{'   (default: AWS_REGION not set in simple/.env)' if 'AWS_REGION' not in os.environ else ''}")
    print(f"Model ID: {model or '(BEDROCK_MODEL_ID not set)'}")
    if not model:
        return print("-> Set BEDROCK_MODEL_ID in simple/.env.")
    try:
        who = boto3.client("sts", region_name=region).get_caller_identity()
        print(f"AWS user: {who['Arn']}")
    except NoCredentialsError:
        return print("-> No AWS keys found. Run: aws configure")
    except (ClientError, BotoCoreError) as exc:
        return print(f"-> AWS keys not accepted: {exc}")
    try:
        out = boto3.client("bedrock-runtime", region_name=region).converse(
            modelId=model, messages=[{"role": "user", "content": [{"text": "Say OK"}]}],
            inferenceConfig={"maxTokens": 10})
        print("Answer:  ", out["output"]["message"]["content"][0]["text"].strip())
        print("=> The AI model works. Restart the app: the summary will show the AI summary label.")
    except ClientError as exc:
        code = exc.response["Error"]["Code"]
        print(f"FAILED:   {code}: {exc.response['Error'].get('Message', '')}")
        print(f"-> {HINTS.get(code, 'See the message above.')}")


def check_gemini() -> None:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))
    import summary
    print("\n--- Gemini fallback ---")
    if not os.getenv("GEMINI_API_KEY"):
        print("GEMINI_API_KEY not set in simple/.env (optional). Free key: aistudio.google.com -> Get API key.")
        return
    model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    print(f"Model:    {model}")
    try:
        print("Answer:  ", summary.gemini(model, 'Reply with JSON {"summary": "OK"}', "Say OK").strip())
        print("=> Gemini works. It is used when Bedrock fails.")
    except Exception as exc:  # noqa: BLE001 - diagnostic
        print(f"FAILED:   {exc}")
        print("-> Check the key at aistudio.google.com, and that GEMINI_MODEL is in the Gemini models list.")


print("--- Amazon Bedrock ---")
check_bedrock()
check_gemini()
