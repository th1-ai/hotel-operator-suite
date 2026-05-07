"""
CRM Lead Pipeline — catch-all lead tracker.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Tracks every inquiry from first contact through booking and post-stay.
Data stored in a Google Sheet (set CRM_PIPELINE_SHEET_TITLE for the title; the
ID is stored in SHEET_ID_LEADS after `setup`).

Subcommands:
    setup           One-time: create the Google Sheet
    add-lead        Add a new lead (dedup by email + overlapping dates)
    get-lead        Look up a lead by email or Lead ID
    update-status   Change lead status
    check-stale     Find leads needing follow-up
    check-bookings  Match active leads against Cloudbeds reservations
    check-lifecycle Advance post-booking stages
    summary         Output funnel metrics

Usage:
    .venv/bin/python3 tools/crm_pipeline.py setup
    .venv/bin/python3 tools/crm_pipeline.py add-lead --name "Sarah Chen" --email sarah@example.com --source bookings-inbox --dates "2026-07-10 to 2026-07-15" --guests "2A 1C" --room "Sea-View King" --value 1250
    .venv/bin/python3 tools/crm_pipeline.py get-lead --email sarah@example.com
    .venv/bin/python3 tools/crm_pipeline.py update-status --email sarah@example.com --status REPLIED
    .venv/bin/python3 tools/crm_pipeline.py check-stale --format json
    .venv/bin/python3 tools/crm_pipeline.py check-bookings
    .venv/bin/python3 tools/crm_pipeline.py check-lifecycle
    .venv/bin/python3 tools/crm_pipeline.py summary --format json
"""

import os
import sys
import json
import argparse
import re
import requests
from datetime import datetime, date, timedelta

sys.path.insert(0, os.path.dirname(__file__))

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

GWS_CONFIG_DIR = os.path.expanduser("~/.config/gws")
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"

PROPERTY_ID = os.getenv("PMS_PROPERTY_ID")
if not PROPERTY_ID:
    raise SystemExit("Set PMS_PROPERTY_ID in .env")

SHEET_TITLE = os.getenv("CRM_PIPELINE_SHEET_TITLE", "Lead Pipeline")
LEAD_ID_PREFIX = os.getenv("LEAD_ID_PREFIX", "CRM")

PIPELINE_COLUMNS = [
    "Lead ID", "Created", "Guest Name", "Email", "Phone", "Source",
    "Dates Requested", "Nights", "Guests", "Room Interest", "Est. Value",
    "Status", "Last Activity", "Next Follow-up", "Follow-up Count",
    "Notes", "Cloudbeds Res ID", "Gmail Thread ID", "Closed Reason",
    "Assigned To",
]

# Column index map (0-based)
COL = {name: idx for idx, name in enumerate(PIPELINE_COLUMNS)}

VALID_STATUSES = {
    "NEW", "REPLIED", "FOLLOW_UP_DUE", "FOLLOW_UP_SENT", "NEGOTIATING",
    "BOOKED", "PRE_ARRIVAL", "CHECKED_IN", "CHECKED_OUT", "POST_STAY",
    "LOST", "STALE",
}

# Statuses that represent active (pre-booking) leads
ACTIVE_LEAD_STATUSES = {"NEW", "REPLIED", "FOLLOW_UP_DUE", "FOLLOW_UP_SENT", "NEGOTIATING"}

# Statuses eligible for stale detection
STALE_ELIGIBLE = {"REPLIED", "FOLLOW_UP_SENT"}

# Statuses eligible for booking match
BOOKING_MATCH_ELIGIBLE = {"NEW", "REPLIED", "FOLLOW_UP_DUE", "FOLLOW_UP_SENT", "NEGOTIATING"}

# Statuses eligible for lifecycle advancement
LIFECYCLE_ELIGIBLE = {"BOOKED", "PRE_ARRIVAL", "CHECKED_IN", "CHECKED_OUT"}

# ---------------------------------------------------------------------------
# Google Sheets helpers
# ---------------------------------------------------------------------------


def get_access_token():
    """Exchange the primary refresh token for a short-lived access token."""
    token_file = os.path.join(GWS_CONFIG_DIR, "primary.json")
    if not os.path.exists(token_file):
        print(f"Error: Token file not found: {token_file}", file=sys.stderr)
        sys.exit(2)
    with open(token_file) as f:
        creds = json.load(f)
    response = requests.post(TOKEN_ENDPOINT, data={
        "grant_type": "refresh_token",
        "client_id": creds["client_id"],
        "client_secret": creds["client_secret"],
        "refresh_token": creds["refresh_token"],
    })
    if response.status_code != 200:
        print(f"Token exchange failed: {response.text}", file=sys.stderr)
        sys.exit(2)
    return response.json()["access_token"]


