"""
Guests of the Week Report
Fetches next week's arriving guests from Cloudbeds, finds their LinkedIn profile
via DuckDuckGo search, then enriches via Findymail's business-profile endpoint.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    .venv/bin/python3 tools/guests_of_week.py
    .venv/bin/python3 tools/guests_of_week.py --week 2026-03-28  # specific Monday
"""

import argparse
import os
import re
import sys
from datetime import date, timedelta

import requests
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(__file__))
from cloudbeds_api import CloudbedsAPI

load_dotenv()

PROPERTY_ID = os.getenv("PMS_PROPERTY_ID")
if not PROPERTY_ID:
    raise SystemExit("Set PMS_PROPERTY_ID in .env")
FINDYMAIL_API_KEY = os.getenv("FINDYMAIL_API_KEY")
FINDYMAIL_URL = "https://app.findymail.com/api/search/business-profile"

PERSONAL_DOMAINS = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com",
    "icloud.com", "me.com", "live.com", "msn.com", "proton.me",
    "protonmail.com", "aol.com",
}


def get_week_range(anchor: date | None = None) -> tuple[date, date]:
    """Return Monday–Sunday of next week (or the week containing anchor)."""
    if anchor is None:
        today = date.today()
        days_until_monday = (7 - today.weekday()) % 7 or 7
        monday = today + timedelta(days=days_until_monday)
    else:
        monday = anchor - timedelta(days=anchor.weekday())
    return monday, monday + timedelta(days=6)


def get_arriving_guests(api: CloudbedsAPI, start: date, end: date) -> list[dict]:
    """Return reservations with check-in during the date range."""
    data = api.get_reservations(
        PROPERTY_ID,
        status="confirmed,not_confirmed",
        checkInFrom=start.isoformat(),
        checkInTo=end.isoformat(),
        includeGuestsDetails=1,
        pageSize=50,
    )
    if not data.get("success"):
        print(f"Error fetching reservations: {data}")
        return []
    return data.get("data", [])


def find_linkedin_url(name: str, email: str) -> str | None:
    """Search DuckDuckGo for the person's LinkedIn profile URL."""
    domain = email.split("@")[1] if "@" in email else ""
    query = f'"{name}" site:linkedin.com/in'
    if domain and domain not in PERSONAL_DOMAINS:
        query = f'"{name}" "{domain}" site:linkedin.com/in'

    try:
        resp = requests.get(
            "https://html.duckduckgo.com/html/",
            params={"q": query},
            headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"},
            timeout=10,
        )
        urls = re.findall(r'https?://(?:www\.)?linkedin\.com/in/[a-zA-Z0-9\-_%]+', resp.text)
        if urls:
            # Deduplicate, take first
            seen = []
            for u in urls:
                if u not in seen:
                    seen.append(u)
            return seen[0]
    except Exception as e:
        print(f"  [LinkedIn search] Error for {name}: {e}")
    return None


def findymail_lookup(linkedin_url: str) -> dict:
    """Call Findymail with a LinkedIn URL. Returns contact dict or empty dict."""
    if not FINDYMAIL_API_KEY:
        return {}
    try:
        resp = requests.post(
            FINDYMAIL_URL,
            headers={
                "Authorization": f"Bearer {FINDYMAIL_API_KEY}",
                "Content-Type": "application/json",
            },
            json={"linkedin_url": linkedin_url, "webhook_url": None},
            timeout=20,
        )
        if resp.status_code == 200:
            return resp.json().get("contact", {})
        elif resp.status_code == 402:
            print("  [Findymail] Out of credits")
        elif resp.status_code == 423:
            print("  [Findymail] Subscription paused")
        else:
            print(f"  [Findymail] {resp.status_code}: {resp.text[:120]}")
    except Exception as e:
        print(f"  [Findymail] Error: {e}")
    return {}


def get_lead_guest(reservation: dict) -> dict:
    """Return the main guest dict from the guestList."""
    guest_list = reservation.get("guestList", {})
    for g in guest_list.values():
        if g.get("isMainGuest"):
            return g
    # Fallback: return first guest
    return next(iter(guest_list.values()), {}) if guest_list else {}


