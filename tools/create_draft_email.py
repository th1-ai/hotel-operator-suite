"""
Create a new Gmail draft email (not a reply).
Builds a fresh email and saves as draft for review before sending.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    .venv/bin/python3 tools/create_draft_email.py --account bookings --to "guest@example.com" \
        --subject "Your upcoming stay" --body "<p>Hello</p>" --html
"""

import os
import sys
import json
import argparse
import base64
import mimetypes
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders

import requests

GWS_CONFIG_DIR = os.path.expanduser("~/.config/gws")
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GMAIL_API = "https://gmail.googleapis.com/gmail/v1"

# Account aliases map to credentials files in ~/.config/gws and to env-driven
# inbox addresses + operator name. Set INBOX_PRIMARY / INBOX_BOOKINGS /
# INBOX_RENTALS and OPERATOR_NAME in .env.
ACCOUNTS = {
    "primary":  {"file": "primary.json",  "email": os.getenv("INBOX_PRIMARY",  "primary@yourhotel.com"),  "name": os.getenv("OPERATOR_NAME", "")},
    "bookings": {"file": "bookings.json", "email": os.getenv("INBOX_BOOKINGS", "bookings@yourhotel.com"), "name": os.getenv("OPERATOR_NAME", "")},
    "rentals":  {"file": "rentals.json",  "email": os.getenv("INBOX_RENTALS",  "rentals@yourhotel.com"),  "name": os.getenv("OPERATOR_NAME", "")},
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


def gmail_post(token, path, data):
    """POST to Gmail API."""
    r = requests.post(f"{GMAIL_API}/{path}",
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                      json=data)
    r.raise_for_status()
    return r.json()


def build_email(account, to_email, subject, body, is_html=False, cc=None, attachments=None):
    """Build an RFC 2822 email message."""
    sender_email = ACCOUNTS[account]["email"]
    sender_name = ACCOUNTS[account]["name"]

    if attachments:
        msg = MIMEMultipart("mixed")
        if is_html:
            alt = MIMEMultipart("alternative")
            alt.attach(MIMEText(body, "html"))
            msg.attach(alt)
        else:
            msg.attach(MIMEText(body))
        for filepath in attachments:
            filename = os.path.basename(filepath)
            content_type, _ = mimetypes.guess_type(filepath)
            if content_type is None:
                content_type = "application/octet-stream"
            maintype, subtype = content_type.split("/", 1)
            with open(filepath, "rb") as f:
                part = MIMEBase(maintype, subtype)
                part.set_payload(f.read())
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", "attachment", filename=filename)
            msg.attach(part)
    elif is_html:
        msg = MIMEMultipart("alternative")
        msg.attach(MIMEText(body, "html"))
    else:
        msg = MIMEText(body)

    msg["From"] = f"{sender_name} <{sender_email}>"
    msg["To"] = to_email
    msg["Subject"] = subject
    if cc:
        msg["Cc"] = cc

    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")


def create_draft(account, to_email, subject, body, is_html=False, cc=None, attachments=None):
    """Create a new Gmail draft."""
    token = get_access_token(account)
    raw = build_email(account, to_email, subject, body, is_html, cc, attachments)

    draft = gmail_post(token, "users/me/drafts", {
        "message": {"raw": raw}
    })

    draft_id = draft.get("id")
    print(f"Draft created successfully.")
    print(f"  Account:  {ACCOUNTS[account]['email']}")
    print(f"  Draft ID: {draft_id}")
    print(f"  To:       {to_email}")
    print(f"  Subject:  {subject}")
    if cc:
        print(f"  Cc:       {cc}")
    return draft_id


def main():
    parser = argparse.ArgumentParser(description="Create a new Gmail draft email")
    parser.add_argument("--account", required=True, choices=ACCOUNTS.keys(),
                        help="Account alias (primary, bookings, rentals)")
    parser.add_argument("--to", required=True, help="Recipient email address")
    parser.add_argument("--subject", required=True, help="Email subject line")
    parser.add_argument("--body", required=True, help="Email body text or HTML")
    parser.add_argument("--html", action="store_true", help="Treat body as HTML")
    parser.add_argument("--cc", help="CC recipient(s)")
    parser.add_argument("--attach", nargs="+", help="File paths to attach")
    args = parser.parse_args()

    create_draft(args.account, args.to, args.subject, args.body, args.html, args.cc, args.attach)


if __name__ == "__main__":
    main()
