"""
Check upcoming reservations for missing estimated arrival times.
Fetches reservations checking in within the next N days, inspects each for
an arrival time (API field first, then notes), and reports which are missing.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    .venv/bin/python3 tools/check_arrival_times.py
    .venv/bin/python3 tools/check_arrival_times.py --days 7 --format json
    .venv/bin/python3 tools/check_arrival_times.py --from 2026-04-01 --days 7
"""

import argparse
import json
import os
import re
import sys
from datetime import date, timedelta

from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(__file__))
from cloudbeds_api import CloudbedsAPI

load_dotenv()

PROPERTY_ID = os.getenv("PMS_PROPERTY_ID")
if not PROPERTY_ID:
    raise SystemExit("Set PMS_PROPERTY_ID in .env")

# Regex patterns for detecting arrival times in notes (EN + FR)
TIME_PATTERNS = [
    # Explicit times: 15:00, 3:30, 15h00, 15h
    r'\b(\d{1,2})\s*[hH]\s*(\d{2})?\b',
    r'\b(\d{1,2}:\d{2})\b',
    # AM/PM: 3pm, 11 AM
    r'\b(\d{1,2})\s*(am|pm|AM|PM)\b',
    # English context: "arriving at 3", "arrive around 14", "ETA 15:00"
    r'\barri\w*\s+(?:at|around|about|approximately|approx)\s+(\d{1,2}[:\.]?\d{0,2}\s*(?:am|pm|AM|PM)?)',
    r'\bETA\s+(\d{1,2}[:\.]?\d{0,2}\s*(?:am|pm|AM|PM)?)',
    r'\bcheck.?in\s+(?:at|around|about)\s+(\d{1,2}[:\.]?\d{0,2}\s*(?:am|pm|AM|PM)?)',
    # French context: "arrivee vers 15h", "arrive a 14h30"
    r'\barriv\w*\s+(?:vers|a|à|aux\s+alentours\s+de)\s+(\d{1,2}[hH:]?\d{0,2})',
    r'\bvol\s+(?:atterrit|arrive)\s+(?:a|à)\s+(\d{1,2}[hH:]?\d{0,2})',
    # "flight lands at 14:30", "flight at 15h"
    r'\bflight\s+(?:lands?|arrives?|at)\s+(\d{1,2}[:\.]?\d{0,2}\s*(?:am|pm|AM|PM)?)',
]

# OTA relay email domains
OTA_RELAY_DOMAINS = {
    "guest.booking.com", "m.expedia.com", "reply.airbnb.com",
    "guest.airbnb.com", "mchat.booking.com",
}

# Phone country code -> language. Longest prefix matched first.
PHONE_PREFIX_LANGUAGE = [
    ("+351", "Portuguese"),
    ("+33",  "French"),
    ("+39",  "Italian"),
    ("+34",  "Spanish"),
    ("+49",  "German"),
    ("+31",  "Dutch"),
    ("+82",  "Korean"),
    ("+81",  "Japanese"),
    ("+86",  "Chinese"),
    ("+7",   "Russian"),
]

# Country fallback / disambiguation for shared prefixes (Belgium +32, Switzerland +41).
COUNTRY_LANGUAGE_OVERRIDE = {
    "BE": "Dutch",     # default to Dutch only if guestCountry says BE-NL — kept simple: Dutch for BE, French for FR
    "NL": "Dutch",
    "FR": "French",
    "IT": "Italian",
    "ES": "Spanish",
    "DE": "German",
    "AT": "German",
    "PT": "Portuguese",
    "BR": "Portuguese",
    "JP": "Japanese",
    "KR": "Korean",
    "CN": "Chinese",
    "RU": "Russian",
    "CH": "French",    # default Swiss to French
}


