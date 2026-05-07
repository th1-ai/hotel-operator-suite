"""
F&B Shopping List Generator

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Run before each shop trip. Pulls Cloudbeds guest counts, reads current stock
from the Google Sheet, and calculates exactly what to buy.

Shopping windows (auto-detected by weekday):
  Monday    → covers 4 days (Mon–Thu)
  Thursday  → covers 4 days (Thu–Sun)
  Friday    → covers 4 days (Fri–Mon)
  Other     → 4 days (default)

Usage:
    python tools/fb_shopping_list.py                         # auto window, writes to sheet
    python tools/fb_shopping_list.py --dry-run               # print only, no sheet write
    python tools/fb_shopping_list.py --days 5                # override days to cover
    python tools/fb_shopping_list.py --log "Raspberries" "ran-out" "Ran out on day 3"
"""

import os
import sys
import json
import argparse
import subprocess
from datetime import date, timedelta
from math import ceil

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(TOOLS_DIR)
PYTHON = os.path.join(PROJECT_DIR, ".venv", "bin", "python3")
GWS_SCRIPT = os.path.join(TOOLS_DIR, "gws_account.py")

sys.path.insert(0, TOOLS_DIR)
from cloudbeds_api import CloudbedsAPI

PROPERTY_ID = os.getenv("PMS_PROPERTY_ID")
if not PROPERTY_ID:
    raise SystemExit("Set PMS_PROPERTY_ID in .env")
BUFFER = 1.10  # 10% safety buffer on per-guest calculations

# Suite room type — adds a flower bouquet per check-in within the window.
# Set PMS_ROOM_TYPE_ID_SUITE in your .env if you want this behaviour, otherwise
# leave it unset and the suite-extras logic is skipped.
SUITE_ROOM_TYPE_ID = os.getenv("PMS_ROOM_TYPE_ID_SUITE", "")

# Days to cover by weekday (0=Mon, 4=Fri)
# Shop days: Monday + Friday. Must last until day after next shop.
SHOP_WINDOWS = {0: 5, 4: 5}
DEFAULT_DAYS = 5


# ── Google Sheets helpers ─────────────────────────────────────────────────────

def get_sheet_id():
    sheet_id = os.getenv("SHEET_ID_INVENTORY", "")
    if not sheet_id:
        print("Error: SHEET_ID_INVENTORY not set in .env. Run fb_setup_sheet.py first.")
        sys.exit(1)
    return sheet_id


def run_gws(gws_args, capture=True):
    cmd = [PYTHON, GWS_SCRIPT, "primary", "--"] + gws_args
    result = subprocess.run(cmd, capture_output=capture, text=True)
    if result.returncode != 0:
        print(f"GWS error: {result.stderr}", file=sys.stderr)
        return None
    return result.stdout.strip() if capture else None


def sheet_get(sheet_id, range_):
    params = json.dumps({"spreadsheetId": sheet_id, "range": range_})
    output = run_gws(["gws", "sheets", "spreadsheets", "values", "get", "--params", params])
    if not output:
        return []
    data = json.loads(output)
    return data.get("values", [])


def sheet_append(sheet_id, range_, rows):
    params = json.dumps({
        "spreadsheetId": sheet_id,
        "range": range_,
        "valueInputOption": "USER_ENTERED",
    })
    body = json.dumps({"values": rows})
    run_gws([
        "gws", "sheets", "spreadsheets", "values", "append",
        "--params", params,
        "--json", body,
    ])


def sheet_clear(sheet_id, range_):
    params = json.dumps({"spreadsheetId": sheet_id, "range": range_})
    run_gws(["gws", "sheets", "spreadsheets", "values", "clear", "--params", params])


# ── Data fetching ─────────────────────────────────────────────────────────────

def get_inventory(sheet_id):
    """Read Inventory tab. Returns list of item dicts."""
    rows = sheet_get(sheet_id, "Inventory!A2:H200")
    items = []
    for row in rows:
        if not row or not row[0]:
            continue
        items.append({
            "name":           row[0] if len(row) > 0 else "",
            "category":       row[1] if len(row) > 1 else "",
            "unit":           row[2] if len(row) > 2 else "",
            "model":          row[3] if len(row) > 3 else "",
            "guests_per_unit": float(row[4]) if len(row) > 4 and str(row[4]).strip() else 0,
            "par_min":        float(row[5]) if len(row) > 5 and str(row[5]).strip() else 0,
            "par_target":     float(row[6]) if len(row) > 6 and str(row[6]).strip() else 0,
            "notes":          row[7] if len(row) > 7 else "",
        })
    return items


