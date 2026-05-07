#!/usr/bin/env python3
"""
Scan upcoming Cloudbeds reservations and identify guests who qualify
for a pre-arrival welcome message.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Criteria:
  - Premium room types only by default (PREMIUM_ROOM_SHORTS, configurable below)
  - Check-in within the scan window (default: 7-21 days out)
  - --all-rooms flag broadens the scan to all room type short codes

Usage:
    python3 tools/pre_arrival_scan.py [--days-min 7] [--days-max 21] [--format json|text] [--all-rooms]
"""

import argparse
import json
import os
import sys
from datetime import datetime, timedelta

from dotenv import load_dotenv

# Ensure project root is on path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tools.cloudbeds_api import CloudbedsAPI

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

PROPERTY_ID = os.getenv("PMS_PROPERTY_ID")
if not PROPERTY_ID:
    raise SystemExit("Set PMS_PROPERTY_ID in .env")

# Room type short codes that qualify for proactive outreach.
# Override these via env (comma-separated) if your property uses different codes.
# Example .env:  PREMIUM_ROOM_SHORTS=SUI,DEL
PREMIUM_ROOM_SHORTS = set(
    s.strip() for s in os.getenv("PREMIUM_ROOM_SHORTS", "SUI,DEL").split(",") if s.strip()
)

# All room type short codes for --all-rooms mode (override via env if desired).
ALL_ROOM_SHORTS = set(
    s.strip() for s in os.getenv("ALL_ROOM_SHORTS", "SUI,DEL,BAL,TER,QUE,VIL").split(",") if s.strip()
)


def scan_upcoming(days_min=7, days_max=21, all_rooms=False):
    """Return list of qualifying reservations with full details."""
    api = CloudbedsAPI()

    from_date = (datetime.now() + timedelta(days=days_min)).strftime("%Y-%m-%d")
    to_date = (datetime.now() + timedelta(days=days_max)).strftime("%Y-%m-%d")

    res = api.get_reservations(
        PROPERTY_ID,
        status="confirmed",
        checkInFrom=from_date,
        checkInTo=to_date,
    )

    reservations = res.get("data", [])
    qualifying = []

    for r in reservations:
        res_id = r["reservationID"]
        # Get full reservation details to check room type
        detail = api.get_reservation(res_id, PROPERTY_ID)
        data = detail.get("data", {})

        assigned = data.get("assigned", [])
        if not assigned:
            continue

        room_short = assigned[0].get("roomTypeNameShort", "")
        target_rooms = ALL_ROOM_SHORTS if all_rooms else PREMIUM_ROOM_SHORTS
        if room_short not in target_rooms:
            continue

        guest_list = data.get("guestList", {})
        main_guest = None
        for g in guest_list.values():
            if g.get("isMainGuest"):
                main_guest = g
                break
        if not main_guest:
            continue

        check_in = data.get("startDate", "")
        check_out = data.get("endDate", "")
        nights = 0
        if check_in and check_out:
            try:
                d_in = datetime.strptime(check_in, "%Y-%m-%d")
                d_out = datetime.strptime(check_out, "%Y-%m-%d")
                nights = (d_out - d_in).days
            except ValueError:
                pass

        daily_rates = assigned[0].get("dailyRates", [])
        nightly_rate = daily_rates[0]["rate"] if daily_rates else 0

        qualifying.append({
            "reservation_id": res_id,
            "guest_first_name": main_guest.get("guestFirstName", ""),
            "guest_last_name": main_guest.get("guestLastName", ""),
            "guest_email": main_guest.get("guestEmail", ""),
            "guest_country": main_guest.get("guestCountry", ""),
            "guest_phone": main_guest.get("guestPhone", ""),
            "check_in": check_in,
            "check_out": check_out,
            "nights": nights,
            "room_type": assigned[0].get("roomTypeName", ""),
            "room_type_short": room_short,
            "room_name": assigned[0].get("roomName", ""),
            "nightly_rate": nightly_rate,
            "total": data.get("total", 0),
            "source": data.get("source", ""),
            "is_ota": data.get("source", "") in ("Booking.com", "Expedia"),
        })

    # Sort by check-in date
    qualifying.sort(key=lambda x: x["check_in"])
    return qualifying


def format_text(guests):
    """Format results as readable text."""
    if not guests:
        print("No qualifying guests found in the scan window.")
        return

    print(f"Found {len(guests)} guest(s) qualifying for pre-arrival outreach:\n")
    for g in guests:
        ota_note = " (OTA relay)" if g["is_ota"] else " (direct)"
        print(f"  {g['guest_first_name']} {g['guest_last_name']}")
        print(f"    Room:     {g['room_type']} ({g['room_name']})")
        print(f"    Dates:    {g['check_in']} to {g['check_out']} ({g['nights']} nights)")
        print(f"    Rate:     €{g['nightly_rate']}/night (€{g['total']} total)")
        print(f"    Country:  {g['guest_country']}")
        print(f"    Email:    {g['guest_email']}{ota_note}")
        print(f"    Source:   {g['source']}")
        print()


def main():
    parser = argparse.ArgumentParser(description="Scan for pre-arrival outreach candidates")
    parser.add_argument("--days-min", type=int, default=7,
                        help="Minimum days until check-in (default: 7)")
    parser.add_argument("--days-max", type=int, default=21,
                        help="Maximum days until check-in (default: 21)")
    parser.add_argument("--all-rooms", action="store_true",
                        help="Include all room types, not just premium rooms")
    parser.add_argument("--format", choices=["text", "json"], default="text",
                        help="Output format (default: text)")
    args = parser.parse_args()

    try:
        guests = scan_upcoming(args.days_min, args.days_max, args.all_rooms)
    except Exception as e:
        print(f"Error scanning reservations: {e}", file=sys.stderr)
        sys.exit(1)

    if args.format == "json":
        print(json.dumps(guests, indent=2))
    else:
        format_text(guests)

    # Exit with code 0 if guests found, 0 if none (not an error)
    sys.exit(0)


if __name__ == "__main__":
    main()
