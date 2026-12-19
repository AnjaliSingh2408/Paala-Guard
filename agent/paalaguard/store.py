"""Farms, Runs and Feedback storage: DynamoDB when FARMS_TABLE/RUNS_TABLE are set, else local seed data.

Feedback uses FEEDBACK_TABLE (DynamoDB) or memory (local). Farms gain put/update/delete for sign-up,
the stop command and the delete command.
"""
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
        self.farms = {f["farm_id"]: dict(f) for f in farms}
        self.runs: dict[tuple[str, str], dict] = {}
        self.feedback: dict[tuple[str, str], dict] = {}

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

    # --- farms ---
    def put_farm(self, item):
        self.farms[item["farm_id"]] = dict(item)

    def update_farm(self, farm_id, fields: dict):
        self.farms[farm_id].update(fields)

    def find_farm_by_chat(self, chat_id):
        hits = [f for f in self.farms.values() if str(f.get("chat_id")) == str(chat_id)]
        return sorted(hits, key=lambda f: f["farm_id"])[0] if hits else None

    def delete_farm(self, farm_id) -> list[str]:
        """Delete the farm's Farms, Runs and Feedback items. Returns the night_dates that had items."""
        nights = {n for (f, n) in list(self.runs) + list(self.feedback) if f == farm_id}
        self.farms.pop(farm_id, None)
        for key in [k for k in self.runs if k[0] == farm_id]:
            del self.runs[key]
        for key in [k for k in self.feedback if k[0] == farm_id]:
            del self.feedback[key]
        return sorted(nights)

    # --- feedback ---
    def get_feedback(self, farm_id, night_date):
        item = self.feedback.get((farm_id, night_date))
        return dict(item) if item else None

    def put_feedback(self, item):
        self.feedback[(item["farm_id"], item["night_date"])] = dict(item)


class DynamoStore:
    def __init__(self, farms_table: str, runs_table: str, feedback_table: Optional[str] = None):
        import boto3
        db = boto3.resource("dynamodb", region_name=REGION)
        self.farms = db.Table(farms_table)
        self.runs = db.Table(runs_table)
        self.feedback = db.Table(feedback_table) if feedback_table else None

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

    # --- farms ---
    def put_farm(self, item):
        self.farms.put_item(Item=_to_dynamo({k: v for k, v in item.items() if v is not None}))

    def update_farm(self, farm_id, fields: dict):
        names = {f"#f{i}": k for i, k in enumerate(fields)}
        values = {f":v{i}": v for i, v in enumerate(_to_dynamo(fields).values())}
        self.farms.update_item(
            Key={"farm_id": farm_id},
            UpdateExpression="SET " + ", ".join(f"#f{i} = :v{i}" for i in range(len(fields))),
            ConditionExpression="attribute_exists(farm_id)",
            ExpressionAttributeNames=names, ExpressionAttributeValues=values,
        )

    def find_farm_by_chat(self, chat_id):
        """Scan with a filter: a handful of farms in this project. Add a GSI on chat_id when it grows."""
        from boto3.dynamodb.conditions import Attr
        kwargs = {"FilterExpression": Attr("chat_id").eq(int(chat_id)) | Attr("chat_id").eq(str(chat_id))}
        hits = []
        while True:
            page = self.farms.scan(**kwargs)
            hits += page.get("Items", [])
            if "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        hits = sorted((_from_dynamo(i) for i in hits), key=lambda f: f["farm_id"])
        return hits[0] if hits else None

    def _keys(self, table, farm_id):
        from boto3.dynamodb.conditions import Key
        kwargs = {"KeyConditionExpression": Key("farm_id").eq(farm_id), "ProjectionExpression": "night_date"}
        nights = []
        while True:
            page = table.query(**kwargs)
            nights += [i["night_date"] for i in page.get("Items", [])]
            if "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return nights

    def delete_farm(self, farm_id) -> list[str]:
        all_nights = set()
        for table in [t for t in (self.runs, self.feedback) if t is not None]:
            nights = self._keys(table, farm_id)
            all_nights.update(nights)
            with table.batch_writer() as batch:
                for n in nights:
                    batch.delete_item(Key={"farm_id": farm_id, "night_date": n})
        self.farms.delete_item(Key={"farm_id": farm_id})
        return sorted(all_nights)

    # --- feedback ---
    def get_feedback(self, farm_id, night_date):
        item = self.feedback.get_item(Key={"farm_id": farm_id, "night_date": night_date}).get("Item")
        return _from_dynamo(item) if item else None

    def put_feedback(self, item):
        self.feedback.put_item(Item=_to_dynamo({k: v for k, v in item.items() if v is not None}))


_store = None


def get_store():
    global _store
    if _store is None:
        farms, runs = os.environ.get("FARMS_TABLE"), os.environ.get("RUNS_TABLE")
        _store = DynamoStore(farms, runs, os.environ.get("FEEDBACK_TABLE")) if farms and runs else LocalStore()
    return _store


def set_store(store):
    """For tests."""
    global _store
    _store = store
