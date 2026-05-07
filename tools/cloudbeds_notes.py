"""
Add notes to a Cloudbeds reservation.
Used to log special requests from email booking inquiries.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/cloudbeds_notes.py --reservation-id 12345 --note "Guest requests twin beds"
    python tools/cloudbeds_notes.py --reservation-id 12345 --note "..." --dry-run
"""

import os
import sys
import argparse

sys.path.insert(0, os.path.dirname(__file__))

from dotenv import load_dotenv
from cloudbeds_api import CloudbedsAPI

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))


def main():
    parser = argparse.ArgumentParser(description="Add a note to a Cloudbeds reservation")
    parser.add_argument("--reservation-id", required=True, help="Cloudbeds reservation ID")
    parser.add_argument("--property-id", help="Property ID (auto-detected if only one property)")
    parser.add_argument("--note", required=True, help="Note text to add")
    parser.add_argument("--dry-run", action="store_true", help="Preview without posting")
    args = parser.parse_args()

    api = CloudbedsAPI()

    # Auto-detect property ID if not provided
    property_id = args.property_id
    if not property_id:
        props = api.get_properties()
        if not props.get("success"):
            print(f"Error: Could not fetch properties: {props}")
            sys.exit(1)
        properties = props.get("data", [])
        if len(properties) == 1:
            property_id = properties[0]["propertyID"]
        else:
            print("Error: Multiple properties found. Use --property-id to specify.")
            for p in properties:
                print(f"  {p['propertyID']}: {p['propertyName']}")
            sys.exit(1)

    if args.dry_run:
        print(f"[DRY RUN] Would add note to reservation {args.reservation_id}:")
        print(f"  Property: {property_id}")
        print(f"  Note: {args.note}")
        return

    result = api.post_reservation_note(args.reservation_id, args.note, property_id)
    if result.get("success"):
        print(f"Note added to reservation {args.reservation_id}.")
        print(f"  Note: {args.note}")
    else:
        print(f"Error: {result}")
        sys.exit(1)


if __name__ == "__main__":
    main()
