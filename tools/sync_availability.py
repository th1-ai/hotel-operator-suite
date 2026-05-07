"""
Sync availability calendar from Cloudbeds to Supabase.
Calls getRatePlans day-by-day and stores per-rate-plan availability + rates.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/sync_availability.py                                    # next 18 months
    python tools/sync_availability.py --start 2026-07-01 --end 2026-07-31  # specific range
    python tools/sync_availability.py --dry-run                          # preview without writing
"""

import os
import sys
import json
import time
import argparse
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(__file__))

import requests
from dotenv import load_dotenv
from cloudbeds_api import CloudbedsAPI

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
    "Prefer": "resolution=merge-duplicates,return=minimal",
}

PROPERTY_ID = os.getenv("PMS_PROPERTY_ID")
if not PROPERTY_ID:
    raise SystemExit("Set PMS_PROPERTY_ID in .env")


def supabase_upsert(table, rows, on_conflict):
    r = requests.post(
        f"{SUPABASE_URL}/rest/v1/{table}",
        headers=HEADERS,
        json=rows,
        params={"on_conflict": on_conflict},
    )
    r.raise_for_status()


def sync_day(api, date_str, next_date_str, dry_run=False):
    """Sync availability for a single date. Returns count of rate plans processed."""
    result = api.get_rate_plans(PROPERTY_ID, date_str, next_date_str)
    if not result.get("success"):
        print(f"  Error for {date_str}: {result.get('message', result)}")
        return 0

    rows = []
    for rp in result.get("data", []):
        is_derived = rp.get("isDerived", False)
        rate_plan_id = rp.get("ratePlanID", "base") if is_derived else "base"
        rate_plan_name = rp.get("ratePlanNamePrivate") or ("Standard" if not is_derived else None)

        rows.append({
            "property_id": PROPERTY_ID,
            "room_type_id": str(rp.get("roomTypeID")),
            "room_type_name": rp.get("roomTypeName"),
            "rate_plan_id": str(rate_plan_id),
            "rate_plan_name": rate_plan_name,
            "is_derived": is_derived,
            "date": date_str,
            "rooms_available": rp.get("roomsAvailable", 0),
            "rate": rp.get("roomRate"),
            "synced_at": "now()",
        })

    if rows and not dry_run:
        supabase_upsert(
            "availability_calendar",
            rows,
            on_conflict="property_id,room_type_id,rate_plan_id,date",
        )

    return len(rows)


def main():
    parser = argparse.ArgumentParser(description="Sync availability calendar from Cloudbeds")
    parser.add_argument("--start", help="Start date (YYYY-MM-DD, default: today)")
    parser.add_argument("--end", help="End date (YYYY-MM-DD, default: 18 months from start)")
    parser.add_argument("--dry-run", action="store_true", help="Preview without writing to Supabase")
    args = parser.parse_args()

    start = datetime.strptime(args.start, "%Y-%m-%d") if args.start else datetime.now()
    if args.end:
        end = datetime.strptime(args.end, "%Y-%m-%d")
    else:
        end = start + timedelta(days=548)  # ~18 months

    total_days = (end - start).days
    if total_days <= 0:
        print("Error: end date must be after start date")
        sys.exit(1)

    api = CloudbedsAPI()

    mode = "[DRY RUN] " if args.dry_run else ""
    print(f"{mode}Syncing availability: {start.strftime('%Y-%m-%d')} to {end.strftime('%Y-%m-%d')} ({total_days} days)")
    print()

    total_plans = 0
    current = start
    day_count = 0

    while current < end:
        date_str = current.strftime("%Y-%m-%d")
        next_str = (current + timedelta(days=1)).strftime("%Y-%m-%d")

        count = sync_day(api, date_str, next_str, dry_run=args.dry_run)
        total_plans += count
        day_count += 1

        # Progress every 30 days
        if day_count % 30 == 0:
            pct = int(day_count / total_days * 100)
            print(f"  {date_str} — {day_count}/{total_days} days ({pct}%), {total_plans} rate plans")

        current += timedelta(days=1)

    print()
    if args.dry_run:
        print(f"[DRY RUN] Would upsert {total_plans} rate plan entries across {day_count} days")
    else:
        print(f"Synced {total_plans} rate plan entries across {day_count} days")


if __name__ == "__main__":
    main()
