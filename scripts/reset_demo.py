"""Reset the demo nights so a rehearsal can send the warnings again.

For DEMO_DATE (shared/seed/demo.json) and the next day, and ONLY for the seed farms in
shared/seed/farms.json, this deletes:
  - Runs items          (so /agent/evening may send again: one warning per farm per night)
  - Feedback items      (morning answers, asked_count, no_reply)
  - LangGraph checkpoints of the evening and morning threads (CHECKPOINT_<thread> and WRITES_<thread>#...)
and sets each seed farm's learned offset back to 0.

It never touches other farms (sign-ups, real farmers), other nights, the advice library or audio.
Run from the repo root with AWS credentials for the paalaguard stack:
    python scripts/reset_demo.py                     # shows the plan, asks you to type RESET
    python scripts/reset_demo.py --dry-run           # shows the plan only
    python scripts/reset_demo.py --farm F-AGR-001    # one seed farm only
    python scripts/reset_demo.py --date 2026-01-11   # another night (+ the next day)
"""
import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
REGION = "us-east-1"
FLOWS = ("evening", "morning")
CONFIRM_WORD = "RESET"


def seed_farm_ids() -> list[str]:
    return [f["farm_id"] for f in json.loads((ROOT / "shared" / "seed" / "farms.json").read_text(encoding="utf-8"))]


def demo_date() -> str:
    return json.loads((ROOT / "shared" / "seed" / "demo.json").read_text(encoding="utf-8"))["demo_date"]


def stack_outputs(stack: str) -> dict:
    cf = boto3.client("cloudformation", region_name=REGION)
    outs = cf.describe_stacks(StackName=stack)["Stacks"][0].get("Outputs", [])
    return {o["OutputKey"]: o["OutputValue"] for o in outs}


def nights_for(first: str) -> list[str]:
    d = date.fromisoformat(first)
    return [d.isoformat(), (d + timedelta(days=1)).isoformat()]


def thread_ids(farm_ids: list[str], nights: list[str]) -> list[str]:
    return [f"{f}#{n}#{flow}" for f in farm_ids for n in nights for flow in FLOWS]


def checkpoint_keys(table, threads: list[str]) -> list[dict]:
    """All items of these threads: PK = CHECKPOINT_<thread> or PK starting with WRITES_<thread>#."""
    exact = {f"CHECKPOINT_{t}" for t in threads}
    prefixes = tuple(f"WRITES_{t}#" for t in threads)
    keys, kwargs = [], {"ProjectionExpression": "PK, SK"}
    while True:
        page = table.scan(**kwargs)
        keys += [{"PK": i["PK"], "SK": i["SK"]} for i in page.get("Items", [])
                 if i["PK"] in exact or i["PK"].startswith(prefixes)]
        if "LastEvaluatedKey" not in page:
            return keys
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def plan(tables: dict, farm_ids: list[str], nights: list[str]) -> dict:
    runs, feedback, farms = (tables[k] for k in ("runs", "feedback", "farms"))
    keys = [{"farm_id": f, "night_date": n} for f in farm_ids for n in nights]
    present = {f: farms.get_item(Key={"farm_id": f}).get("Item") for f in farm_ids}
    return {
        "runs": [k for k in keys if runs.get_item(Key=k).get("Item")],
        "feedback": [k for k in keys if feedback.get_item(Key=k).get("Item")],
        "checkpoints": checkpoint_keys(tables["checkpoints"], thread_ids(farm_ids, nights)),
        "offsets": {f: item.get("offset", 0) for f, item in present.items() if item},
        "missing": [f for f, item in present.items() if not item],
        "paused": [f for f, item in present.items() if item and item.get("paused")],
    }


def apply(tables: dict, todo: dict, seed: set[str]) -> None:
    for name in ("runs", "feedback"):
        with tables[name].batch_writer() as batch:
            for key in todo[name]:
                assert key["farm_id"] in seed            # never anything but a seed farm
                batch.delete_item(Key=key)
    with tables["checkpoints"].batch_writer() as batch:
        for key in todo["checkpoints"]:
            batch.delete_item(Key=key)
    for farm_id in todo["offsets"]:
        assert farm_id in seed
        tables["farms"].update_item(Key={"farm_id": farm_id}, UpdateExpression="SET #o = :z",
                                    ConditionExpression="attribute_exists(farm_id)",
                                    ExpressionAttributeNames={"#o": "offset"}, ExpressionAttributeValues={":z": 0})


def show(todo: dict, farm_ids: list[str], nights: list[str]) -> None:
    print(f"Nights: {', '.join(nights)}")
    print(f"Seed farms: {', '.join(farm_ids)}")
    print(f"  Runs to delete:        {len(todo['runs'])}")
    print(f"  Feedback to delete:    {len(todo['feedback'])}")
    print(f"  Checkpoint items:      {len(todo['checkpoints'])}")
    changed = {f: o for f, o in todo["offsets"].items() if o != 0}
    print(f"  Offsets set to 0:      {len(todo['offsets'])} farms"
          + (f" (now: {', '.join(f'{f}={o}' for f, o in changed.items())})" if changed else " (all already 0)"))
    if todo["missing"]:
        print(f"  ! Not in the Farms table (deleted in a rehearsal?): {', '.join(todo['missing'])}."
              " Run: python scripts/seed_tables.py")
    if todo["paused"]:
        print(f"  ! Paused (someone sent the stop command): {', '.join(todo['paused'])}."
              " Not changed here; send START from that chat.")


def main(argv=None, tables=None, ask=input) -> int:
    p = argparse.ArgumentParser(description="Reset the demo nights for the seed farms.")
    p.add_argument("--stack", default="paalaguard")
    p.add_argument("--date", help="first night (default: demo_date in shared/seed/demo.json)")
    p.add_argument("--farm", action="append", help="seed farm id; repeat for more (default: all seed farms)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--yes", action="store_true", help="do not ask (for scripts)")
    args = p.parse_args(argv)

    seed = seed_farm_ids()
    farm_ids = args.farm or seed
    outside = [f for f in farm_ids if f not in seed]
    if outside:
        print(f"Refusing: not seed farms in shared/seed/farms.json: {', '.join(outside)}", file=sys.stderr)
        return 2
    try:
        nights = nights_for(args.date or demo_date())
    except ValueError:
        print("Refusing: --date must be YYYY-MM-DD", file=sys.stderr)
        return 2

    if tables is None:
        out = stack_outputs(args.stack)
        db = boto3.resource("dynamodb", region_name=REGION)
        tables = {k: db.Table(out[o]) for k, o in [("farms", "FarmsTableName"), ("runs", "RunsTableName"),
                                                     ("feedback", "FeedbackTableName"),
                                                     ("checkpoints", "CheckpointsTableName")]}
    todo = plan(tables, farm_ids, nights)
    show(todo, farm_ids, nights)
    if args.dry_run:
        print("Dry run: nothing changed.")
        return 0
    if not args.yes and ask(f"Type {CONFIRM_WORD} to delete this and reset the offsets: ").strip() != CONFIRM_WORD:
        print("Cancelled: nothing changed.")
        return 1
    apply(tables, todo, set(seed))
    print("Done. The evening flow can send the warnings for these nights again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
