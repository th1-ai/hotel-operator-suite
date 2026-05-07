"""
Initial sync: pulls all current data from Cloudbeds and populates Supabase.
Run this once to backfill existing reservations, guests, and rooms.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/initial_sync.py            # sync all data
    python tools/initial_sync.py --dry-run  # preview without writing
"""

import os
import sys
import json
import argparse

sys.path.insert(0, os.path.dirname(__file__))

import requests
from dotenv import load_dotenv
from cloudbeds_api import CloudbedsAPI

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
HEADERS = {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}",
           "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates,return=minimal"}


def supabase_upsert(table, data, on_conflict):
    r = requests.post(f"{SUPABASE_URL}/rest/v1/{table}", headers=HEADERS,
                      json=data, params={"on_conflict": on_conflict})
    r.raise_for_status()


def sync_properties(api, dry_run=False):
    print("Syncing properties...")
    result = api.get_properties()
    if not result.get("success"):
        print(f"  Error: {result}")
        return []

    properties = result.get("data", [])
    for prop in properties:
        if not dry_run:
            supabase_upsert("properties", {
                "property_id": prop.get("propertyID"),
                "property_name": prop.get("propertyName"),
                "currency": prop.get("propertyCurrency"),
                "timezone": prop.get("propertyTimezone"),
                "raw_data": json.dumps(prop),
                "synced_at": "now()",
            }, on_conflict="property_id")
        print(f"  {prop.get('propertyName')} (ID: {prop.get('propertyID')})")

    if dry_run:
        print(f"  [DRY RUN] Would upsert {len(properties)} property/ies")

    return [p.get("propertyID") for p in properties]


def sync_rooms(api, property_id, dry_run=False):
    print(f"Syncing rooms for property {property_id}...")
    result = api.get_rooms(property_id)
    if not result.get("success"):
        print(f"  Error: {result}")
        return

    data = result.get("data", [])
    # API returns [{"propertyID": ..., "rooms": [...]}] — unwrap nested structure
    if isinstance(data, list) and data and isinstance(data[0], dict) and "rooms" in data[0]:
        rooms = data[0]["rooms"]
    elif isinstance(data, dict) and "rooms" in data:
        rooms = data["rooms"]
    else:
        rooms = data
    count = 0
    for room in rooms:
        if not dry_run:
            supabase_upsert("rooms", {
                "room_id": str(room.get("roomID")),
                "property_id": property_id,
                "room_name": room.get("roomName"),
                "room_type_id": str(room.get("roomTypeID", "")),
                "room_type_name": room.get("roomTypeName"),
                "is_virtual": room.get("isVirtual", False),
                "raw_data": json.dumps(room),
                "synced_at": "now()",
            }, on_conflict="room_id,property_id")
        count += 1
    if dry_run:
        print(f"  [DRY RUN] Would upsert {count} room(s)")
    else:
        print(f"  {count} room(s) synced")


def sync_reservations(api, property_id, dry_run=False):
    print(f"Syncing reservations for property {property_id}...")
    result = api.get_reservations(property_id)
    if not result.get("success"):
        print(f"  Error: {result}")
        return

    reservations = result.get("data", [])
    count = 0
    for res in reservations:
        if not dry_run:
            supabase_upsert("reservations", {
                "reservation_id": str(res.get("reservationID")),
                "property_id": property_id,
                "status": res.get("status"),
                "source": res.get("sourceName"),
                "start_date": res.get("startDate"),
                "end_date": res.get("endDate"),
                "adults": res.get("adults"),
                "children": res.get("children"),
                "total": res.get("total"),
                "balance": res.get("balance"),
                "currency": res.get("currency"),
                "guest_name": res.get("guestName"),
                "guest_email": res.get("guestEmail"),
                "guest_phone": res.get("guestPhone"),
                "rooms": json.dumps(res.get("assigned") or res.get("rooms") or []),
                "notes": res.get("notes"),
                "created_at": res.get("dateCreated"),
                "modified_at": res.get("dateModified"),
                "raw_data": json.dumps(res),
                "synced_at": "now()",
            }, on_conflict="reservation_id,property_id")
        count += 1
    if dry_run:
        print(f"  [DRY RUN] Would upsert {count} reservation(s)")
    else:
        print(f"  {count} reservation(s) synced")


def sync_guests(api, property_id):
    print(f"Syncing guests for property {property_id}...")
    result = api.get_guests(property_id)
    if not result.get("success"):
        print(f"  Error: {result}")
        return

    guests = result.get("data", [])
    count = 0
    for guest in guests:
        supabase_upsert("guests", {
            "guest_id": str(guest.get("guestID")),
            "property_id": property_id,
            "first_name": guest.get("guestFirstName"),
            "last_name": guest.get("guestLastName"),
            "email": guest.get("guestEmail"),
            "phone": guest.get("guestPhone"),
            "country": guest.get("guestCountry"),
            "address": guest.get("guestAddress"),
            "date_of_birth": guest.get("guestBirthDate") or None,
            "document_type": guest.get("guestDocumentType"),
            "document_number": guest.get("guestDocumentNumber"),
            "raw_data": json.dumps(guest),
            "synced_at": "now()",
        }, on_conflict="guest_id,property_id")
        count += 1
    print(f"  {count} guest(s) synced")


def main():
    parser = argparse.ArgumentParser(description="Initial sync from Cloudbeds to Supabase")
    parser.add_argument("--dry-run", action="store_true",
                        help="Preview what would be synced without writing to Supabase")
    args = parser.parse_args()

    api = CloudbedsAPI()

    if args.dry_run:
        print("=== Cloudbeds → Supabase Initial Sync [DRY RUN] ===\n")
    else:
        print("=== Cloudbeds → Supabase Initial Sync ===\n")

    property_ids = sync_properties(api, dry_run=args.dry_run)

    for pid in property_ids:
        print()
        sync_rooms(api, pid, dry_run=args.dry_run)
        sync_reservations(api, pid, dry_run=args.dry_run)
        # Note: Cloudbeds doesn't have a list-all-guests endpoint.
        # Guest data is extracted from reservations during enrichment.

    print("\n=== Sync complete ===")


if __name__ == "__main__":
    main()