def sheets_request(token, method, url, **kwargs):
    """Make an authenticated Sheets API request."""
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    response = requests.request(method, url, headers=headers, **kwargs)
    if not response.ok:
        print(f"Sheets API error {response.status_code}: {response.text}", file=sys.stderr)
        sys.exit(1)
    return response.json()


def get_sheet_id():
    """Get the CRM Pipeline Sheet ID from .env."""
    sheet_id = os.environ.get("SHEET_ID_LEADS") or os.environ.get("CRM_PIPELINE_SHEET_ID")
    if not sheet_id:
        print("Error: SHEET_ID_LEADS not set in .env. Run 'setup' first.", file=sys.stderr)
        sys.exit(1)
    return sheet_id


def read_pipeline(token, sheet_id):
    """Read all rows from the Pipeline tab. Returns list of rows (each row is a list of strings)."""
    url = f"{SHEETS_API}/{sheet_id}/values/Pipeline!A:T"
    result = sheets_request(token, "GET", url)
    rows = result.get("values", [])
    if not rows:
        return []
    # Skip header row
    return rows[1:]


def read_config(token, sheet_id):
    """Read config key-value pairs. Returns dict."""
    url = f"{SHEETS_API}/{sheet_id}/values/Config!A:B"
    result = sheets_request(token, "GET", url)
    rows = result.get("values", [])
    config = {}
    for row in rows[1:]:  # skip header
        if len(row) >= 2:
            config[row[0]] = row[1]
    return config


def update_config(token, sheet_id, key, value):
    """Update a config value by key."""
    url = f"{SHEETS_API}/{sheet_id}/values/Config!A:B"
    result = sheets_request(token, "GET", url)
    rows = result.get("values", [])
    for i, row in enumerate(rows):
        if len(row) >= 1 and row[0] == key:
            update_url = f"{SHEETS_API}/{sheet_id}/values/Config!B{i+1}"
            sheets_request(token, "PUT", update_url,
                           params={"valueInputOption": "USER_ENTERED"},
                           json={"values": [[value]]})
            return
    # Key not found — append
    append_url = f"{SHEETS_API}/{sheet_id}/values/Config!A:B:append"
    sheets_request(token, "POST", append_url,
                   params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
                   json={"values": [[key, value]]})


def append_row(token, sheet_id, row):
    """Append a single row to the Pipeline tab."""
    url = f"{SHEETS_API}/{sheet_id}/values/Pipeline!A:T:append"
    sheets_request(token, "POST", url,
                   params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
                   json={"values": [row]})


def update_row(token, sheet_id, row_index, row):
    """Update a row in the Pipeline tab. row_index is 0-based (relative to data, not header)."""
    # Row 1 is header, so data row 0 is sheet row 2
    sheet_row = row_index + 2
    range_ = f"Pipeline!A{sheet_row}:T{sheet_row}"
    url = f"{SHEETS_API}/{sheet_id}/values/{range_}"
    sheets_request(token, "PUT", url,
                   params={"valueInputOption": "USER_ENTERED"},
                   json={"values": [row]})


def _pad_row(row, length=20):
    """Ensure row has exactly `length` elements."""
    row = list(row)
    while len(row) < length:
        row.append("")
    return row[:length]


# ---------------------------------------------------------------------------
# Lead ID generation
# ---------------------------------------------------------------------------


def _next_lead_id(rows):
    """Generate the next <PREFIX>-NNN ID based on existing rows."""
    max_num = 0
    pattern = re.compile(rf"{re.escape(LEAD_ID_PREFIX)}-(\d+)")
    for row in rows:
        if row and row[0]:
            m = pattern.match(row[0])
            if m:
                max_num = max(max_num, int(m.group(1)))
    return f"{LEAD_ID_PREFIX}-{max_num + 1:03d}"


# ---------------------------------------------------------------------------
# Date parsing helpers
# ---------------------------------------------------------------------------


def _parse_dates(dates_str):
    """Parse 'YYYY-MM-DD to YYYY-MM-DD' into (check_in, check_out) date objects or (None, None)."""
    if not dates_str:
        return None, None
    parts = re.split(r"\s+to\s+", dates_str.strip())
    if len(parts) != 2:
        return None, None
    try:
        return date.fromisoformat(parts[0].strip()), date.fromisoformat(parts[1].strip())
    except ValueError:
        return None, None


