"""
Check room availability using Cloudbeds API (authoritative) and Supabase (context/calendar).

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/check_availability.py --start 2026-04-01 --end 2026-04-05
    python tools/check_availability.py --start 2026-04-01 --end 2026-04-05 --format json
    python tools/check_availability.py --next-available --after 2026-07-01
    python tools/check_availability.py --month 2026-07
"""

import os
import sys
import json
import argparse
from datetime import datetime, timedelta
from collections import defaultdict

sys.path.insert(0, os.path.dirname(__file__))

import requests
from dotenv import load_dotenv
from cloudbeds_api import CloudbedsAPI

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
SB_HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
}

# Property ID — set PMS_PROPERTY_ID in your .env
PROPERTY_ID = os.getenv("PMS_PROPERTY_ID")
if not PROPERTY_ID:
    raise SystemExit("Set PMS_PROPERTY_ID in .env")


def supabase_get(path, params=None):
    r = requests.get(f"{SUPABASE_URL}/rest/v1/{path}", headers=SB_HEADERS, params=params)
    r.raise_for_status()
    return r.json()


def get_available_rooms(api, start_date, end_date):
    """Get available room types from Cloudbeds API (authoritative source)."""
    result = api._get("getAvailableRoomTypes", {
        "propertyID": PROPERTY_ID,
        "startDate": start_date,
        "endDate": end_date,
    })
    if not result.get("success"):
        return []

    rooms = []
    seen = set()
    for prop in result.get("data", []):
        for room in prop.get("propertyRooms", []):
            type_id = room.get("roomTypeID")
            # API may return multiple rate plans per room type — take the first
            if type_id in seen:
                continue
            seen.add(type_id)
            rooms.append({
                "room_type_id": type_id,
                "room_type": room.get("roomTypeName", ""),
                "room_type_short": room.get("roomTypeNameShort", ""),
                "available_count": room.get("roomsAvailable", 0),
                "rate": room.get("roomRate"),
                "max_guests": room.get("maxGuests"),
                "description": room.get("roomTypeDescription", ""),
            })
    return rooms


def get_overlapping_bookings(start_date, end_date):
    """Get existing reservations that overlap with the requested dates (from Supabase)."""
    return supabase_get("reservations", {
        "status": "in.(confirmed,checked_in,not_confirmed)",
        "start_date": f"lt.{end_date}",
        "end_date": f"gt.{start_date}",
        "select": "reservation_id,start_date,end_date,guest_name,status,adults,children",
        "order": "start_date.asc",
    })


# ---- Specific date range (existing behaviour) ----

def check_availability(start_date, end_date, output_format="text"):
    api = CloudbedsAPI()

    available = get_available_rooms(api, start_date, end_date)
    bookings = get_overlapping_bookings(start_date, end_date)

    nights = (datetime.strptime(end_date, "%Y-%m-%d") - datetime.strptime(start_date, "%Y-%m-%d")).days

    # Cloudbeds roomRate is the TOTAL stay price, not per-night.
    # Compute per-night rate for clarity.
    for room in available:
        if room.get("rate") and nights > 0:
            room["rate_per_night"] = round(room["rate"] / nights)
            room["rate_total"] = room["rate"]
        else:
            room["rate_per_night"] = room.get("rate")
            room["rate_total"] = room.get("rate")

    total_available = sum(r["available_count"] for r in available)

    result = {
        "requested": {"start": start_date, "end": end_date, "nights": nights},
        "available_rooms": available,
        "total_available": total_available,
        "existing_bookings": [{
            "reservation_id": b["reservation_id"],
            "guest_name": b["guest_name"],
            "start_date": b["start_date"],
            "end_date": b["end_date"],
            "status": b["status"],
            "guests": f"{b.get('adults', 0)} adults, {b.get('children', 0)} children",
        } for b in bookings],
    }

    if output_format == "json":
        print(json.dumps(result, indent=2))
    else:
        print(f"Availability: {start_date} to {end_date} ({nights} nights)")
        print("=" * 55)

        if available:
            print(f"\nAvailable room types ({total_available} total rooms):")
            for r in available:
                rate_str = f" — EUR {r['rate_per_night']}/night (EUR {r['rate_total']} total)" if r.get("rate_per_night") else ""
                print(f"  - {r['room_type']} ({r['room_type_short']}): "
                      f"{r['available_count']} room(s), max {r['max_guests']} guests{rate_str}")
        else:
            print(f"\nNo rooms available for these dates.")

        if bookings:
            print(f"\nExisting bookings ({len(bookings)}):")
            for b in bookings:
                print(f"  - {b['guest_name']}: {b['start_date']} to {b['end_date']} ({b['status']})")

        if not available:
            print("\nTip: Try different dates or check Cloudbeds directly for availability.")

    return result


