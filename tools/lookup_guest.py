"""
Look up a guest in Cloudbeds by email, name, or OTA booking reference.

Returns booking status and reservation details — use this before drafting email
replies to know whether you're talking to a new inquiry, someone with an upcoming
booking, a current in-house guest, or a past guest.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/lookup_guest.py --email guest@example.com
    python tools/lookup_guest.py --name "Some Name"
    python tools/lookup_guest.py --booking-ref 5832931796
    python tools/lookup_guest.py --email guest@example.com --format json

Output status values:
    future      — has a confirmed reservation with check-in after today
    current     — currently checked in
    past_only   — has reservations, but all are in the past
    none        — no record in Cloudbeds
"""

import os
import sys
import json
import argparse
from datetime import date

sys.path.insert(0, os.path.dirname(__file__))

from dotenv import load_dotenv
from cloudbeds_api import CloudbedsAPI

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

# Property ID — set PMS_PROPERTY_ID in your .env
PROPERTY_ID = os.getenv("PMS_PROPERTY_ID")
if not PROPERTY_ID:
    raise SystemExit("Set PMS_PROPERTY_ID in .env")

# Reservation statuses that count as "confirmed" (not cancelled/no-show)
ACTIVE_STATUSES = {"confirmed", "checked_in", "not_confirmed"}


def classify_reservation(res, today):
    """Classify a single reservation relative to today."""
    check_in = res.get("startDate") or res.get("checkInDate") or ""
    check_out = res.get("endDate") or res.get("checkOutDate") or ""
    status = (res.get("status") or "").lower()

    try:
        ci = date.fromisoformat(check_in[:10])
        co = date.fromisoformat(check_out[:10])
    except ValueError:
        return "past"

    if ci <= today <= co and status not in ("cancelled", "no_show"):
        return "current"
    elif ci > today and status not in ("cancelled", "no_show"):
        return "future"
    else:
        return "past"


def _build_result(identifier, guest_name, guest_id, all_reservations, today):
    """Build a standardised result dict from a list of reservations."""
    if not all_reservations:
        return {
            "identifier": identifier,
            "status": "none",
            "guest_id": guest_id,
            "guest_name": guest_name,
            "reservations": [],
        }

    classified = []
    for res in all_reservations:
        res_class = classify_reservation(res, today)
        classified.append({
            "reservation_id": res.get("reservationID"),
            "status": res.get("status"),
            "classification": res_class,
            "check_in": res.get("startDate") or res.get("checkInDate"),
            "check_out": res.get("endDate") or res.get("checkOutDate"),
            "room_type": res.get("roomTypeName") or res.get("roomType"),
            "adults": res.get("adults"),
            "children": res.get("children"),
            "total": res.get("balance") or res.get("grandTotal"),
            "source": res.get("sourceName"),
            "third_party_id": res.get("thirdPartyIdentifier"),
        })

    classes = {r["classification"] for r in classified}
    if "current" in classes:
        overall_status = "current"
    elif "future" in classes:
        overall_status = "future"
    else:
        overall_status = "past_only"

    def sort_key(r):
        order = {"current": 0, "future": 1, "past": 2}
        return (order.get(r["classification"], 3), r["check_in"] or "")

    classified.sort(key=sort_key)

    return {
        "identifier": identifier,
        "status": overall_status,
        "guest_id": guest_id,
        "guest_name": guest_name,
        "reservations": classified,
    }


_MAX_PAGES = 10  # cap pagination at 1000 reservations to keep latency bounded


def _scan_reservations(api, predicate, max_pages=_MAX_PAGES):
    """Paginate getReservations sorted by most recent and return rows matching predicate.

    Cloudbeds silently ignores thirdPartyIdentifier and guestName filters on
    getReservations, so we have to paginate and filter client-side.
    """
    matches = []
    for page in range(1, max_pages + 1):
        resp = api._get("getReservations", {
            "propertyID": PROPERTY_ID,
            "pageNumber": page,
            "pageSize": 100,
            "sortByRecent": "true",
        })
        chunk = resp.get("data") or []
        if not chunk:
            break
        matches.extend(r for r in chunk if predicate(r))
        if len(chunk) < 100:
            break
    return matches