def _dates_overlap(dates_a, dates_b):
    """Check if two date range strings overlap."""
    a_in, a_out = _parse_dates(dates_a)
    b_in, b_out = _parse_dates(dates_b)
    if not all([a_in, a_out, b_in, b_out]):
        return False
    return a_in < b_out and b_in < a_out


def _calc_nights(dates_str):
    """Calculate number of nights from date range string."""
    ci, co = _parse_dates(dates_str)
    if ci and co:
        return (co - ci).days
    return ""


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------


def cmd_setup(args):
    """Create the Lead Pipeline Google Sheet."""
    token = get_access_token()

    print(f"Creating spreadsheet '{SHEET_TITLE}'...")
    body = {
        "properties": {"title": SHEET_TITLE},
        "sheets": [
            {"properties": {"title": "Pipeline", "index": 0}},
            {"properties": {"title": "Funnel Stats", "index": 1}},
            {"properties": {"title": "Config", "index": 2}},
        ],
    }
    result = sheets_request(token, "POST", SHEETS_API, json=body)
    sheet_id = result["spreadsheetId"]
    print(f"Created: https://docs.google.com/spreadsheets/d/{sheet_id}")

    # Pipeline headers
    print("Adding Pipeline headers...")
    url = f"{SHEETS_API}/{sheet_id}/values/Pipeline!A1:T1"
    sheets_request(token, "PUT", url,
                   params={"valueInputOption": "USER_ENTERED"},
                   json={"values": [PIPELINE_COLUMNS]})

    # Config defaults
    print("Adding Config defaults...")
    config_url = f"{SHEETS_API}/{sheet_id}/values/Config!A1:B5"
    sheets_request(token, "PUT", config_url,
                   params={"valueInputOption": "USER_ENTERED"},
                   json={"values": [
                       ["Key", "Value"],
                       ["follow_up_hours", "72"],
                       ["stale_days", "14"],
                       ["max_follow_ups", "2"],
                       ["last_pipeline_check", datetime.now().strftime("%Y-%m-%d %H:%M")],
                   ]})

    # Funnel Stats formulas
    print("Adding Funnel Stats formulas...")
    now = datetime.now()
    month_start = now.replace(day=1).strftime("%Y-%m-%d")
    stats_url = f"{SHEETS_API}/{sheet_id}/values/Funnel Stats!A1:B10"
    sheets_request(token, "PUT", stats_url,
                   params={"valueInputOption": "USER_ENTERED"},
                   json={"values": [
                       ["Metric", "Value"],
                       ["Total Leads (This Month)", f'=COUNTIFS(Pipeline!B:B,">="&DATE({now.year},{now.month},1),Pipeline!B:B,"<"&DATE({now.year},{now.month + 1 if now.month < 12 else 1},1))'],
                       ["Active Leads", '=COUNTIFS(Pipeline!L:L,"<>BOOKED",Pipeline!L:L,"<>LOST",Pipeline!L:L,"<>STALE",Pipeline!L:L,"<>CHECKED_OUT",Pipeline!L:L,"<>POST_STAY",Pipeline!L:L,"<>")'],
                       ["Converted (This Month)", f'=COUNTIFS(Pipeline!L:L,"BOOKED",Pipeline!B:B,">="&DATE({now.year},{now.month},1))'],
                       ["Conversion Rate", '=IF(B2>0,B4/B2,0)'],
                       ["Follow-ups Pending", '=COUNTIF(Pipeline!L:L,"FOLLOW_UP_DUE")'],
                       ["Lost (This Month)", f'=COUNTIFS(Pipeline!L:L,"LOST",Pipeline!B:B,">="&DATE({now.year},{now.month},1))'],
                       ["Stale (This Month)", f'=COUNTIFS(Pipeline!L:L,"STALE",Pipeline!B:B,">="&DATE({now.year},{now.month},1))'],
                       ["Revenue Pipeline (EUR)", '=SUMPRODUCT((Pipeline!L:L="NEW")+(Pipeline!L:L="REPLIED")+(Pipeline!L:L="FOLLOW_UP_DUE")+(Pipeline!L:L="FOLLOW_UP_SENT")+(Pipeline!L:L="NEGOTIATING"),IFERROR(VALUE(Pipeline!K:K),0))'],
                   ]})

    print(f"\nDone. Sheet ID: {sheet_id}")
    print(f"URL: https://docs.google.com/spreadsheets/d/{sheet_id}")
    print(f"\nAdd this to your .env file:")
    print(f"SHEET_ID_LEADS={sheet_id}")

    if args.format == "json":
        print(json.dumps({"sheet_id": sheet_id, "url": f"https://docs.google.com/spreadsheets/d/{sheet_id}"}))