def get_stock_check(sheet_id):
    """Read Stock Check tab (dropdown-based). Returns dict of item_name -> quantity."""
    rows = sheet_get(sheet_id, "Stock Check!A4:D200")
    stock = {}
    for row in rows:
        # Columns: Item | Level (dropdown) | Guide | Computed Qty (formula)
        if len(row) >= 4 and row[0]:
            val = str(row[3]).strip()
            if val == "":
                continue
            try:
                stock[row[0]] = float(val)
            except (ValueError, TypeError):
                pass
    return stock


def get_stock(sheet_id):
    """Read stock levels. Prefers Stock Check tab (dropdowns), falls back to Stock tab."""
    # Try Stock Check tab first (mobile-friendly dropdown interface)
    try:
        check = get_stock_check(sheet_id)
        if check:
            return check
    except Exception:
        pass  # Tab might not exist yet

    # Fall back to manual Stock tab entries
    rows = sheet_get(sheet_id, "Stock!A2:D2000")
    stock = {}
    for row in rows:
        # Columns: Date | Item | Quantity | Checked By
        if len(row) >= 3 and row[1] and str(row[2]).strip():
            try:
                stock[row[1]] = float(row[2])
            except ValueError:
                pass
    return stock  # later rows overwrite earlier ones (latest entry wins)


def get_guest_counts(start_date, end_date):
    """Pull guest counts per day from Cloudbeds for the given window."""
    counts = {}
    d = start_date
    while d <= end_date:
        counts[str(d)] = 0
        d += timedelta(days=1)

    try:
        api = CloudbedsAPI()
        result = api.get_reservations(
            PROPERTY_ID,
            dateFrom=str(start_date),
            dateTo=str(end_date),
            status="confirmed,in_house",
            pageSize=100,
        )
    except Exception as e:
        print(f"Warning: Cloudbeds API error ({e}). Using 0 guests — override with --days.", file=sys.stderr)
        return counts

    for res in result.get("data", []):
        try:
            checkin = date.fromisoformat(res.get("startDate", ""))
            checkout = date.fromisoformat(res.get("endDate", ""))
            guests = int(res.get("adults", 0)) + int(res.get("children", 0))
        except (ValueError, TypeError):
            continue

        d = max(checkin, start_date)
        while d < checkout and d <= end_date:
            counts[str(d)] = counts.get(str(d), 0) + guests
            d += timedelta(days=1)

    return counts


def get_suite_checkins(start_date, end_date):
    """Return suite check-ins within the window, if PMS_ROOM_TYPE_ID_SUITE is set.

    Each entry: {"guest": str, "checkin": str, "reservation_id": str}.
    """
    checkins = []
    if not SUITE_ROOM_TYPE_ID:
        return checkins
    try:
        api = CloudbedsAPI()
        result = api.get_reservations(
            PROPERTY_ID,
            checkInFrom=str(start_date),
            checkInTo=str(end_date),
            status="confirmed,in_house",
            pageSize=100,
        )
    except Exception as e:
        print(f"Warning: Cloudbeds API error checking suite ({e}).", file=sys.stderr)
        return checkins

    for res in result.get("data", []):
        try:
            checkin = date.fromisoformat(res.get("startDate", ""))
        except (ValueError, TypeError):
            continue
        if not (start_date <= checkin <= end_date):
            continue
        rid = res.get("reservationID")
        if not rid:
            continue
        try:
            detail = api.get_reservation(rid, PROPERTY_ID).get("data", {})
        except Exception:
            continue
        for assigned in detail.get("assigned", []) or []:
            rooms = assigned.get("rooms") or [assigned]
            for r in rooms:
                if str(r.get("roomTypeID") or "") == SUITE_ROOM_TYPE_ID:
                    checkins.append({
                        "guest": detail.get("guestName") or res.get("guestName") or "",
                        "checkin": str(checkin),
                        "reservation_id": rid,
                    })
                    break
            else:
                continue
            break
    return checkins


# ── Calculation ───────────────────────────────────────────────────────────────

def calculate(inventory, stock, guest_counts):
    """Return (shopping_list, total_guest_days)."""
    total_guest_days = sum(guest_counts.values())

    shopping = []
    for item in inventory:
        name = item["name"]
        on_hand = stock.get(name, 0)
        model = item["model"]

        if model == "per-guest":
            gpu = item["guests_per_unit"]
            if gpu <= 0:
                continue
            needed = ceil(total_guest_days / gpu * BUFFER)
            to_buy = ceil(max(0, needed - on_hand))

        elif model == "par-level":
            if on_hand < item["par_min"]:
                to_buy = ceil(item["par_target"] - on_hand)
            else:
                to_buy = 0

        else:
            continue

        if to_buy > 0:
            shopping.append({
                "item":     name,
                "category": item["category"],
                "unit":     item["unit"],
                "on_hand":  on_hand,
                "to_buy":   to_buy,
                "notes":    item["notes"],
            })

    return shopping, total_guest_days