# ---- Next available (from Supabase calendar) ----

def find_next_available(after_date, output_format="text"):
    """Find next available dates from the Supabase availability calendar."""
    rows = supabase_get("availability_calendar", {
        "rooms_available": "gt.0",
        "date": f"gte.{after_date}",
        "select": "date,room_type_name,rate_plan_name,rooms_available,rate",
        "order": "date.asc,room_type_name.asc",
        "limit": "500",
    })

    if not rows:
        print(f"No availability found after {after_date} in the calendar.")
        print("Tip: Run 'python tools/sync_availability.py' to refresh the calendar.")
        return {"after": after_date, "available": []}

    # Deduplicate: keep lowest rate per room type per date
    best = {}
    for row in rows:
        key = (row["room_type_name"], row["date"])
        if key not in best or (row["rate"] or 0) < (best[key]["rate"] or 0):
            best[key] = row

    by_room = defaultdict(list)
    for row in best.values():
        by_room[row["room_type_name"]].append(row)

    stretches = []
    for room_name, dates in by_room.items():
        sorted_dates = sorted(dates, key=lambda x: x["date"])
        # Find contiguous runs
        current_start = sorted_dates[0]["date"]
        current_end = sorted_dates[0]["date"]
        current_rate = sorted_dates[0]["rate"]

        for i in range(1, len(sorted_dates)):
            prev = datetime.strptime(sorted_dates[i - 1]["date"], "%Y-%m-%d")
            curr = datetime.strptime(sorted_dates[i]["date"], "%Y-%m-%d")
            if (curr - prev).days == 1:
                current_end = sorted_dates[i]["date"]
            else:
                end_checkout = (datetime.strptime(current_end, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
                nights = (datetime.strptime(end_checkout, "%Y-%m-%d") - datetime.strptime(current_start, "%Y-%m-%d")).days
                stretches.append({
                    "room_type": room_name,
                    "start": current_start,
                    "end": end_checkout,
                    "nights": nights,
                    "rate_per_night": current_rate,
                })
                current_start = sorted_dates[i]["date"]
                current_end = sorted_dates[i]["date"]
                current_rate = sorted_dates[i]["rate"]

        end_checkout = (datetime.strptime(current_end, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        nights = (datetime.strptime(end_checkout, "%Y-%m-%d") - datetime.strptime(current_start, "%Y-%m-%d")).days
        stretches.append({
            "room_type": room_name,
            "start": current_start,
            "end": end_checkout,
            "nights": nights,
            "rate_per_night": current_rate,
        })

    stretches.sort(key=lambda x: x["start"])

    result = {"after": after_date, "available_stretches": stretches}

    if output_format == "json":
        print(json.dumps(result, indent=2))
    else:
        print(f"Next availability after {after_date}")
        print("=" * 55)
        if stretches:
            for s in stretches:
                print(f"  - {s['room_type']}: {s['start']} to {s['end']} "
                      f"({s['nights']} nights, EUR {s['rate_per_night']}/night)")
        else:
            print("  No availability found.")

    return result


# ---- Monthly overview (from Supabase calendar) ----

def month_overview(year_month, output_format="text"):
    """Show availability overview for a month from Supabase calendar."""
    year, month = map(int, year_month.split("-"))
    start = f"{year}-{month:02d}-01"
    if month == 12:
        end = f"{year + 1}-01-01"
    else:
        end = f"{year}-{month + 1:02d}-01"

    rows = supabase_get("availability_calendar", {
        "date": f"gte.{start}",
        "and": f"(date.lt.{end})",
        "select": "date,room_type_name,rooms_available,rate",
        "order": "date.asc,room_type_name.asc",
    })

    # Build grid: room_type -> {date: {available, rate}}
    # A room is available if ANY rate plan has availability; use lowest rate
    grid = defaultdict(dict)
    all_dates = set()
    for row in rows:
        rt = row["room_type_name"]
        d = row["date"]
        existing = grid[rt].get(d)
        if existing is None:
            grid[rt][d] = {"available": row["rooms_available"], "rate": row["rate"]}
        else:
            # Take max availability and min rate across rate plans
            grid[rt][d] = {
                "available": max(existing["available"], row["rooms_available"]),
                "rate": min(r for r in [existing["rate"], row["rate"]] if r is not None) if any(r is not None for r in [existing["rate"], row["rate"]]) else None,
            }
        all_dates.add(d)

    all_dates = sorted(all_dates)
    room_types = sorted(grid.keys())

    result = {
        "month": year_month,
        "dates": all_dates,
        "rooms": {rt: grid[rt] for rt in room_types},
    }

    if output_format == "json":
        print(json.dumps(result, indent=2))
    else:
        import calendar
        month_name = calendar.month_name[month]
        print(f"Availability: {month_name} {year}")
        print("=" * 55)

        if not all_dates:
            print("\nNo calendar data for this month.")
            print("Tip: Run 'python tools/sync_availability.py' to populate.")
            return result

        for rt in room_types:
            avail_dates = [d for d in all_dates if grid[rt].get(d, {}).get("available", 0) > 0]
            total_days = len(all_dates)
            avail_count = len(avail_dates)

            if avail_count == 0:
                status = "FULLY BOOKED"
            elif avail_count == total_days:
                status = "AVAILABLE all month"
            else:
                status = f"AVAILABLE {avail_count}/{total_days} days"

            # Get typical rate
            rates = [grid[rt][d]["rate"] for d in avail_dates if grid[rt][d].get("rate")]
            rate_str = f" — EUR {min(rates)}-{max(rates)}/night" if rates else ""

            print(f"\n  {rt}: {status}{rate_str}")

            if 0 < avail_count < total_days:
                # Show available date ranges
                avail_sorted = sorted(avail_dates)
                ranges = []
                range_start = avail_sorted[0]
                range_end = avail_sorted[0]
                for i in range(1, len(avail_sorted)):
                    prev = datetime.strptime(avail_sorted[i - 1], "%Y-%m-%d")
                    curr = datetime.strptime(avail_sorted[i], "%Y-%m-%d")
                    if (curr - prev).days == 1:
                        range_end = avail_sorted[i]
                    else:
                        ranges.append(f"{range_start} to {range_end}")
                        range_start = avail_sorted[i]
                        range_end = avail_sorted[i]
                ranges.append(f"{range_start} to {range_end}")
                print(f"    Available: {', '.join(ranges)}")

    return result


def main():
    parser = argparse.ArgumentParser(description="Check room availability")
    parser.add_argument("--start", help="Check-in date (YYYY-MM-DD)")
    parser.add_argument("--end", help="Check-out date (YYYY-MM-DD)")
    parser.add_argument("--format", choices=["text", "json"], default="text",
                        help="Output format (default: text)")
    parser.add_argument("--next-available", action="store_true",
                        help="Find next available dates (uses Supabase calendar)")
    parser.add_argument("--after", help="Start searching from this date (with --next-available)")
    parser.add_argument("--month", help="Show monthly overview (YYYY-MM, uses Supabase calendar)")
    args = parser.parse_args()

    if args.next_available:
        after = args.after or datetime.now().strftime("%Y-%m-%d")
        find_next_available(after, args.format)
    elif args.month:
        month_overview(args.month, args.format)
    elif args.start and args.end:
        check_availability(args.start, args.end, args.format)
    else:
        parser.error("Provide --start/--end, --next-available, or --month")


if __name__ == "__main__":
    main()
