"""
Dynamic pricing & MLOS automation for hotel rooms.

Computes proposed rate and min-length-of-stay (MLOS) changes for the next
30 days and either prints a diff (default) or pushes via Cloudbeds patchRate.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.
#
# IMPORTANT: This file maps room-type IDs to floor prices. Each operator must
# fill in their own room-type IDs and floor prices in .env. The example below
# uses six env vars (PMS_ROOM_TYPE_ID_1 ... PMS_ROOM_TYPE_ID_6) plus matching
# *_LABEL / *_FLOOR_A / *_FLOOR_B for each. Look up your room-type IDs via
# the Cloudbeds API (getRoomTypes) and copy them into .env.

Rules (see workflows/dynamic_pricing.md for the full SOP):
  - MLOS = 1 for any hotel room within 29 days of arrival (where rooms_available > 0)
  - Tier A floor (0-3 days out): drop rate IF >=1 hotel reservation overlaps that night
  - Tier B floor (4-6 days out): same condition
  - Day 7-29: no rate change
  - Rooms with floor_a == floor_b == None: MLOS only, no rate drop
  - Whole-villa / excluded room types: leave PMS_ROOM_TYPE_ID_N unset to skip

Usage:
    .venv/bin/python3 tools/dynamic_pricing.py
    .venv/bin/python3 tools/dynamic_pricing.py --format json
    .venv/bin/python3 tools/dynamic_pricing.py --start 2026-04-30 --end 2026-05-30
    .venv/bin/python3 tools/dynamic_pricing.py --push
    .venv/bin/python3 tools/dynamic_pricing.py --push --exclude 2026-05-01:<ROOM_TYPE_ID>
"""

import os
import sys
import json
import argparse
from datetime import datetime, timedelta, date
from collections import defaultdict

sys.path.insert(0, os.path.dirname(__file__))

import requests
from dotenv import load_dotenv
from cloudbeds_api import CloudbedsAPI

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

PROPERTY_ID = os.getenv("PMS_PROPERTY_ID")
if not PROPERTY_ID:
    raise SystemExit("Set PMS_PROPERTY_ID in .env")

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
SB_HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
}


def _float_or_none(name):
    """Read an env var and parse as float, or return None if unset/blank."""
    val = os.getenv(name, "").strip()
    if not val:
        return None
    try:
        return float(val)
    except ValueError:
        return None


def _build_rooms_from_env():
    """Build the ROOMS dict from PMS_ROOM_TYPE_ID_1..N env vars.

    For each slot N (1..10), expects:
        PMS_ROOM_TYPE_ID_N        — the Cloudbeds roomTypeID (string of digits)
        PMS_ROOM_TYPE_LABEL_N     — human label, e.g. "Deluxe Suite"
        PMS_ROOM_TYPE_FLOOR_A_N   — Tier A floor price (0-3 days out), or blank
        PMS_ROOM_TYPE_FLOOR_B_N   — Tier B floor price (4-6 days out), or blank

    Slots with no PMS_ROOM_TYPE_ID_N are skipped. Use blank floor values for
    rooms that should only have MLOS (no rate drop).
    """
    rooms = {}
    for i in range(1, 11):
        rt_id = os.getenv(f"PMS_ROOM_TYPE_ID_{i}", "").strip()
        if not rt_id:
            continue
        rooms[rt_id] = {
            "label":   os.getenv(f"PMS_ROOM_TYPE_LABEL_{i}", f"Room {i}"),
            "floor_a": _float_or_none(f"PMS_ROOM_TYPE_FLOOR_A_{i}"),
            "floor_b": _float_or_none(f"PMS_ROOM_TYPE_FLOOR_B_{i}"),
        }
    return rooms


# Floor prices per room (EUR per night). None = no rate change for that tier.
# Configured via .env — see _build_rooms_from_env() docstring.
ROOMS = _build_rooms_from_env()

MLOS_WINDOW_DAYS = 29
TIER_A_MAX = 3
TIER_B_MAX = 6


def supabase_get(path, params=None):
    r = requests.get(f"{SUPABASE_URL}/rest/v1/{path}", headers=SB_HEADERS, params=params)
    r.raise_for_status()
    return r.json()


