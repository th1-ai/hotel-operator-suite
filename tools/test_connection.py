"""
Cloudbeds API Connection Test
Tests API connectivity and prints property information.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/test_connection.py
"""

import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from cloudbeds_api import CloudbedsAPI


def main():
    try:
        api = CloudbedsAPI()
        print("Connecting to Cloudbeds API...")
        properties = api.get_properties()

        if properties.get("success"):
            print("Connection successful!")
            for prop in properties.get("data", []):
                print(f"  - {prop.get('propertyName')} (ID: {prop.get('propertyID')})")
        else:
            print(f"API returned error: {properties}")
            sys.exit(1)

    except Exception as e:
        print(f"Connection failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