def cmd_add_lead(args):
    """Add a new lead to the pipeline. Dedup by email + overlapping dates."""
    token = get_access_token()
    sheet_id = get_sheet_id()
    rows = read_pipeline(token, sheet_id)
    config = read_config(token, sheet_id)

    # Dedup check
    for row in rows:
        row = _pad_row(row)
        existing_email = row[COL["Email"]].strip().lower()
        existing_status = row[COL["Status"]].strip()
        if existing_email == args.email.strip().lower() and existing_status not in ("LOST", "STALE"):
            if _dates_overlap(row[COL["Dates Requested"]], args.dates or ""):
                lead_id = row[COL["Lead ID"]]
                if args.format == "json":
                    print(json.dumps({"action": "duplicate", "lead_id": lead_id, "message": f"Lead {lead_id} already exists for {args.email} with overlapping dates"}))
                else:
                    print(f"Duplicate: Lead {lead_id} already exists for {args.email} with overlapping dates.")
                return

    # Generate ID
    lead_id = _next_lead_id(rows)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    follow_up_hours = int(config.get("follow_up_hours", 72))
    next_follow_up = (datetime.now() + timedelta(hours=follow_up_hours)).strftime("%Y-%m-%d %H:%M")
    nights = _calc_nights(args.dates) if args.dates else ""

    new_row = _pad_row([
        lead_id,                    # Lead ID
        now_str,                    # Created
        args.name or "",            # Guest Name
        args.email or "",           # Email
        args.phone or "",           # Phone
        args.source or "",          # Source
        args.dates or "",           # Dates Requested
        str(nights),                # Nights
        args.guests or "",          # Guests
        args.room or "",            # Room Interest
        str(args.value) if args.value else "",  # Est. Value
        "NEW",                      # Status
        now_str,                    # Last Activity
        next_follow_up,             # Next Follow-up
        "0",                        # Follow-up Count
        args.notes or "",           # Notes
        "",                         # Cloudbeds Res ID
        args.gmail_thread or "",    # Gmail Thread ID
        "",                         # Closed Reason
        "auto",                     # Assigned To
    ])

    append_row(token, sheet_id, new_row)

    if args.format == "json":
        print(json.dumps({"action": "created", "lead_id": lead_id, "email": args.email, "status": "NEW"}))
    else:
        print(f"Created lead {lead_id} for {args.name or args.email} (Status: NEW)")


def cmd_get_lead(args):
    """Look up a lead by email or Lead ID."""
    token = get_access_token()
    sheet_id = get_sheet_id()
    rows = read_pipeline(token, sheet_id)

    matches = []
    for row in rows:
        row = _pad_row(row)
        if args.email and row[COL["Email"]].strip().lower() == args.email.strip().lower():
            matches.append(row)
        elif args.lead_id and row[COL["Lead ID"]].strip().upper() == args.lead_id.strip().upper():
            matches.append(row)

    if not matches:
        if args.format == "json":
            print(json.dumps({"found": False, "leads": []}))
        else:
            print("No leads found.")
        sys.exit(0)

    results = []
    for row in matches:
        lead = {PIPELINE_COLUMNS[i]: row[i] for i in range(len(PIPELINE_COLUMNS))}
        results.append(lead)

    if args.format == "json":
        print(json.dumps({"found": True, "leads": results}, indent=2, ensure_ascii=False))
    else:
        for lead in results:
            print(f"\n{lead['Lead ID']} | {lead['Guest Name']} | {lead['Email']}")
            print(f"  Status:    {lead['Status']}")
            print(f"  Source:    {lead['Source']}")
            print(f"  Dates:     {lead['Dates Requested']} ({lead['Nights']} nights)")
            print(f"  Room:      {lead['Room Interest']}")
            print(f"  Value:     EUR {lead['Est. Value']}")
            print(f"  Created:   {lead['Created']}")
            print(f"  Activity:  {lead['Last Activity']}")
            print(f"  Follow-up: {lead['Next Follow-up']} (count: {lead['Follow-up Count']})")
            if lead["Cloudbeds Res ID"]:
                print(f"  Res ID:    {lead['Cloudbeds Res ID']}")
            if lead["Notes"]:
                print(f"  Notes:     {lead['Notes']}")