def fetch_rate_plans(api, start_date, end_date):
    """Fetch detailed (non-derived) rate plans keyed by roomTypeID."""
    result = api.get_rate_plans(PROPERTY_ID, start_date, end_date, detailed=True)
    if not result.get("success"):
        raise RuntimeError(f"getRatePlans failed: {result}")

    rooms = {}
    for rp in result.get("data", []):
        if rp.get("isDerived"):
            continue
        rt_id = str(rp["roomTypeID"])
        if rt_id not in ROOMS:
            continue
        rooms[rt_id] = {
            "rateID": str(rp["rateID"]),
            "name": rp.get("roomTypeName"),
            "by_date": {
                day["date"]: {
                    "rate": float(day.get("rate") or 0),
                    "minLos": int(day.get("minLos") or 0),
                    "rooms_available": int(day.get("roomsAvailable") or 0),
                }
                for day in rp.get("roomRateDetailed", [])
            },
        }
    return rooms


def fetch_booked_dates(start_date, end_date):
    """Set of date strings (YYYY-MM-DD) where >=1 hotel reservation occupies the night."""
    rows = supabase_get("reservations", {
        "status": "in.(confirmed,checked_in,not_confirmed)",
        "start_date": f"lt.{end_date}",
        "end_date": f"gt.{start_date}",
        "select": "start_date,end_date",
    })
    booked = set()
    for r in rows:
        s = datetime.strptime(r["start_date"], "%Y-%m-%d").date()
        e = datetime.strptime(r["end_date"], "%Y-%m-%d").date()
        cur = s
        while cur < e:
            booked.add(cur.isoformat())
            cur += timedelta(days=1)
    return booked


def compute_targets(rt_id, room_data, booked_dates, today, exclusions):
    cfg = ROOMS[rt_id]
    for date_str, day in sorted(room_data["by_date"].items()):
        if (date_str, rt_id) in exclusions:
            continue
        if day["rooms_available"] <= 0:
            continue
        d_out = (datetime.strptime(date_str, "%Y-%m-%d").date() - today).days
        if d_out < 0:
            continue

        target_minlos = 1 if d_out <= MLOS_WINDOW_DAYS else None

        target_rate = None
        reason_parts = []
        if d_out <= TIER_A_MAX:
            tier_floor, tier_label = cfg["floor_a"], "TierA(0-3d)"
        elif d_out <= TIER_B_MAX:
            tier_floor, tier_label = cfg["floor_b"], "TierB(4-6d)"
        else:
            tier_floor, tier_label = None, None

        if tier_floor is not None:
            if date_str in booked_dates:
                target_rate = tier_floor
                reason_parts.append(f"{tier_label}+booking")
            else:
                reason_parts.append(f"{tier_label}_skip(no_other_booking)")

        if target_minlos is not None:
            reason_parts.append("MLOS=1<=29d")

        cur_rate = day["rate"]
        cur_minlos = day["minLos"]

        # Flag (don't push) when current rate is already at/below the floor.
        # We only ever drop prices, never raise them.
        flag = None
        if target_rate is not None and target_rate > cur_rate + 0.01:
            flag = f"current €{cur_rate:.0f} is below floor €{target_rate:.0f}"
            target_rate = None

        rate_change = target_rate is not None and abs(target_rate - cur_rate) > 0.01
        minlos_change = target_minlos is not None and target_minlos != cur_minlos

        if not (rate_change or minlos_change or flag):
            continue

        yield {
            "date": date_str,
            "rt_id": rt_id,
            "label": cfg["label"],
            "rateID": room_data["rateID"],
            "current_rate": cur_rate,
            "target_rate": target_rate if rate_change else None,
            "current_minlos": cur_minlos,
            "target_minlos": target_minlos if minlos_change else None,
            "flag": flag,
            "reason": " ".join(reason_parts) or "no-op",
            "days_out": d_out,
        }


def group_intervals(changes):
    """Collapse consecutive dates per rateID where (target_rate, target_minlos) match.

    Flag-only items (no actual change to push) are excluded from intervals.
    """
    by_rate = defaultdict(list)
    for c in changes:
        if c["target_rate"] is None and c["target_minlos"] is None:
            continue
        by_rate[c["rateID"]].append(c)

    out = {}
    for rid, items in by_rate.items():
        items.sort(key=lambda x: x["date"])
        intervals = []
        cur = None
        for c in items:
            key = (c["target_rate"], c["target_minlos"])
            d = datetime.strptime(c["date"], "%Y-%m-%d").date()
            if cur and cur["key"] == key and (d - cur["last"]).days == 1:
                cur["end"] = c["date"]
                cur["last"] = d
            else:
                if cur:
                    intervals.append(cur)
                cur = {"start": c["date"], "end": c["date"], "key": key, "last": d}
        if cur:
            intervals.append(cur)
        out[rid] = intervals
    return out


