"""
F&B Stock Check Tab Setup

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Adds a mobile-friendly "Stock Check" tab to the existing F&B Inventory sheet.
Staff tap a dropdown (None / Low / OK / Plenty) for each item to record stock levels.
A hidden formula column converts selections to quantities for the shopping list tool.

Usage:
    .venv/bin/python3 tools/fb_stock_check_setup.py
    .venv/bin/python3 tools/fb_stock_check_setup.py --refresh   # rebuild tab if it exists
"""

import os
import sys
import json
import argparse
import requests
from math import ceil, floor

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(TOOLS_DIR)

sys.path.insert(0, TOOLS_DIR)
from fb_setup_sheet import INVENTORY_DATA

GWS_CONFIG_DIR = os.path.expanduser("~/.config/gws")
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"

CATEGORY_LABELS = {
    "breakfast": "BREAKFAST",
    "drinks-fridge": "FRIDGE DRINKS",
    "cocktails": "COCKTAILS & APERO",
}

# Number of header rows before data starts (title, checked-by, spacer)
HEADER_ROWS = 3


def get_access_token():
    token_file = os.path.join(GWS_CONFIG_DIR, "primary.json")
    with open(token_file) as f:
        creds = json.load(f)
    resp = requests.post(TOKEN_ENDPOINT, data={
        "grant_type": "refresh_token",
        "client_id": creds["client_id"],
        "client_secret": creds["client_secret"],
        "refresh_token": creds["refresh_token"],
    })
    if resp.status_code != 200:
        print(f"Token error: {resp.text}", file=sys.stderr)
        sys.exit(1)
    return resp.json()["access_token"]


def sheets_request(token, method, url, **kwargs):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    resp = requests.request(method, url, headers=headers, **kwargs)
    if not resp.ok:
        print(f"Sheets API error {resp.status_code}: {resp.text}", file=sys.stderr)
        sys.exit(1)
    return resp.json()


def fmt_val(val):
    """Format a midpoint value for use in a formula."""
    if val == int(val):
        return str(int(val))
    return str(round(val, 1))


def compute_ranges(model, gpu, par_min, par_target):
    """Compute Low/OK/Plenty range descriptions and midpoint values.

    Returns (low_desc, low_mid, ok_desc, ok_mid, plenty_desc, plenty_mid).
    Ranges are calibrated for ~6 guests over 4 days (24 guest-days).
    """
    if model == "per-guest" and gpu > 0:
        typical = 24 / gpu

        if typical <= 1.5:
            # Pack/box items with low consumption (1 pack per ~25 guest-days)
            return ("Almost out", 0.3, "1", 1, "2+", 2)
        elif typical <= 3:
            return ("0-1", 0.5, "2-3", 2, "4+", 5)
        elif typical <= 6:
            return ("1-2", 1, "3-5", 4, "6+", 7)
        elif typical <= 12:
            return ("1-4", 2, "5-10", 7, "12+", 15)
        else:
            # High-volume countable items (eggs, yogurt)
            t3 = max(1, round(typical / 3))
            t23 = round(typical * 2 / 3)
            return (
                f"1-{t3}", round(t3 * 0.6),
                f"{t3 + 1}-{t23}", round((t3 + t23) / 2),
                f"{t23 + 1}+", round(typical),
            )

    elif model == "par-level":
        pm = int(par_min) if par_min else 1
        pt = int(par_target) if par_target else max(pm + 1, 2)

        if pt <= 2:
            return ("None", 0, "1", 1, "2+", pt)
        else:
            return ("None", 0, f"1-{pm}", pm, f"{pm + 1}+", pt)

    return ("None", 0, "Some", 1, "Plenty", 2)


