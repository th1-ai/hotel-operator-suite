"""
Enrich webhook events by fetching full data from Cloudbeds API.
Polls the enrichment_queue, fetches entity details, and upserts into entity tables.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/enrich_webhooks.py              # process all pending items
    python tools/enrich_webhooks.py --limit 5    # process up to 5 items
    python tools/enrich_webhooks.py --dry-run    # preview without writing
"""

import os
import sys
import json
import time
import argparse

sys.path.insert(0, os.path.dirname(__file__))

import requests
from dotenv import load_dotenv
from cloudbeds_api import CloudbedsAPI

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
HEADERS = {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}",
           "Content-Type": "application/json", "Prefer": "return=minimal"}


def supabase_get(path, params=None):
    r = requests.get(f"{SUPABASE_URL}/rest/v1/{path}", headers=HEADERS, params=params)
    r.raise_for_status()
    return r.json()


def supabase_patch(path, data):
    r = requests.patch(f"{SUPABASE_URL}/rest/v1/{path}", headers=HEADERS, json=data)
    r.raise_for_status()


def supabase_upsert(table, data, on_conflict):
    h = {**HEADERS, "Prefer": "resolution=merge-duplicates,return=minimal"}
    r = requests.post(f"{SUPABASE_URL}/rest/v1/{table}", headers=h,
                      json=data, params={"on_conflict": on_conflict})
    r.raise_for_status()


def enrich_reservation(api, entity_id, property_id):
    result = api.get_reservation(entity_id, property_id)
    if not result.get("success"):
        raise Exception(f"API error: {result}")
    data = result.get("data", {})
    supabase_upsert("reservations", {
        "reservation_id": str(data.get("reservationID")),
        "property_id": property_id,
        "status": data.get("status"),
        "source": data.get("sourceName"),
        "start_date": data.get("startDate"),
        "end_date": data.get("endDate"),
        "adults": data.get("adults"),
        "children": data.get("children"),
        "total": data.get("total"),
        "balance": data.get("balance"),
        "currency": data.get("currency"),
        "guest_name": data.get("guestName"),
        "guest_email": data.get("guestEmail"),
        "guest_phone": data.get("guestPhone"),
        "rooms": json.dumps(data.get("rooms", [])) if data.get("rooms") else None,
        "notes": data.get("notes"),
        "created_at": data.get("dateCreated"),
        "modified_at": data.get("dateModified"),
        "raw_data": json.dumps(data),
        "synced_at": "now()",
    }, on_conflict="reservation_id,property_id")


def enrich_guest(api, entity_id, property_id):
    result = api.get_guest(entity_id, property_id)
    if not result.get("success"):
        raise Exception(f"API error: {result}")
    data = result.get("data", {})
    supabase_upsert("guests", {
        "guest_id": str(data.get("guestID")),
        "property_id": property_id,
        "first_name": data.get("guestFirstName"),
        "last_name": data.get("guestLastName"),
        "email": data.get("guestEmail"),
        "phone": data.get("guestPhone"),
        "country": data.get("guestCountry"),
        "address": data.get("guestAddress"),
        "date_of_birth": data.get("guestBirthDate") or None,
        "document_type": data.get("guestDocumentType"),
        "document_number": data.get("guestDocumentNumber"),
        "raw_data": json.dumps(data),
        "synced_at": "now()",
    }, on_conflict="guest_id,property_id")


def enrich_housekeeping(api, entity_id, property_id):
    result = api.get_housekeeping(property_id)
    if not result.get("success"):
        raise Exception(f"API error: {result}")
    for room in result.get("data", []):
        supabase_upsert("housekeeping", {
            "room_id": str(room.get("roomID")),
            "property_id": property_id,
            "status": room.get("roomCondition"),
            "assigned_to": room.get("assignedTo"),
            "do_not_disturb": room.get("doNotDisturb", False),
            "raw_data": json.dumps(room),
            "updated_at": "now()",
        }, on_conflict="room_id,property_id")


ENRICHERS = {
    "reservation": enrich_reservation,
    "guest": enrich_guest,
    "housekeeping": enrich_housekeeping,
}


def process_queue(api, limit=None, dry_run=False):
    params = {"status": "eq.pending", "order": "created_at.asc", "select": "*"}
    if limit:
        params["limit"] = limit
    items = supabase_get("enrichment_queue", params)

    if not items:
        print("No pending items in enrichment queue.")
        return

    if dry_run:
        print(f"[DRY RUN] {len(items)} pending item(s) in queue:\n")
        for item in items:
            enricher = ENRICHERS.get(item["entity_type"])
            status = "has enricher" if enricher else f"no enricher for '{item['entity_type']}'"
            print(f"  {item['event_type']} (entity: {item['entity_id']}, {status})")
        print(f"\n[DRY RUN] Would process {len(items)} item(s). No changes made.")
        return

    print(f"Processing {len(items)} item(s)...\n")
    for item in items:
        item_id = item["id"]
        event_type = item["event_type"]
        entity_type = item["entity_type"]
        entity_id = item["entity_id"]
        property_id = item["property_id"]

        print(f"  {event_type} (entity: {entity_id})...", end=" ")

        # Mark as processing
        supabase_patch(f"enrichment_queue?id=eq.{item_id}", {"status": "processing"})

        enricher = ENRICHERS.get(entity_type)
        if not enricher:
            print(f"skipped (no enricher for '{entity_type}')")
            supabase_patch(f"enrichment_queue?id=eq.{item_id}", {
                "status": "completed", "processed_at": "now()",
            })
            # Still mark the webhook event as enriched
            supabase_patch(f"webhook_events?id=eq.{item['webhook_event_id']}", {"enriched": True})
            continue

        try:
            enricher(api, entity_id, property_id)
            supabase_patch(f"enrichment_queue?id=eq.{item_id}", {
                "status": "completed", "processed_at": "now()",
                "attempts": item["attempts"] + 1,
            })
            supabase_patch(f"webhook_events?id=eq.{item['webhook_event_id']}", {"enriched": True})
            print("OK")
        except Exception as e:
            print(f"FAILED: {e}")
            supabase_patch(f"enrichment_queue?id=eq.{item_id}", {
                "status": "failed" if item["attempts"] >= 2 else "pending",
                "attempts": item["attempts"] + 1,
                "last_error": str(e),
            })

        time.sleep(0.5)  # Rate limit courtesy

    print("\nDone.")


def main():
    parser = argparse.ArgumentParser(description="Enrich webhook events")
    parser.add_argument("--limit", type=int, help="Max items to process")
    parser.add_argument("--dry-run", action="store_true",
                        help="Preview queue without processing")
    args = parser.parse_args()

    api = CloudbedsAPI()
    process_queue(api, limit=args.limit, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
