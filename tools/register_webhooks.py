"""
Register all Cloudbeds webhooks to point at our Supabase Edge Function.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/register_webhooks.py          # register all webhooks
    python tools/register_webhooks.py --list   # list registered webhooks
    python tools/register_webhooks.py --delete # delete all webhooks
"""

import os
import sys
import argparse

sys.path.insert(0, os.path.dirname(__file__))

from dotenv import load_dotenv
from cloudbeds_api import CloudbedsAPI

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

WEBHOOK_EVENTS = [
    ("reservation", "created"),
    ("reservation", "status_changed"),
    ("reservation", "dates_changed"),
    ("reservation", "accommodation_status_changed"),
    ("reservation", "accommodation_type_changed"),
    ("reservation", "accommodation_changed"),
    ("reservation", "deleted"),
    ("reservation", "notes_changed"),
    ("guest", "created"),
    ("guest", "assigned"),
    ("guest", "removed"),
    ("guest", "details_changed"),
    ("guest", "accommodation_changed"),
    ("custom_field", "changed"),
    ("integration", "enabled"),
    ("integration", "disabled"),
    ("rate_job", "completed"),
    ("room_block", "created"),
    ("room_block", "updated"),
    ("room_block", "deleted"),
    ("allotment_block", "created"),
    ("allotment_block", "updated"),
    ("allotment_block", "deleted"),
    ("housekeeping", "status_changed"),
    ("housekeeping", "assignment_changed"),
    ("housekeeping", "do_not_disturb_changed"),
    ("night_audit", "completed"),
    ("accounting", "transaction_created"),
    ("door_lock", "code_generated"),
    ("door_lock", "code_removed"),
    ("fiscal_document", "issued"),
    ("fiscal_document", "cancelled"),
    ("fiscal_document", "voided"),
]


def get_endpoint_url():
    supabase_url = os.getenv("SUPABASE_URL")
    webhook_secret = os.getenv("WEBHOOK_SECRET")
    if not supabase_url or not webhook_secret:
        print("Error: SUPABASE_URL and WEBHOOK_SECRET must be set in .env")
        sys.exit(1)
    return f"{supabase_url}/functions/v1/webhook-receiver?secret={webhook_secret}"


def register_all(api):
    endpoint_url = get_endpoint_url()
    print(f"Registering {len(WEBHOOK_EVENTS)} webhooks...")
    print(f"Endpoint: {endpoint_url[:60]}...\n")

    success = 0
    failed = 0
    for obj, action in WEBHOOK_EVENTS:
        try:
            result = api.register_webhook(endpoint_url, obj, action)
            if result.get("success"):
                print(f"  OK  {obj}/{action}")
                success += 1
            else:
                print(f"  FAIL {obj}/{action}: {result}")
                failed += 1
        except Exception as e:
            print(f"  FAIL {obj}/{action}: {e}")
            failed += 1

    print(f"\nDone: {success} registered, {failed} failed")


def list_webhooks(api):
    print("Fetching registered webhooks...")
    result = api.get_webhooks()
    if result.get("success"):
        webhooks = result.get("data", [])
        if not webhooks:
            print("No webhooks registered.")
            return
        print(f"\n{len(webhooks)} webhook(s) registered:\n")
        for wh in webhooks:
            print(f"  ID: {wh.get('webhookID')}")
            print(f"  Event: {wh.get('object')}/{wh.get('action')}")
            print(f"  URL: {wh.get('endpointUrl', '')[:60]}...")
            print()
    else:
        print(f"Error: {result}")


def delete_all(api, force=False):
    print("Fetching webhooks to delete...")
    result = api.get_webhooks()
    if not result.get("success"):
        print(f"Error fetching webhooks: {result}")
        return

    webhooks = result.get("data", [])
    if not webhooks:
        print("No webhooks to delete.")
        return

    if not force:
        print(f"\nAbout to delete {len(webhooks)} webhook(s). This will stop all real-time sync.")
        confirm = input("Type 'yes' to confirm: ")
        if confirm.strip().lower() != "yes":
            print("Aborted.")
            return

    print(f"Deleting {len(webhooks)} webhook(s)...")
    for wh in webhooks:
        wh_id = wh.get("webhookID")
        try:
            api.delete_webhook(wh_id)
            print(f"  Deleted {wh.get('object')}/{wh.get('action')} (ID: {wh_id})")
        except Exception as e:
            print(f"  Failed to delete {wh_id}: {e}")

    print("Done.")


def main():
    parser = argparse.ArgumentParser(description="Manage Cloudbeds webhooks")
    parser.add_argument("--list", action="store_true", help="List registered webhooks")
    parser.add_argument("--delete", action="store_true", help="Delete all webhooks")
    parser.add_argument("--force", action="store_true", help="Skip confirmation prompts")
    args = parser.parse_args()

    api = CloudbedsAPI()

    if args.list:
        list_webhooks(api)
    elif args.delete:
        delete_all(api, force=args.force)
    else:
        register_all(api)


if __name__ == "__main__":
    main()