# ── Output ────────────────────────────────────────────────────────────────────

def print_shopping_list(shopping, total_guests, start_date, end_date):
    print(f"\nShopping list — {date.today().isoformat()}")
    print(f"Covers {start_date} → {end_date}  ({total_guests} guest-nights)\n")

    by_cat = {}
    for item in shopping:
        by_cat.setdefault(item["category"], []).append(item)

    for cat in sorted(by_cat):
        print(f"  {cat.upper()}")
        for item in by_cat[cat]:
            line = f"    {item['item']}: buy {int(item['to_buy'])} {item['unit']}  (on hand: {int(item['on_hand'])})"
            print(line)
            if item["notes"]:
                print(f"      → {item['notes']}")
    print()


def write_to_sheet(sheet_id, shopping, total_guests, start_date, end_date):
    """Clear Shopping List tab and write fresh results."""
    sheet_clear(sheet_id, "Shopping List!A2:H2000")

    today = date.today().isoformat()
    period = f"{start_date} → {end_date}"

    rows = []
    for item in shopping:
        rows.append([
            today,
            period,
            total_guests,
            item["item"],
            item["category"],
            item["unit"],
            int(item["on_hand"]),
            int(item["to_buy"]),
        ])

    if rows:
        sheet_append(sheet_id, "Shopping List!A2", rows)

    print(f"Shopping list written to sheet ({len(rows)} items).")


# ── Calibration log ───────────────────────────────────────────────────────────

def log_event(sheet_id, item_name, event_type, notes):
    """Append a calibration event to the Rate Log tab."""
    today = date.today().isoformat()
    sheet_append(sheet_id, "Rate Log!A:E", [[today, item_name, event_type, notes, ""]])
    print(f"Logged: [{event_type}] {item_name} — {notes}")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Generate F&B shopping list")
    parser.add_argument("--days", type=int,
                        help="Days to cover (overrides auto-detection)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print shopping list without writing to sheet")
    parser.add_argument("--log", nargs=3, metavar=("ITEM", "EVENT", "NOTES"),
                        help="Log a calibration event: --log 'item' 'ran-out|over-stocked' 'notes'")
    args = parser.parse_args()

    from dotenv import load_dotenv
    load_dotenv(os.path.join(PROJECT_DIR, ".env"))

    sheet_id = get_sheet_id()

    # Calibration log mode
    if args.log:
        log_event(sheet_id, args.log[0], args.log[1], args.log[2])
        return

    # Determine shopping window
    today = date.today()
    days_to_cover = args.days or SHOP_WINDOWS.get(today.weekday(), DEFAULT_DAYS)
    start_date = today + timedelta(days=1)
    end_date = today + timedelta(days=days_to_cover)

    print(f"Fetching inventory from sheet...")
    inventory = get_inventory(sheet_id)
    if not inventory:
        print("Error: Inventory tab is empty. Run fb_setup_sheet.py first.")
        sys.exit(1)

    print(f"Fetching stock levels from sheet...")
    stock = get_stock(sheet_id)

    print(f"Fetching guest counts from Cloudbeds ({start_date} → {end_date})...")
    guest_counts = get_guest_counts(start_date, end_date)

    shopping, total_guests = calculate(inventory, stock, guest_counts)

    if SUITE_ROOM_TYPE_ID:
        print(f"Checking for suite check-ins in window...")
        suite_checkins = get_suite_checkins(start_date, end_date)
        if suite_checkins:
            notes = "; ".join(f"{c['guest']} {c['checkin']}" for c in suite_checkins)
            shopping.append({
                "item":     "Flowers (bouquet)",
                "category": "Flowers",
                "unit":     "bouquet",
                "on_hand":  0,
                "to_buy":   len(suite_checkins),
                "notes":    f"Suite check-in: {notes}",
            })
            print(f"  → {len(suite_checkins)} suite check-in(s): {notes}")

    if not shopping:
        print("Nothing to buy — all stock levels are good.")
        return

    print_shopping_list(shopping, total_guests, start_date, end_date)

    if args.dry_run:
        print("[dry-run] Not writing to sheet.")
    else:
        write_to_sheet(sheet_id, shopping, total_guests, start_date, end_date)


if __name__ == "__main__":
    main()
