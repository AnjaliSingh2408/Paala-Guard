"""Backtest the frost rules for one district and save the result for the dashboard.

Prediction: Historical Forecast API -> rule score for potato (sensitivity 1.0) and wheat (0.3), offset 0;
predicted frost = WARN. Truth: ERA5 minimum temperature_2m 18:00-08:00 IST <= 2 C, which is a
REANALYSIS PROXY, NOT FIELD OBSERVATIONS. Details: agent/paalaguard/backtest.py.

Usage (from the repo root):
    python scripts/run_backtest.py                       # Agra, 2025-12-01 to 2026-02-28, upload to S3
    python scripts/run_backtest.py --district Hisar
    python scripts/run_backtest.py --no-upload --out backtest-agra.json
The district's location is its seed farm in shared/seed/farms.json.
API responses are cached in .cache/backtest/ (git-ignored), so reruns make no requests.
S3: s3://<AudioBucket stack output>/backtest/<district>.json. GET /backtest serves the newest backtest file.
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from paalaguard.backtest import CROPS, OUTCOMES, TRUTH_LABEL, run  # noqa: E402

REGION = "us-east-1"
MAX_RULE_POINTS = 10   # 3 + 2 + 2 + 2 + 1 (docs/contracts.md §4)
CACHE_DIR = ROOT / ".cache" / "backtest"


def districts() -> dict[str, dict]:
    farms = json.loads((ROOT / "shared" / "seed" / "farms.json").read_text(encoding="utf-8"))
    return {f["district"].lower(): {"district": f["district"], "lat": f["lat"], "lon": f["lon"]} for f in farms}


def bucket_name(stack: str) -> str:
    import boto3
    outs = boto3.client("cloudformation", region_name=REGION).describe_stacks(StackName=stack)["Stacks"][0]["Outputs"]
    return next(o["OutputValue"] for o in outs if o["OutputKey"] == "AudioBucket")


def upload(result: dict, bucket: str) -> str:
    import boto3
    key = f"backtest/{result['district'].lower()}.json"
    boto3.client("s3", region_name=REGION).put_object(
        Bucket=bucket, Key=key, Body=json.dumps(result, ensure_ascii=False, indent=1).encode("utf-8"),
        ContentType="application/json")
    return f"s3://{bucket}/{key}"


def print_summary(r: dict) -> None:
    print(f"\nBacktest {r['district']} {r['period']['from']} to {r['period']['to']}: {r['nights']} nights"
          f" ({len(r['skipped_nights'])} skipped: missing data)")
    print(f"Truth: {r['truth_source']}")
    print(f"{'crop':8} " + " ".join(f"{o:>12}" for o in OUTCOMES))
    for crop in r["crops"]:
        print(f"{crop:8} " + " ".join(f"{r[o][crop]:>12}" for o in OUTCOMES))
    frost_nights = sorted({n["night_date"] for n in r["per_night"] if n["proxy_frost"]})
    print(f"Proxy frost nights ({len(frost_nights)}, {TRUTH_LABEL}): {', '.join(frost_nights) or 'none'}")
    for crop, sens in r["crops"].items():
        if MAX_RULE_POINTS * sens < 7:   # WARN needs a score of 7
            print(f"Note: {crop} (sensitivity {sens}) can score at most {MAX_RULE_POINTS * sens:g} with offset 0, "
                  f"so it is never WARN: every proxy frost night counts as missed for {crop} by design.")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Backtest the frost rules against ERA5 (reanalysis proxy)")
    p.add_argument("--district", default="Agra", help="a seed-farm district: " + ", ".join(
        d["district"] for d in districts().values()))
    p.add_argument("--start", default="2025-12-01")
    p.add_argument("--end", default="2026-02-28")
    p.add_argument("--stack", default="paalaguard")
    p.add_argument("--bucket", help="S3 bucket (default: the stack's AudioBucket output)")
    p.add_argument("--no-upload", action="store_true")
    p.add_argument("--out", help="also write the result to this local file")
    a = p.parse_args(argv)

    d = districts().get(a.district.lower())
    if not d:
        print(f"Unknown district {a.district}. Use one of: {', '.join(x['district'] for x in districts().values())}",
              file=sys.stderr)
        return 2
    try:
        start, end = date.fromisoformat(a.start), date.fromisoformat(a.end)
    except ValueError:
        print("--start and --end must be YYYY-MM-DD", file=sys.stderr)
        return 2
    if end < start:
        print("--end is before --start", file=sys.stderr)
        return 2

    result = run(d["district"], d["lat"], d["lon"], start, end, CACHE_DIR)
    print_summary(result)
    if a.out:
        Path(a.out).write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"Wrote {a.out}")
    if not a.no_upload:
        print(f"Uploaded {upload(result, a.bucket or bucket_name(a.stack))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
