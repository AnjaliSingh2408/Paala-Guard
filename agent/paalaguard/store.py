"""Farms and Runs storage: DynamoDB when FARMS_TABLE/RUNS_TABLE are set, else local seed data."""
import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Optional

REGION = os.environ.get("AWS_REGION", "us-east-1")
_HERE = Path(__file__).resolve()
SEED_CANDIDATES = [_HERE.parents[1] / "shared" / "seed" / "farms.json",   # Lambda image: /var/task/shared
                   _HERE.parents[2] / "shared" / "seed" / "farms.json"]   # repo: <repo>/shared


class AlreadySent(Exception):
    """A warning was already marked sent for this farm and night."""


def _from_dynamo(value):
    if isinstance(value, list):
        return [_from_dynamo(v) for v in value]
    if isinstance(value, dict):
        return {k: _from_dynamo(v) for k, v in value.items()}
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def _to_dynamo(item: dict) -> dict:
    return json.loads(json.dumps(item), parse_float=Decimal)


class LocalStore:
    """Seed farms from shared/seed/farms.json, Runs kept in memory (local runs and tests)."""

    def __init__(self, farms: Optional[list[dict]] = None):
        if farms is None:
            path = next(p for p in SEED_CANDIDATES if p.exists())
            farms = json.loads(path.read_text(encoding="utf-8"))
        self.farms = {f["farm_id"]: f for f in farms}
        self.runs: dict[tuple[str, str], dict] = {}

    def get_farm(self, farm_id):
        return self.farms.get(farm_id)

    def get_run(self, farm_id, night_date):
        return self.runs.get((farm_id, night_date))

    def recent_runs(self, farm_id, before_night, limit=3):
        rows = [r for (f, n), r in self.runs.items() if f == farm_id and n < before_night]
        return sorted(rows, key=lambda r: r["night_date"], reverse=True)[:limit]

    def put_run(self, item, only_if_not_sent=False):
        old = self.runs.get((item["farm_id"], item["night_date"]))
        if only_if_not_sent and old and old.get("sent"):
            raise AlreadySent()
        self.runs[(item["farm_id"], item["night_date"])] = dict(item)


class DynamoStore:
    def __init__(self, farms_table: str, runs_table: str):
        import boto3
        db = boto3.resource("dynamodb", region_name=REGION)
        self.farms = db.Table(farms_table)
        self.runs = db.Table(runs_table)

    def get_farm(self, farm_id):
        item = self.farms.get_item(Key={"farm_id": farm_id}).get("Item")
        return _from_dynamo(item) if item else None

    def get_run(self, farm_id, night_date):
        item = self.runs.get_item(Key={"farm_id": farm_id, "night_date": night_date}).get("Item")
        return _from_dynamo(item) if item else None

    def recent_runs(self, farm_id, before_night, limit=3):
        from boto3.dynamodb.conditions import Key
        resp = self.runs.query(
            KeyConditionExpression=Key("farm_id").eq(farm_id) & Key("night_date").lt(before_night),
            ScanIndexForward=False, Limit=limit,
        )
        return [_from_dynamo(i) for i in resp.get("Items", [])]

    def put_run(self, item, only_if_not_sent=False):
        from botocore.exceptions import ClientError
        kwargs = {"Item": _to_dynamo({k: v for k, v in item.items() if v is not None})}
        if only_if_not_sent:  # makes "one warning per farm per night" safe under concurrent calls
            kwargs["ConditionExpression"] = "attribute_not_exists(sent) OR sent = :false"
            kwargs["ExpressionAttributeValues"] = {":false": False}
        try:
            self.runs.put_item(**kwargs)
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise AlreadySent() from exc
            raise


_store = None


def get_store():
    global _store
    if _store is None:
        farms, runs = os.environ.get("FARMS_TABLE"), os.environ.get("RUNS_TABLE")
        _store = DynamoStore(farms, runs) if farms and runs else LocalStore()
    return _store


def set_store(store):
    """For tests."""
    global _store
    _store = store
