"""Load shared/seed/farms.json and agent/paalaguard/data/advice_library.json into DynamoDB.

Table names come from the CloudFormation stack outputs (default stack: paalaguard).
Existing farms are NOT overwritten by default, so a learned `offset` is kept.

Usage (from the repo root, AWS credentials set):
    python scripts/seed_tables.py                 # insert missing farms, upsert advice
    python scripts/seed_tables.py --overwrite     # also replace existing farms (resets offset!)
    python scripts/seed_tables.py --dry-run       # print what would be written
"""
import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
REGION = "us-east-1"


def stack_outputs(stack: str) -> dict:
    cf = boto3.client("cloudformation", region_name=REGION)
    outs = cf.describe_stacks(StackName=stack)["Stacks"][0].get("Outputs", [])
    return {o["OutputKey"]: o["OutputValue"] for o in outs}


def to_dynamo(item: dict) -> dict:
    """Floats -> Decimal; drop None values."""
    return json.loads(json.dumps({k: v for k, v in item.items() if v is not None}), parse_float=Decimal)


def prepare_farm(farm: dict) -> dict:
    farm = dict(farm)
    chat_id = str(farm.get("chat_id", ""))
    if chat_id.lstrip("-").isdigit():
        farm["chat_id"] = int(chat_id)  # Farms.chat_id is a Number
    else:
        print(f"  ! {farm['farm_id']}: chat_id is a placeholder, not stored (agent cannot message this farm)")
        farm.pop("chat_id", None)
    return to_dynamo(farm)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--stack", default="paalaguard")
    p.add_argument("--overwrite", action="store_true", help="replace existing farms (resets learned offset)")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()

    farms = json.loads((ROOT / "shared" / "seed" / "farms.json").read_text(encoding="utf-8"))
    advice = json.loads((ROOT / "agent" / "paalaguard" / "data" / "advice_library.json").read_text(encoding="utf-8"))

    if a.dry_run:
        for f in farms:
            print("farm  ", prepare_farm(f))
        for ad in advice:
            print("advice", to_dynamo(ad))
        return 0

    outs = stack_outputs(a.stack)
    db = boto3.resource("dynamodb", region_name=REGION)
    farms_table = db.Table(outs["FarmsTableName"])
    advice_table = db.Table(outs["AdviceLibraryTableName"])

    for f in farms:
        item = prepare_farm(f)
        try:
            if a.overwrite:
                farms_table.put_item(Item=item)
            else:
                farms_table.put_item(Item=item, ConditionExpression="attribute_not_exists(farm_id)")
            print(f"farm   {item['farm_id']}: written")
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                print(f"farm   {item['farm_id']}: exists, kept (use --overwrite to replace)")
            else:
                raise

    for ad in advice:
        advice_table.put_item(Item=to_dynamo(ad))
        print(f"advice {ad['advice_id']}: written")

    print(f"Done: {outs['FarmsTableName']}, {outs['AdviceLibraryTableName']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