def detect_language(phone, country):
    """Detect guest's preferred email language from phone country code, then country, then English."""
    if phone:
        normalized = phone.replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
        if not normalized.startswith("+") and normalized.startswith("00"):
            normalized = "+" + normalized[2:]
        # Special handling for Belgium (+32) and Switzerland (+41) — disambiguate via country
        if normalized.startswith("+32"):
            return COUNTRY_LANGUAGE_OVERRIDE.get((country or "").upper(), "French")
        if normalized.startswith("+41"):
            return COUNTRY_LANGUAGE_OVERRIDE.get((country or "").upper(), "French")
        for prefix, language in PHONE_PREFIX_LANGUAGE:
            if normalized.startswith(prefix):
                return language
        # Recognised English-speaking prefixes — return English explicitly
        if any(normalized.startswith(p) for p in ("+44", "+1", "+61", "+64", "+353")):
            return "English"
    if country:
        return COUNTRY_LANGUAGE_OVERRIDE.get(country.upper(), "English")
    return "English"


def get_lead_guest(reservation):
    """Return the main guest dict from the guestList."""
    guest_list = reservation.get("guestList", {})
    for g in guest_list.values():
        if g.get("isMainGuest"):
            return g
    return next(iter(guest_list.values()), {}) if guest_list else {}


def extract_time_from_notes(notes_text):
    """Search notes text for arrival time patterns. Returns matched string or None."""
    if not notes_text:
        return None
    for pattern in TIME_PATTERNS:
        match = re.search(pattern, notes_text, re.IGNORECASE)
        if match:
            return match.group(0).strip()
    return None


def classify_email(email):
    """Classify an email address: direct, ota_relay, or missing."""
    if not email:
        return "missing"
    domain = email.split("@")[1].lower() if "@" in email else ""
    if domain in OTA_RELAY_DOMAINS:
        return "ota_relay"
    return "direct"


def check_reservations(api, start_date, end_date):
    """Fetch reservations and check each for arrival time."""
    # Step 1: Get reservation list
    data = api.get_reservations(
        PROPERTY_ID,
        status="confirmed,not_confirmed",
        checkInFrom=start_date.isoformat(),
        checkInTo=end_date.isoformat(),
        includeGuestsDetails=1,
        pageSize=50,
    )
    if not data.get("success"):
        print(f"Error fetching reservations: {data}", file=sys.stderr)
        sys.exit(1)

    reservations = data.get("data", [])
    results = []
    seen_emails = set()
    field_logged = False

    for res in reservations:
        res_id = res.get("reservationID")
        guest = get_lead_guest(res)
        guest_email = guest.get("guestEmail", "")
        guest_first = guest.get("guestFirstName", "")
        guest_last = guest.get("guestLastName", "")
        guest_name = f"{guest_first} {guest_last}".strip() or res.get("guestName", "Unknown")
        guest_phone = guest.get("guestPhone", "") or ""
        guest_country = guest.get("guestCountry", "") or ""

        # Deduplicate by email
        if guest_email and guest_email in seen_emails:
            continue
        if guest_email:
            seen_emails.add(guest_email)

        # Room type from guest's room list
        rooms_raw = guest.get("rooms", [])
        room_types = []
        for r in rooms_raw:
            t = r.get("roomTypeName", "")
            if t and t not in room_types:
                room_types.append(t)
        room_type = ", ".join(room_types) or "Unknown"

        # Step 2: Get full reservation details
        detail = api.get_reservation(res_id, PROPERTY_ID)
        detail_data = detail.get("data", detail) if isinstance(detail, dict) else {}

        # Log all keys on first reservation for field discovery
        if not field_logged:
            arrival_keys = [k for k in detail_data.keys()
                           if any(term in k.lower() for term in ["arrival", "eta", "time", "checkin"])]
            if arrival_keys:
                print(f"[Discovery] Arrival-related fields found: {arrival_keys}", file=sys.stderr)
            field_logged = True

        # Step 3: Check estimatedArrivalTime field (and common variants)
        arrival_time = None
        arrival_source = None
        for field_name in ["estimatedArrivalTime", "arrivalTime", "estimated_arrival_time",
                           "checkInTime", "check_in_time"]:
            val = detail_data.get(field_name)
            if val and str(val).strip():
                arrival_time = str(val).strip()
                arrival_source = f"api:{field_name}"
                break

        # Step 4: Check notes if no API field
        if not arrival_time:
            notes = detail_data.get("notes", [])
            notes_text = ""
            if isinstance(notes, list):
                notes_text = " ".join(
                    n.get("note", "") if isinstance(n, dict) else str(n)
                    for n in notes
                )
            elif isinstance(notes, str):
                notes_text = notes

            # Also check unstructuredNotes or similar
            for notes_field in ["unstructuredNotes", "reservationNotes", "guestNotes"]:
                extra = detail_data.get(notes_field, "")
                if extra:
                    notes_text += " " + str(extra)

            found_time = extract_time_from_notes(notes_text)
            if found_time:
                arrival_time = found_time
                arrival_source = "notes"

        # Fall back to top-level reservation fields if guestList is missing phone/country
        if not guest_phone:
            guest_phone = detail_data.get("guestPhone", "") or ""
        if not guest_country:
            guest_country = detail_data.get("guestCountry", "") or ""

        email_type = classify_email(guest_email)
        status = "ok" if arrival_time else "missing"
        language = detect_language(guest_phone, guest_country)

        results.append({
            "reservation_id": str(res_id),
            "guest_name": guest_name,
            "guest_first_name": guest_first or (guest_name.split()[0] if guest_name else ""),
            "guest_email": guest_email or "",
            "email_type": email_type,
            "guest_phone": guest_phone,
            "guest_country": guest_country,
            "language": language,
            "check_in": res.get("startDate", ""),
            "check_out": res.get("endDate", ""),
            "room_type": room_type,
            "adults": res.get("adults", 0),
            "children": int(res.get("children", 0)),
            "arrival_time": arrival_time,
            "arrival_time_source": arrival_source,
            "status": status,
        })

    return results