def format_guest_section(reservation: dict, linkedin_url: str | None, enrichment: dict) -> str:
    """Format a single guest block for the report."""
    guest = get_lead_guest(reservation)
    name = f"{guest.get('guestFirstName', '')} {guest.get('guestLastName', '')}".strip() or reservation.get("guestName", "—")
    email = guest.get("guestEmail", "—")
    nationality = guest.get("guestCountry", "—")
    phone = guest.get("guestPhone") or guest.get("guestCellPhone") or "—"
    company = guest.get("companyName", "")

    check_in = reservation.get("startDate", "—")
    check_out = reservation.get("endDate", "—")

    # Rooms from the lead guest's room list (deduplicated by type)
    rooms_raw = guest.get("rooms", [])
    seen_types = []
    for r in rooms_raw:
        t = r.get("roomTypeName", "")
        if t and t not in seen_types:
            seen_types.append(t)
    rooms = ", ".join(seen_types) or "—"

    adults = reservation.get("adults", "—")
    children = int(reservation.get("children", 0))
    guests_str = f"{adults} adults" + (f", {children} children" if children else "")

    # Findymail fields
    verified_email = enrichment.get("email", "")
    domain = enrichment.get("domain", "")

    lines = [
        f"## {name}",
        f"**Check-in:** {check_in}  |  **Check-out:** {check_out}",
        f"**Room:** {rooms}  |  **Guests:** {guests_str}",
        f"**Nationality:** {nationality}  |  **Phone:** {phone}",
        f"**Email (Cloudbeds):** {email}",
    ]
    if company:
        lines.append(f"**Company (Cloudbeds):** {company}")

    if linkedin_url:
        lines.append(f"**LinkedIn:** {linkedin_url}")
    else:
        lines.append("**LinkedIn:** _Not found_")

    if enrichment:
        if verified_email:
            lines.append(f"**Verified email:** {verified_email}")
        if domain:
            lines.append(f"**Company domain:** {domain}")
        enrich_name = enrichment.get("name", "")
        if enrich_name and enrich_name.lower() != name.lower():
            lines.append(f"**Name (Findymail):** {enrich_name}")
    elif linkedin_url:
        lines.append("_Findymail returned no data for this LinkedIn profile._")
    else:
        lines.append("_No LinkedIn profile found — skipped Findymail lookup._")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Guests of the Week briefing report")
    parser.add_argument(
        "--week",
        help="ISO date of any day in target week (default: next week)",
        type=date.fromisoformat,
    )
    args = parser.parse_args()

    start, end = get_week_range(args.week)
    print(f"Fetching guests arriving {start} – {end}...\n")

    if not FINDYMAIL_API_KEY:
        print("Warning: FINDYMAIL_API_KEY not set — skipping Findymail lookup.\n")

    api = CloudbedsAPI()
    reservations = get_arriving_guests(api, start, end)

    if not reservations:
        print("No arrivals found for this week.")
        return

    sections = []
    for res in reservations:
        guest = get_lead_guest(res)
        email = guest.get("guestEmail", "")
        name = f"{guest.get('guestFirstName', '')} {guest.get('guestLastName', '')}".strip() or res.get("guestName", "")

        print(f"Processing: {name} <{email}>")
        linkedin_url = find_linkedin_url(name, email)
        print(f"  LinkedIn: {linkedin_url or 'not found'}")

        enrichment = {}
        if linkedin_url and FINDYMAIL_API_KEY:
            enrichment = findymail_lookup(linkedin_url)
            print(f"  Findymail: {enrichment.get('email', 'no data')}")

        sections.append(format_guest_section(res, linkedin_url, enrichment))

    header = (
        f"# Guests of the Week: {start.strftime('%-d %B')} – {end.strftime('%-d %B %Y')}\n"
        f"_{len(reservations)} arrival(s)_\n"
        f"{'=' * 60}"
    )
    print("\n" + header)
    print("\n\n---\n\n".join(sections))
    print(f"\n{'=' * 60}")
    print("End of report.")


if __name__ == "__main__":
    main()