def build_patch_body(intervals_by_rate):
    body = {"rates": []}
    for rid, intervals in intervals_by_rate.items():
        ints = []
        for iv in intervals:
            entry = {"startDate": iv["start"], "endDate": iv["end"]}
            target_rate, target_minlos = iv["key"]
            if target_rate is not None:
                entry["rate"] = target_rate
            if target_minlos is not None:
                entry["minLos"] = target_minlos
            ints.append(entry)
        if ints:
            body["rates"].append({"rateID": rid, "interval": ints})
    return body


def render_text(changes, dry_run, response):
    real = [c for c in changes if c["target_rate"] is not None or c["target_minlos"] is not None]
    flags = [c for c in changes if c.get("flag")]
    if not real and not flags:
        print("No changes proposed.")
        return
    header = "[DRY RUN] " if dry_run else "[PUSHED] "
    print(f"{header}{len(real)} changes to push, {len(flags)} flagged (no action)\n")

    if real:
        by_room = defaultdict(list)
        for c in real:
            by_room[c["label"]].append(c)
        for label in sorted(by_room.keys()):
            items = by_room[label]
            print(f"  {label} ({len(items)})")
            for c in items:
                parts = []
                if c["target_rate"] is not None:
                    parts.append(f"rate €{c['current_rate']:.0f}→€{c['target_rate']:.0f}")
                if c["target_minlos"] is not None:
                    parts.append(f"MLOS {c['current_minlos']}→{c['target_minlos']}")
                print(f"    {c['date']} (T+{c['days_out']:>2}d)  {' · '.join(parts):<32}  [{c['reason']}]")
            print()

    if flags:
        print("Flagged (price already at/below floor — no push):")
        by_room = defaultdict(list)
        for c in flags:
            by_room[c["label"]].append(c)
        for label in sorted(by_room.keys()):
            items = by_room[label]
            print(f"  {label} ({len(items)})")
            for c in items:
                print(f"    {c['date']} (T+{c['days_out']:>2}d)  {c['flag']}")
            print()

    if response is not None:
        ref = response.get("jobReferenceID") if isinstance(response, dict) else response
        print(f"jobReferenceID: {ref}")
        print("Next: re-run sync_availability.py to refresh Supabase, then verify in Cloudbeds.")


def main():
    ap = argparse.ArgumentParser(description="Dynamic pricing & MLOS for hotel rooms")
    ap.add_argument("--start", help="Start date YYYY-MM-DD (default: today)")
    ap.add_argument("--end", help="End date exclusive YYYY-MM-DD (default: today + 30d)")
    ap.add_argument("--push", action="store_true", help="Push to Cloudbeds. Default is dry-run.")
    ap.add_argument("--format", choices=["text", "json"], default="text")
    ap.add_argument("--exclude", nargs="*", default=[],
                    help="Pairs DATE:ROOMTYPEID to skip, e.g. 2026-05-01:<ROOM_TYPE_ID>")
    args = ap.parse_args()

    if not ROOMS:
        raise SystemExit(
            "No room types configured. Set PMS_ROOM_TYPE_ID_1, PMS_ROOM_TYPE_LABEL_1, "
            "PMS_ROOM_TYPE_FLOOR_A_1, PMS_ROOM_TYPE_FLOOR_B_1 (and 2, 3, ...) in .env."
        )

    today = date.today()
    start = args.start or today.isoformat()
    end = args.end or (today + timedelta(days=30)).isoformat()

    exclusions = set()
    for ex in args.exclude:
        if ":" in ex:
            d, rid = ex.split(":", 1)
            exclusions.add((d, rid))

    api = CloudbedsAPI()
    rate_plans = fetch_rate_plans(api, start, end)
    booked_dates = fetch_booked_dates(start, end)

    changes = []
    for rt_id, room_data in rate_plans.items():
        changes.extend(compute_targets(rt_id, room_data, booked_dates, today, exclusions))

    intervals = group_intervals(changes)
    body = build_patch_body(intervals)

    response = None
    if args.push and body["rates"]:
        response = api.patch_rate(body)

    if args.format == "json":
        out = {
            "window": {"start": start, "end": end},
            "booked_dates_count": len(booked_dates),
            "changes": changes,
            "patch_body": body,
            "pushed": bool(args.push and changes),
            "response": response,
        }
        print(json.dumps(out, indent=2, default=str))
    else:
        render_text(changes, dry_run=not args.push, response=response)

    sys.exit(0 if changes is not None else 1)


if __name__ == "__main__":
    main()