def build_tab_data():
    """Build row data, tracking item and category row positions."""
    rows = []
    item_rows = []       # 0-indexed row positions of item rows (for validation)
    category_rows = []   # 0-indexed row positions of category headers (for formatting)
    current_category = None
    row_idx = HEADER_ROWS  # first data row after headers

    for inv_row in INVENTORY_DATA:
        name = inv_row[0]
        category = inv_row[1]
        model = inv_row[3]
        gpu = float(inv_row[4]) if inv_row[4] != "" else 0
        par_min = float(inv_row[5]) if inv_row[5] != "" else 0
        par_target = float(inv_row[6]) if inv_row[6] != "" else 0

        # Insert category header row when category changes
        if category != current_category:
            current_category = category
            label = CATEGORY_LABELS.get(category, category.upper())
            rows.append([label, "", "", ""])
            category_rows.append(row_idx)
            row_idx += 1

        low_desc, low_mid, ok_desc, ok_mid, plenty_desc, plenty_mid = compute_ranges(
            model, gpu, par_min, par_target
        )
        guide = f"{low_desc} / {ok_desc} / {plenty_desc}"

        # IFS formula: convert dropdown selection to a numeric quantity
        sheet_row = row_idx + 1  # 1-indexed for Sheets formula
        formula = (
            f'=IFS(B{sheet_row}="None",0,'
            f'B{sheet_row}="Low",{fmt_val(low_mid)},'
            f'B{sheet_row}="OK",{fmt_val(ok_mid)},'
            f'B{sheet_row}="Plenty",{fmt_val(plenty_mid)},'
            f'TRUE,"")'
        )

        rows.append([name, "", guide, formula])
        item_rows.append(row_idx)
        row_idx += 1

    return rows, item_rows, category_rows


def get_existing_tab_id(token, sheet_id, tab_title):
    """Return the sheetId of a tab by title, or None if not found."""
    result = sheets_request(token, "GET", f"{SHEETS_API}/{sheet_id}")
    for sheet in result.get("sheets", []):
        if sheet["properties"]["title"] == tab_title:
            return sheet["properties"]["sheetId"]
    return None