def format_text(results, start_date, end_date):
    """Format results as human-readable text."""
    total = len(results)
    with_time = sum(1 for r in results if r["status"] == "ok")
    missing = total - with_time

    lines = [
        f"Arrival Time Check: {start_date} to {end_date}",
        f"{total} arrivals | {with_time} have arrival times | {missing} missing",
        "",
    ]

    if missing:
        lines.append("MISSING ARRIVAL TIMES:")
        for r in results:
            if r["status"] == "missing":
                email_note = ""
                if r["email_type"] == "missing":
                    email_note = " [NO EMAIL]"
                elif r["email_type"] == "ota_relay":
                    email_note = " [OTA relay]"
                lines.append(
                    f"  - {r['guest_name']} | Check-in: {r['check_in']} | "
                    f"{r['room_type']} | {r['language']} | {r['guest_email']}{email_note}"
                )
        lines.append("")

    ok_results = [r for r in results if r["status"] == "ok"]
    if ok_results:
        lines.append("HAVE ARRIVAL TIMES:")
        for r in ok_results:
            lines.append(
                f"  - {r['guest_name']} | Check-in: {r['check_in']} | "
                f"Arriving: {r['arrival_time']} (source: {r['arrival_time_source']})"
            )

    return "\n".join(lines)


def format_json(results, start_date, end_date):
    """Format results as JSON."""
    total = len(results)
    with_time = sum(1 for r in results if r["status"] == "ok")
    return json.dumps({
        "period": {"from": start_date.isoformat(), "to": end_date.isoformat()},
        "summary": {
            "total": total,
            "with_arrival_time": with_time,
            "missing": total - with_time,
        },
        "reservations": results,
    }, indent=2)


def main():
    parser = argparse.ArgumentParser(
        description="Check upcoming reservations for missing estimated arrival times"
    )
    parser.add_argument(
        "--from", dest="from_date", type=date.fromisoformat,
        help="Start date (ISO format, default: today)",
    )
    parser.add_argument(
        "--days", type=int, default=7,
        help="Number of days to look ahead (default: 7)",
    )
    parser.add_argument(
        "--format", dest="output_format", choices=["text", "json"], default="text",
        help="Output format (default: text)",
    )
    args = parser.parse_args()

    start_date = args.from_date or date.today()
    end_date = start_date + timedelta(days=args.days)

    api = CloudbedsAPI()
    results = check_reservations(api, start_date, end_date)

    if args.output_format == "json":
        print(format_json(results, start_date, end_date))
    else:
        print(format_text(results, start_date, end_date))

    # Exit with non-zero if there are missing arrival times (useful for scripting)
    missing = sum(1 for r in results if r["status"] == "missing")
    if missing:
        sys.exit(1)


if __name__ == "__main__":
    main()