def cmd_update_status(args):
    """Update lead status and timestamps."""
    if args.status not in VALID_STATUSES:
        print(f"Error: Invalid status '{args.status}'. Valid: {', '.join(sorted(VALID_STATUSES))}", file=sys.stderr)
        sys.exit(1)

    token = get_access_token()
    sheet_id = get_sheet_id()
    rows = read_pipeline(token, sheet_id)
    config = read_config(token, sheet_id)

    for idx, row in enumerate(rows):
        row = _pad_row(row)
        match = False
        if args.email and row[COL["Email"]].strip().lower() == args.email.strip().lower():
            # Match most recent active lead for this email
            if row[COL["Status"]] not in ("LOST", "STALE", "POST_STAY"):
                match = True
        elif args.lead_id and row[COL["Lead ID"]].strip().upper() == args.lead_id.strip().upper():
            match = True

        if match:
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            row[COL["Status"]] = args.status
            row[COL["Last Activity"]] = now_str

            # Set next follow-up for statuses that need it
            if args.status in ("REPLIED", "FOLLOW_UP_SENT"):
                follow_up_hours = int(config.get("follow_up_hours", 72))
                row[COL["Next Follow-up"]] = (datetime.now() + timedelta(hours=follow_up_hours)).strftime("%Y-%m-%d %H:%M")
                if args.status == "FOLLOW_UP_SENT":
                    count = int(row[COL["Follow-up Count"]] or 0) + 1
                    row[COL["Follow-up Count"]] = str(count)

            # Set closed reason if provided
            if args.reason:
                row[COL["Closed Reason"]] = args.reason

            # Set Cloudbeds Res ID if provided
            if args.res_id:
                row[COL["Cloudbeds Res ID"]] = args.res_id

            update_row(token, sheet_id, idx, row)

            if args.format == "json":
                print(json.dumps({"action": "updated", "lead_id": row[COL["Lead ID"]], "status": args.status}))
            else:
                print(f"Updated {row[COL['Lead ID']]} ({row[COL['Guest Name']]}) -> {args.status}")
            return

    print("No matching lead found.", file=sys.stderr)
    sys.exit(1)


def cmd_check_stale(args):
    """Find leads needing follow-up based on elapsed time since last activity."""
    token = get_access_token()
    sheet_id = get_sheet_id()
    rows = read_pipeline(token, sheet_id)
    config = read_config(token, sheet_id)

    follow_up_hours = int(config.get("follow_up_hours", 72))
    stale_days = int(config.get("stale_days", 14))
    max_follow_ups = int(config.get("max_follow_ups", 2))
    now = datetime.now()

    stale_leads = []
    for idx, row in enumerate(rows):
        row = _pad_row(row)
        status = row[COL["Status"]].strip()
        if status not in STALE_ELIGIBLE:
            continue

        # Parse last activity
        try:
            last_activity = datetime.strptime(row[COL["Last Activity"]].strip(), "%Y-%m-%d %H:%M")
        except (ValueError, IndexError):
            continue

        hours_since = (now - last_activity).total_seconds() / 3600
        follow_up_count = int(row[COL["Follow-up Count"]] or 0)

        if hours_since >= follow_up_hours:
            if follow_up_count >= max_follow_ups and (now - last_activity).days >= stale_days:
                # Mark as STALE
                new_status = "STALE"
            elif follow_up_count < max_follow_ups:
                # Mark as FOLLOW_UP_DUE
                new_status = "FOLLOW_UP_DUE"
            else:
                continue

            row[COL["Status"]] = new_status
            row[COL["Last Activity"]] = now.strftime("%Y-%m-%d %H:%M")

            if not args.dry_run:
                update_row(token, sheet_id, idx, row)

            stale_leads.append({
                "lead_id": row[COL["Lead ID"]],
                "guest_name": row[COL["Guest Name"]],
                "email": row[COL["Email"]],
                "previous_status": status,
                "new_status": new_status,
                "hours_since_activity": round(hours_since, 1),
                "follow_up_count": follow_up_count,
                "dates_requested": row[COL["Dates Requested"]],
                "gmail_thread_id": row[COL["Gmail Thread ID"]],
            })

    # Update last check timestamp
    if not args.dry_run:
        update_config(token, sheet_id, "last_pipeline_check", now.strftime("%Y-%m-%d %H:%M"))

    if args.format == "json":
        print(json.dumps({"stale_leads": stale_leads, "count": len(stale_leads)}, indent=2))
    else:
        if not stale_leads:
            print("No stale leads found.")
        else:
            prefix = "[DRY RUN] " if args.dry_run else ""
            print(f"{prefix}{len(stale_leads)} lead(s) need attention:\n")
            for lead in stale_leads:
                print(f"  {lead['lead_id']} | {lead['guest_name']} ({lead['email']})")
                print(f"    {lead['previous_status']} -> {lead['new_status']} ({lead['hours_since_activity']}h since last activity)")
                print(f"    Dates: {lead['dates_requested']} | Follow-ups sent: {lead['follow_up_count']}")
                print()