def lookup_by_booking_ref(booking_ref):
    """Look up a reservation by OTA third-party booking reference (e.g. Booking.com number)."""
    api = CloudbedsAPI()
    today = date.today()

    ref = str(booking_ref).strip()
    reservations = _scan_reservations(api, lambda r: str(r.get("thirdPartyIdentifier") or "").strip() == ref)

    guest_name = reservations[0].get("guestName") if reservations else None
    guest_id = reservations[0].get("guestID") if reservations else None

    return _build_result(f"ref:{booking_ref}", guest_name, guest_id, reservations, today)


def lookup_by_name(name):
    """Look up a guest by name (case-insensitive substring match across recent reservations)."""
    api = CloudbedsAPI()
    today = date.today()

    needle = name.strip().lower()
    reservations = _scan_reservations(api, lambda r: needle in (r.get("guestName") or "").lower())

    guest_name = reservations[0].get("guestName") if reservations else None
    guest_id = reservations[0].get("guestID") if reservations else None

    return _build_result(f"name:{name}", guest_name, guest_id, reservations, today)


def lookup_guest(email):
    """Look up a guest by email in Cloudbeds via getGuestList."""
    api = CloudbedsAPI()
    today = date.today()

    guests_resp = api._get("getGuestList", {
        "propertyID": PROPERTY_ID,
        "guestEmail": email,
        "pageSize": 20,
    })
    guests = guests_resp.get("data") or []

    if not guests:
        return _build_result(email, None, None, [], today)

    primary = guests[0]
    guest_name = primary.get("guestName") or ""
    primary_guest_id = primary.get("guestID")

    # Each guest row is per-reservation; collect their reservation IDs and fetch full detail.
    seen = set()
    all_reservations = []
    for g in guests:
        rid = g.get("reservationID")
        if not rid or rid in seen:
            continue
        seen.add(rid)
        try:
            detail = api.get_reservation(rid, PROPERTY_ID)
        except Exception:
            continue
        data = detail.get("data") if isinstance(detail, dict) else None
        if data:
            all_reservations.append(data)

    return _build_result(email, guest_name, primary_guest_id, all_reservations, today)


def print_result(result):
    """Print guest lookup result in readable format."""
    print(f"Search: {result['identifier']}")
    print(f"Status: {result['status'].upper()}")

    if result["guest_name"]:
        print(f"Guest:  {result['guest_name']} (ID: {result['guest_id']})")

    if not result["reservations"]:
        print("\nNo reservations found.")
        return

    print(f"\nReservations ({len(result['reservations'])}):")
    for res in result["reservations"]:
        flag = ""
        if res["classification"] == "current":
            flag = " ← IN HOUSE"
        elif res["classification"] == "future":
            flag = " ← UPCOMING"
        print(f"\n  [{res['classification'].upper()}]{flag}")
        print(f"  Reservation ID: {res['reservation_id']}")
        print(f"  Status:         {res['status']}")
        print(f"  Check-in:       {res['check_in']}")
        print(f"  Check-out:      {res['check_out']}")
        if res["room_type"]:
            print(f"  Room:           {res['room_type']}")
        if res.get("source"):
            print(f"  Source:         {res['source']}")
        if res.get("third_party_id"):
            print(f"  OTA Ref:        {res['third_party_id']}")
        guests_str = []
        if res["adults"]:
            guests_str.append(f"{res['adults']} adults")
        if res["children"]:
            guests_str.append(f"{res['children']} children")
        if guests_str:
            print(f"  Guests:         {', '.join(guests_str)}")


def main():
    parser = argparse.ArgumentParser(description="Look up a guest in Cloudbeds")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--email", help="Guest email address to search for")
    group.add_argument("--name", help="Guest name to search for")
    group.add_argument("--booking-ref", help="OTA booking reference number (e.g. Booking.com ID)")
    parser.add_argument("--format", choices=["text", "json"], default="text",
                        help="Output format (default: text)")
    args = parser.parse_args()

    if args.email:
        result = lookup_guest(args.email)
    elif args.name:
        result = lookup_by_name(args.name)
    elif args.booking_ref:
        result = lookup_by_booking_ref(args.booking_ref)

    if args.format == "json":
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print_result(result)


if __name__ == "__main__":
    main()
