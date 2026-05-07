"""
GWS CLI account switcher.
Wraps any gws command with the correct account credentials by exchanging
a refresh token for a short-lived access token.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/gws_account.py primary -- gws gmail +triage
    python tools/gws_account.py bookings -- gws gmail users messages list --params '{"userId": "me"}'
    python tools/gws_account.py rentals -- gws gmail +triage --max 5
"""

import os
import sys
import json
import subprocess
import requests

GWS_CONFIG_DIR = os.path.expanduser("~/.config/gws")
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"

ACCOUNTS = {
    "primary":  "primary.json",
    "bookings": "bookings.json",
    "rentals":  "rentals.json",
}


def get_access_token(alias):
    """Exchange a refresh token for a short-lived access token."""
    token_file = os.path.join(GWS_CONFIG_DIR, ACCOUNTS[alias])
    if not os.path.exists(token_file):
        print(f"Error: Token file not found: {token_file}")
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
        print(f"Error: Token exchange failed ({response.status_code}): {response.text}")
        sys.exit(2)

    return response.json()["access_token"]


def main():
    if len(sys.argv) < 2:
        print("Usage: python tools/gws_account.py <alias> -- <gws command...>")
        print(f"Aliases: {', '.join(ACCOUNTS.keys())}")
        sys.exit(3)

    alias = sys.argv[1]
    if alias not in ACCOUNTS:
        print(f"Error: Unknown alias '{alias}'. Use: {', '.join(ACCOUNTS.keys())}")
        sys.exit(3)

    # Find the '--' separator
    try:
        sep_index = sys.argv.index("--")
    except ValueError:
        print("Error: Use '--' to separate the alias from the gws command.")
        print("Example: python tools/gws_account.py primary -- gws gmail +triage")
        sys.exit(3)

    command = sys.argv[sep_index + 1:]
    if not command:
        print("Error: No command provided after '--'.")
        sys.exit(3)

    access_token = get_access_token(alias)

    gcp_project_id = os.getenv("GCP_PROJECT_ID", "")
    client_secret_file = os.getenv("GWS_CLIENT_SECRET_FILE", "client_secret.json")

    env = os.environ.copy()
    env["GOOGLE_WORKSPACE_CLI_TOKEN"] = access_token
    if gcp_project_id:
        env["GOOGLE_WORKSPACE_PROJECT_ID"] = gcp_project_id
    env["GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE"] = os.path.join(
        GWS_CONFIG_DIR, client_secret_file
    )

    result = subprocess.run(command, env=env)
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