def cmd_check_bookings(args):
    """Match active leads against Cloudbeds reservations."""
    from lookup_guest import lookup_guest

    token = get_access_token()
    sheet_id = get_sheet_id()
    rows = read_pipeline(token, sheet_id)

    converted = []
    for idx, row in enumerate(rows):
        row = _pad_row(row)
        status = row[COL["Status"]].strip()
        email = row[COL["Email"]].strip()

        if status not in BOOKING_MATCH_ELIGIBLE or not email:
            continue

        try:
            result = lookup_guest(email)
        except Exception as e:
            print(f"Warning: Cloudbeds lookup failed for {email}: {e}", file=sys.stderr)
            continue

        if result["status"] in ("future", "current"):
            # Found a booking — convert the lead
            res = result["reservations"][0] if result["reservations"] else {}
            res_id = str(res.get("reservation_id", ""))

            row[COL["Status"]] = "BOOKED"
            row[COL["Last Activity"]] = datetime.now().strftime("%Y-%m-%d %H:%M")
            row[COL["Cloudbeds Res ID"]] = res_id

            if not args.dry_run:
                update_row(token, sheet_id, idx, row)

            converted.append({
                "lead_id": row[COL["Lead ID"]],
                "guest_name": row[COL["Guest Name"]],
                "email": email,
                "reservation_id": res_id,
                "check_in": res.get("check_in", ""),
                "check_out": res.get("check_out", ""),
            })

    if args.format == "json":
        print(json.dumps({"converted": converted, "count": len(converted)}, indent=2))
    else:
        if not converted:
            print("No new bookings matched to pipeline leads.")
        else:
            prefix = "[DRY RUN] " if args.dry_run else ""
            print(f"{prefix}{len(converted)} lead(s) converted to BOOKED:\n")
            for c in converted:
                print(f"  {c['lead_id']} | {c['guest_name']} -> Res {c['reservation_id']} ({c['check_in']} to {c['check_out']})")


def cmd_check_lifecycle(args):
    """Advance post-booking stages based on Cloudbeds status and dates."""
    from cloudbeds_api import CloudbedsAPI

    token = get_access_token()
    sheet_id = get_sheet_id()
    rows = read_pipeline(token, sheet_id)
    api = CloudbedsAPI()
    today = date.today()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    transitions = []
    for idx, row in enumerate(rows):
        row = _pad_row(row)
        status = row[COL["Status"]].strip()
        res_id = row[COL["Cloudbeds Res ID"]].strip()

        if status not in LIFECYCLE_ELIGIBLE or not res_id:
            continue

        # Get reservation from Cloudbeds
        try:
            res_resp = api.get_reservation(PROPERTY_ID, res_id)
            res_data = res_resp.get("data", {})
        except Exception as e:
            print(f"Warning: Cloudbeds lookup failed for res {res_id}: {e}", file=sys.stderr)
            continue

        cb_status = (res_data.get("status") or "").lower()
        check_in_str = res_data.get("startDate") or res_data.get("checkInDate") or ""
        check_out_str = res_data.get("endDate") or res_data.get("checkOutDate") or ""

        try:
            ci = date.fromisoformat(check_in_str[:10])
            co = date.fromisoformat(check_out_str[:10])
        except ValueError:
            continue

        new_status = None

        if status == "BOOKED" and (ci - today).days <= 21:
            new_status = "PRE_ARRIVAL"
        if status in ("BOOKED", "PRE_ARRIVAL") and cb_status == "checked_in":
            new_status = "CHECKED_IN"
        if status in ("CHECKED_IN",) and cb_status == "checked_out":
            new_status = "CHECKED_OUT"
        if status == "CHECKED_OUT" and (today - co).days >= 7:
            new_status = "POST_STAY"

        if new_status and new_status != status:
            old_status = status
            row[COL["Status"]] = new_status
            row[COL["Last Activity"]] = now_str

            if not args.dry_run:
                update_row(token, sheet_id, idx, row)

            transitions.append({
                "lead_id": row[COL["Lead ID"]],
                "guest_name": row[COL["Guest Name"]],
                "old_status": old_status,
                "new_status": new_status,
                "reservation_id": res_id,
            })

    if args.format == "json":
        print(json.dumps({"transitions": transitions, "count": len(transitions)}, indent=2))
    else:
        if not transitions:
            print("No lifecycle transitions needed.")
        else:
            prefix = "[DRY RUN] " if args.dry_run else ""
            print(f"{prefix}{len(transitions)} lifecycle transition(s):\n")
            for t in transitions:
                print(f"  {t['lead_id']} | {t['guest_name']}: {t['old_status']} -> {t['new_status']} (Res {t['reservation_id']})")


