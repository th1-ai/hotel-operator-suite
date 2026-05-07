"""
Register and manage Gmail push notification watches.
Each watch tells Gmail to send push notifications to our Pub/Sub topic
when new emails arrive. Watches expire after ~7 days and must be renewed.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/gmail_watch.py                    # register for all 3 accounts
    python tools/gmail_watch.py --account primary  # register for one account
    python tools/gmail_watch.py --status           # check current watch status
"""

import os
import sys
import json
import argparse
from datetime import datetime

sys.path.insert(0, os.path.dirname(__file__))

import requests
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
SB_HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
}

# GCP Pub/Sub topic — built from env. Set GCP_PROJECT_ID and (optionally)
# GMAIL_PUBSUB_TOPIC in your .env. Operators can also override the full
# topic name by setting GMAIL_PUBSUB_TOPIC_FULL.
PUBSUB_TOPIC = os.getenv(
    "GMAIL_PUBSUB_TOPIC_FULL",
    f'projects/{os.getenv("GCP_PROJECT_ID", "")}/topics/{os.getenv("GMAIL_PUBSUB_TOPIC", "gmail-notifications")}',
)

GWS_CONFIG_DIR = os.path.expanduser("~/.config/gws")
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GMAIL_API = "https://gmail.googleapis.com/gmail/v1"

ACCOUNTS = {
    "primary":  {"file": "primary.json",  "email": os.getenv("INBOX_PRIMARY",  "primary@yourhotel.com")},
    "bookings": {"file": "bookings.json", "email": os.getenv("INBOX_BOOKINGS", "bookings@yourhotel.com")},
    "rentals":  {"file": "rentals.json",  "email": os.getenv("INBOX_RENTALS",  "rentals@yourhotel.com")},
}


def get_access_token(alias):
    """Exchange refresh token for access token."""
    token_file = os.path.join(GWS_CONFIG_DIR, ACCOUNTS[alias]["file"])
    with open(token_file) as f:
        creds = json.load(f)

    response = requests.post(TOKEN_ENDPOINT, data={
        "grant_type": "refresh_token",
        "client_id": creds["client_id"],
        "client_secret": creds["client_secret"],
        "refresh_token": creds["refresh_token"],
    })
    response.raise_for_status()
    return response.json()["access_token"]


def register_watch(alias):
    """Register a Gmail push notification watch for an account."""
    token = get_access_token(alias)

    resp = requests.post(
        f"{GMAIL_API}/users/me/watch",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        json={
            "topicName": PUBSUB_TOPIC,
            "labelIds": ["INBOX"],
        },
    )
    resp.raise_for_status()
    data = resp.json()

    history_id = str(data.get("historyId", ""))
    expiration_ms = int(data.get("expiration", 0))
    expiration = datetime.fromtimestamp(expiration_ms / 1000).strftime("%Y-%m-%d %H:%M:%S")

    print(f"  {alias} ({ACCOUNTS[alias]['email']})")
    print(f"    historyId:  {history_id}")
    print(f"    expires:    {expiration}")

    # Store historyId in gmail_sync_state
    upsert_headers = {**SB_HEADERS, "Prefer": "resolution=merge-duplicates,return=minimal"}
    requests.post(
        f"{SUPABASE_URL}/rest/v1/gmail_sync_state",
        headers=upsert_headers,
        json={
            "account": alias,
            "history_id": history_id,
            "updated_at": datetime.utcnow().isoformat(),
        },
        params={"on_conflict": "account"},
    ).raise_for_status()

    return {"account": alias, "history_id": history_id, "expiration": expiration}


def check_status():
    """Check current watch status by querying Gmail API profile for each account."""
    print("Gmail Watch Status\n" + "=" * 50)

    for alias in ACCOUNTS:
        try:
            token = get_access_token(alias)
            resp = requests.get(
                f"{GMAIL_API}/users/me/profile",
                headers={"Authorization": f"Bearer {token}"},
            )
            resp.raise_for_status()
            profile = resp.json()

            # Check sync state
            sb_resp = requests.get(
                f"{SUPABASE_URL}/rest/v1/gmail_sync_state",
                headers=SB_HEADERS,
                params={"account": f"eq.{alias}", "select": "*"},
            )
            sb_resp.raise_for_status()
            sync_rows = sb_resp.json()
            sync_state = sync_rows[0] if sync_rows else None

            print(f"\n  {alias} ({ACCOUNTS[alias]['email']})")
            print(f"    current historyId: {profile.get('historyId', 'unknown')}")
            if sync_state:
                print(f"    stored historyId:  {sync_state['history_id']}")
                print(f"    last updated:      {sync_state['updated_at']}")
            else:
                print(f"    stored historyId:  (none — watch not registered)")

        except Exception as e:
            print(f"\n  {alias}: ERROR — {e}")

    print(f"\nNote: Gmail watches expire ~7 days after registration.")
    print(f"Run 'python tools/gmail_watch.py' to renew.")


def main():
    parser = argparse.ArgumentParser(description="Manage Gmail push notification watches")
    parser.add_argument("--account", choices=ACCOUNTS.keys(),
                        help="Register for a specific account only")
    parser.add_argument("--status", action="store_true",
                        help="Check current watch status")
    args = parser.parse_args()

    if args.status:
        check_status()
        return

    accounts = [args.account] if args.account else list(ACCOUNTS.keys())

    print("Registering Gmail watches...\n")
    for alias in accounts:
        try:
            register_watch(alias)
        except Exception as e:
            print(f"  {alias}: FAILED — {e}")
        print()

    print("Done. Watches expire in ~7 days. Set a reminder to renew.")


if __name__ == "__main__":
    main()
