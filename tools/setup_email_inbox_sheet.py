"""
Email Inbox Sheet Setup

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Creates the Email Inbox Google Sheet with 2 tabs:
  - Inbox  : main working view — every processed email gets a row
  - Config : key-value pairs for last-run timestamps per account

Run once. Prints the spreadsheet ID.

Usage:
    .venv/bin/python3 tools/setup_email_inbox_sheet.py
"""

import os
import sys
import json
import requests

GWS_CONFIG_DIR = os.path.expanduser("~/.config/gws")
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"

SHEET_TITLE = os.getenv("EMAIL_INBOX_SHEET_TITLE", "Email Inbox")


def get_access_token():
    token_file = os.path.join(GWS_CONFIG_DIR, "primary.json")
    with open(token_file) as f:
        creds = json.load(f)
    response = requests.post(TOKEN_ENDPOINT, data={
        "grant_type": "refresh_token",
        "client_id": creds["client_id"],
        "client_secret": creds["client_secret"],
        "refresh_token": creds["refresh_token"],
    })
    if response.status_code != 200:
        print(f"Token exchange failed: {response.text}")
        sys.exit(1)
    return response.json()["access_token"]


def sheets_request(token, method, url, **kwargs):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    response = requests.request(method, url, headers=headers, **kwargs)
    if not response.ok:
        print(f"Sheets API error {response.status_code}: {response.text}")
        sys.exit(1)
    return response.json()


def create_spreadsheet(token):
    body = {
        "properties": {"title": SHEET_TITLE},
        "sheets": [
            {"properties": {"title": "Inbox", "index": 0}},
            {"properties": {"title": "Config", "index": 1}},
        ],
    }
    result = sheets_request(token, "POST", SHEETS_API, json=body)
    return result["spreadsheetId"]


def append_rows(token, sheet_id, range_, values):
    url = f"{SHEETS_API}/{sheet_id}/values/{range_}:append"
    params = {"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"}
    sheets_request(token, "POST", url, json={"values": values}, params=params)


def main():
    print("Getting access token...")
    token = get_access_token()

    print(f"Creating spreadsheet '{SHEET_TITLE}'...")
    sheet_id = create_spreadsheet(token)
    print(f"Created: https://docs.google.com/spreadsheets/d/{sheet_id}")

    print("Adding Inbox headers...")
    append_rows(token, sheet_id, "Inbox!A1", [
        ["Timestamp", "Account", "From", "Subject", "Classification",
         "Urgency", "Summary", "Action Taken", "Draft Status",
         "Gmail Message ID", "Gmail Draft ID", "Processed At"]
    ])

    print("Adding Config data...")
    from datetime import date
    today = date.today().strftime("%Y/%m/%d")
    append_rows(token, sheet_id, "Config!A1", [
        ["Key", "Value"],
        ["last_check_primary", today],
        ["last_check_bookings", today],
        ["last_check_rentals", today],
    ])

    print(f"\nDone. Sheet ID: {sheet_id}")
    print(f"URL: https://docs.google.com/spreadsheets/d/{sheet_id}")
    print(f"\nAdd this to your .env file:")
    print(f"  SHEET_ID_INBOX={sheet_id}")


if __name__ == "__main__":
    main()