def main():
    parser = argparse.ArgumentParser(description="Set up F&B Stock Check tab")
    parser.add_argument("--refresh", action="store_true",
                        help="Delete and recreate the tab if it already exists")
    args = parser.parse_args()

    from dotenv import load_dotenv
    load_dotenv(os.path.join(PROJECT_DIR, ".env"))

    sheet_id = os.getenv("SHEET_ID_INVENTORY", "")
    if not sheet_id:
        print("Error: SHEET_ID_INVENTORY not set in .env. Run fb_setup_sheet.py first.")
        sys.exit(1)

    print("Getting access token...")
    token = get_access_token()

    # Check if Stock Check tab already exists
    existing_id = get_existing_tab_id(token, sheet_id, "Stock Check")
    if existing_id is not None:
        if not args.refresh:
            print("Stock Check tab already exists. Use --refresh to rebuild.")
            print(f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit#gid={existing_id}")
            sys.exit(0)
        sheets_request(token, "POST", f"{SHEETS_API}/{sheet_id}:batchUpdate", json={
            "requests": [{"deleteSheet": {"sheetId": existing_id}}]
        })
        print("Deleted existing Stock Check tab.")

    # Create the tab (index 1 = second tab, right after Inventory)
    result = sheets_request(token, "POST", f"{SHEETS_API}/{sheet_id}:batchUpdate", json={
        "requests": [{"addSheet": {"properties": {"title": "Stock Check", "index": 1}}}]
    })
    tab_id = result["replies"][0]["addSheet"]["properties"]["sheetId"]
    print(f"Created Stock Check tab (sheetId={tab_id})")

    # Build content
    data_rows, item_rows, category_rows = build_tab_data()

    all_rows = [
        ["STOCK CHECK", "", "L / OK / P", "Qty"],
        ["Checked by:", "", "", ""],
        [],  # spacer
    ] + data_rows

    # Write values
    url = f"{SHEETS_API}/{sheet_id}/values/Stock Check!A1"
    sheets_request(token, "PUT", url,
                   json={"values": all_rows},
                   params={"valueInputOption": "USER_ENTERED"})
    print(f"Wrote {len(all_rows)} rows.")

    # ── Formatting + validation batch ────────────────────────────────────────
    fmt_requests = []
    total_rows = len(all_rows)

    # Column widths: A=220px, B=100px, C=160px, D=hidden
    for col, width in [(0, 220), (1, 100), (2, 160)]:
        fmt_requests.append({
            "updateDimensionProperties": {
                "range": {"sheetId": tab_id, "dimension": "COLUMNS",
                          "startIndex": col, "endIndex": col + 1},
                "properties": {"pixelSize": width},
                "fields": "pixelSize",
            }
        })

    # Hide column D (computed qty, read by tool only)
    fmt_requests.append({
        "updateDimensionProperties": {
            "range": {"sheetId": tab_id, "dimension": "COLUMNS",
                      "startIndex": 3, "endIndex": 4},
            "properties": {"hiddenByUser": True},
            "fields": "hiddenByUser",
        }
    })

    # Freeze header row
    fmt_requests.append({
        "updateSheetProperties": {
            "properties": {"sheetId": tab_id,
                           "gridProperties": {"frozenRowCount": 1}},
            "fields": "gridProperties.frozenRowCount",
        }
    })

    # Bold title row
    fmt_requests.append({
        "repeatCell": {
            "range": {"sheetId": tab_id, "startRowIndex": 0, "endRowIndex": 1,
                      "startColumnIndex": 0, "endColumnIndex": 4},
            "cell": {"userEnteredFormat": {
                "textFormat": {"bold": True, "fontSize": 12},
                "backgroundColor": {"red": 0.2, "green": 0.4, "blue": 0.65},
                "textFormat": {"bold": True, "fontSize": 12,
                               "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
            }},
            "fields": "userEnteredFormat.textFormat,userEnteredFormat.backgroundColor",
        }
    })

    # Category header rows: bold + light blue background
    for ri in category_rows:
        fmt_requests.append({
            "repeatCell": {
                "range": {"sheetId": tab_id, "startRowIndex": ri, "endRowIndex": ri + 1,
                          "startColumnIndex": 0, "endColumnIndex": 4},
                "cell": {"userEnteredFormat": {
                    "textFormat": {"bold": True, "fontSize": 11},
                    "backgroundColor": {"red": 0.88, "green": 0.92, "blue": 0.97},
                }},
                "fields": "userEnteredFormat.textFormat,userEnteredFormat.backgroundColor",
            }
        })

    # Guide column: gray italic (smaller font)
    fmt_requests.append({
        "repeatCell": {
            "range": {"sheetId": tab_id, "startRowIndex": HEADER_ROWS,
                      "endRowIndex": total_rows,
                      "startColumnIndex": 2, "endColumnIndex": 3},
            "cell": {"userEnteredFormat": {
                "textFormat": {"italic": True, "fontSize": 9,
                               "foregroundColor": {"red": 0.5, "green": 0.5, "blue": 0.5}},
            }},
            "fields": "userEnteredFormat.textFormat",
        }
    })

    # Dropdown data validation on all item rows (column B)
    for ri in item_rows:
        fmt_requests.append({
            "setDataValidation": {
                "range": {"sheetId": tab_id, "startRowIndex": ri, "endRowIndex": ri + 1,
                          "startColumnIndex": 1, "endColumnIndex": 2},
                "rule": {
                    "condition": {
                        "type": "ONE_OF_LIST",
                        "values": [
                            {"userEnteredValue": "None"},
                            {"userEnteredValue": "Low"},
                            {"userEnteredValue": "OK"},
                            {"userEnteredValue": "Plenty"},
                        ],
                    },
                    "showCustomUi": True,
                    "strict": True,
                },
            }
        })

    # Conditional formatting: colour the dropdown cell by level
    level_colors = [
        ("None",   {"red": 0.96, "green": 0.80, "blue": 0.80}),  # light red
        ("Low",    {"red": 1.0,  "green": 0.92, "blue": 0.80}),   # light orange
        ("OK",     {"red": 0.85, "green": 0.94, "blue": 0.85}),   # light green
        ("Plenty", {"red": 0.80, "green": 0.90, "blue": 0.98}),   # light blue
    ]
    for idx, (level, color) in enumerate(level_colors):
        fmt_requests.append({
            "addConditionalFormatRule": {
                "rule": {
                    "ranges": [{"sheetId": tab_id,
                                "startRowIndex": HEADER_ROWS, "endRowIndex": total_rows,
                                "startColumnIndex": 1, "endColumnIndex": 2}],
                    "booleanRule": {
                        "condition": {"type": "TEXT_EQ",
                                      "values": [{"userEnteredValue": level}]},
                        "format": {"backgroundColor": color},
                    },
                },
                "index": idx,
            }
        })

    # Execute all formatting in one batch
    sheets_request(token, "POST", f"{SHEETS_API}/{sheet_id}:batchUpdate",
                   json={"requests": fmt_requests})
    print("Applied formatting, dropdowns, and conditional colours.")

    print(f"\nDone! Share this link with staff:")
    print(f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit#gid={tab_id}")


if __name__ == "__main__":
    main()