def cmd_summary(args):
    """Output funnel metrics for the morning briefing."""
    token = get_access_token()
    sheet_id = get_sheet_id()
    rows = read_pipeline(token, sheet_id)

    now = datetime.now()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    # Count by status
    status_counts = {}
    total_this_month = 0
    booked_this_month = 0
    lost_this_month = 0
    stale_this_month = 0
    pipeline_value = 0
    follow_ups_due = []
    recent_conversions = []
    recent_losses = []

    for row in rows:
        row = _pad_row(row)
        status = row[COL["Status"]].strip()
        if not status:
            continue

        status_counts[status] = status_counts.get(status, 0) + 1

        # Parse created date
        try:
            created = datetime.strptime(row[COL["Created"]].strip(), "%Y-%m-%d %H:%M")
        except (ValueError, IndexError):
            created = None

        if created and created >= month_start:
            total_this_month += 1
            if status == "BOOKED":
                booked_this_month += 1
            elif status == "LOST":
                lost_this_month += 1
            elif status == "STALE":
                stale_this_month += 1

        # Pipeline value (active leads only)
        if status in ACTIVE_LEAD_STATUSES:
            try:
                pipeline_value += float(row[COL["Est. Value"]] or 0)
            except ValueError:
                pass

        # Follow-ups due
        if status == "FOLLOW_UP_DUE":
            follow_ups_due.append({
                "lead_id": row[COL["Lead ID"]],
                "guest_name": row[COL["Guest Name"]],
                "email": row[COL["Email"]],
                "dates": row[COL["Dates Requested"]],
                "follow_up_count": row[COL["Follow-up Count"]],
            })

        # Recent conversions (last 7 days)
        if status == "BOOKED":
            try:
                last_activity = datetime.strptime(row[COL["Last Activity"]].strip(), "%Y-%m-%d %H:%M")
                if (now - last_activity).days <= 7:
                    recent_conversions.append({
                        "lead_id": row[COL["Lead ID"]],
                        "guest_name": row[COL["Guest Name"]],
                        "value": row[COL["Est. Value"]],
                    })
            except (ValueError, IndexError):
                pass

        # Recent losses (last 7 days)
        if status in ("LOST", "STALE"):
            try:
                last_activity = datetime.strptime(row[COL["Last Activity"]].strip(), "%Y-%m-%d %H:%M")
                if (now - last_activity).days <= 7:
                    recent_losses.append({
                        "lead_id": row[COL["Lead ID"]],
                        "guest_name": row[COL["Guest Name"]],
                        "reason": row[COL["Closed Reason"]],
                    })
            except (ValueError, IndexError):
                pass

    conversion_rate = (booked_this_month / total_this_month * 100) if total_this_month > 0 else 0
    active_count = sum(status_counts.get(s, 0) for s in ACTIVE_LEAD_STATUSES)

    summary = {
        "total_leads_this_month": total_this_month,
        "active_leads": active_count,
        "booked_this_month": booked_this_month,
        "conversion_rate_pct": round(conversion_rate, 1),
        "lost_this_month": lost_this_month,
        "stale_this_month": stale_this_month,
        "pipeline_value_eur": pipeline_value,
        "follow_ups_due": follow_ups_due,
        "recent_conversions": recent_conversions,
        "recent_losses": recent_losses,
        "status_breakdown": status_counts,
    }

    if args.format == "json":
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print("=== Lead Pipeline Summary ===\n")
        print(f"Active leads:        {active_count}")
        print(f"Pipeline value:      EUR {pipeline_value:,.0f}")
        print(f"Leads this month:    {total_this_month}")
        print(f"Booked this month:   {booked_this_month}")
        print(f"Conversion rate:     {conversion_rate:.0f}%")
        print(f"Lost/Stale:          {lost_this_month + stale_this_month}")

        if follow_ups_due:
            print(f"\nFollow-ups due ({len(follow_ups_due)}):")
            for f in follow_ups_due:
                print(f"  {f['lead_id']} | {f['guest_name']} ({f['email']}) | Dates: {f['dates']} | Sent: {f['follow_up_count']}")

        if recent_conversions:
            print(f"\nRecent conversions ({len(recent_conversions)}):")
            for c in recent_conversions:
                print(f"  {c['lead_id']} | {c['guest_name']} | EUR {c['value']}")

        if recent_losses:
            print(f"\nRecent losses ({len(recent_losses)}):")
            for l in recent_losses:
                print(f"  {l['lead_id']} | {l['guest_name']} | {l['reason'] or 'No reason'}")

        if status_counts:
            print(f"\nBy status: {', '.join(f'{k}: {v}' for k, v in sorted(status_counts.items()))}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(
        description="Lead Pipeline CRM",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Shared --format flag for all subcommands
    fmt = argparse.ArgumentParser(add_help=False)
    fmt.add_argument("--format", choices=["text", "json"], default="text",
                     help="Output format (default: text)")

    # setup
    subparsers.add_parser("setup", parents=[fmt], help="Create the Google Sheet (run once)")

    # add-lead
    add_p = subparsers.add_parser("add-lead", parents=[fmt], help="Add a new lead")
    add_p.add_argument("--name", help="Guest name")
    add_p.add_argument("--email", required=True, help="Guest email")
    add_p.add_argument("--phone", help="Guest phone")
    add_p.add_argument("--source", help="Lead source (e.g. bookings-inbox, booking.com)")
    add_p.add_argument("--dates", help="Date range 'YYYY-MM-DD to YYYY-MM-DD'")
    add_p.add_argument("--guests", help="Guest count (e.g. '2A 1C')")
    add_p.add_argument("--room", help="Room interest (e.g. 'Sea-View King', 'Whole Villa')")
    add_p.add_argument("--value", type=float, help="Estimated booking value in EUR")
    add_p.add_argument("--gmail-thread", help="Gmail Thread ID for conversation linking")
    add_p.add_argument("--notes", help="Free text notes")

    # get-lead
    get_p = subparsers.add_parser("get-lead", parents=[fmt], help="Look up a lead")
    get_group = get_p.add_mutually_exclusive_group(required=True)
    get_group.add_argument("--email", help="Guest email")
    get_group.add_argument("--lead-id", help="Lead ID (e.g. CRM-001)")

    # update-status
    upd_p = subparsers.add_parser("update-status", parents=[fmt], help="Update lead status")
    upd_group = upd_p.add_mutually_exclusive_group(required=True)
    upd_group.add_argument("--email", help="Guest email")
    upd_group.add_argument("--lead-id", help="Lead ID")
    upd_p.add_argument("--status", required=True, help=f"New status: {', '.join(sorted(VALID_STATUSES))}")
    upd_p.add_argument("--reason", help="Closed reason (for LOST/STALE)")
    upd_p.add_argument("--res-id", help="Cloudbeds Reservation ID (for BOOKED)")

    # check-stale
    stale_p = subparsers.add_parser("check-stale", parents=[fmt], help="Find leads needing follow-up")
    stale_p.add_argument("--dry-run", action="store_true", help="Don't update, just report")

    # check-bookings
    book_p = subparsers.add_parser("check-bookings", parents=[fmt], help="Match leads against Cloudbeds")
    book_p.add_argument("--dry-run", action="store_true", help="Don't update, just report")

    # check-lifecycle
    life_p = subparsers.add_parser("check-lifecycle", parents=[fmt], help="Advance post-booking stages")
    life_p.add_argument("--dry-run", action="store_true", help="Don't update, just report")

    # summary
    subparsers.add_parser("summary", parents=[fmt], help="Output funnel metrics")

    args = parser.parse_args()

    commands = {
        "setup": cmd_setup,
        "add-lead": cmd_add_lead,
        "get-lead": cmd_get_lead,
        "update-status": cmd_update_status,
        "check-stale": cmd_check_stale,
        "check-bookings": cmd_check_bookings,
        "check-lifecycle": cmd_check_lifecycle,
        "summary": cmd_summary,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()
