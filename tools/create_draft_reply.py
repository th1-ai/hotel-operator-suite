"""
Create a threaded Gmail draft reply.
Fetches the original message, builds a properly threaded reply, and saves as draft.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/create_draft_reply.py --account primary --message-id abc123 --body '<p>Hello</p>' --html
    python tools/create_draft_reply.py --account bookings --message-id abc123 --body 'Plain text reply'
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


def gmail_get(token, path):
    """GET from Gmail API."""
    r = requests.get(f"{GMAIL_API}/{path}", headers={"Authorization": f"Bearer {token}"})
    r.raise_for_status()
    return r.json()


def gmail_post(token, path, data):
    """POST to Gmail API."""
    r = requests.post(f"{GMAIL_API}/{path}",
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                      json=data)
    r.raise_for_status()
    return r.json()


def get_header(message, name):
    """Extract a header value from a Gmail message."""
    for header in message.get("payload", {}).get("headers", []):
        if header["name"].lower() == name.lower():
            return header["value"]
    return None


def build_reply(account, original_msg, body, is_html=False, attachments=None, cc=None, bcc=None):
    """Build an RFC 2822 reply message."""
    sender_email = ACCOUNTS[account]["email"]
    sender_name = ACCOUNTS[account]["name"]
    reply_to = get_header(original_msg, "From") or get_header(original_msg, "Reply-To")
    subject = get_header(original_msg, "Subject") or ""
    message_id = get_header(original_msg, "Message-ID")

    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"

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
    msg["To"] = reply_to
    if cc:
        msg["Cc"] = cc
    if bcc:
        msg["Bcc"] = bcc
    msg["Subject"] = subject
    if message_id:
        msg["In-Reply-To"] = message_id
        msg["References"] = message_id

    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")


def create_draft_reply(account, message_id, body, is_html=False, attachments=None, cc=None, bcc=None):
    """Create a threaded draft reply in Gmail."""
    token = get_access_token(account)

    # Fetch original message
    original = gmail_get(token, f"users/me/messages/{message_id}?format=metadata"
                         f"&metadataHeaders=From&metadataHeaders=Subject"
                         f"&metadataHeaders=Message-ID&metadataHeaders=Reply-To")

    thread_id = original.get("threadId")
    raw = build_reply(account, original, body, is_html, attachments=attachments, cc=cc, bcc=bcc)

    # Create draft
    draft = gmail_post(token, "users/me/drafts", {
        "message": {
            "threadId": thread_id,
            "raw": raw,
        }
    })

    draft_id = draft.get("id")
    reply_to = get_header(original, "From")
    subject = get_header(original, "Subject")

    print(f"Draft created successfully.")
    print(f"  Account:  {ACCOUNTS[account]['email']}")
    print(f"  Draft ID: {draft_id}")
    print(f"  Reply to: {reply_to}")
    if cc:
        print(f"  Cc:       {cc}")
    if bcc:
        print(f"  Bcc:      {bcc}")
    print(f"  Subject:  Re: {subject}")

    return draft_id


def main():
    parser = argparse.ArgumentParser(description="Create a threaded Gmail draft reply")
    parser.add_argument("--account", required=True, choices=ACCOUNTS.keys(),
                        help="Account alias (primary, bookings, rentals)")
    parser.add_argument("--message-id", required=True, help="Gmail message ID to reply to")
    parser.add_argument("--body", required=True, help="Reply body text or HTML")
    parser.add_argument("--html", action="store_true", help="Treat body as HTML")
    parser.add_argument("--attach", nargs="+", help="File paths to attach")
    parser.add_argument("--cc", help="Cc address(es), comma-separated")
    parser.add_argument("--bcc", help="Bcc address(es), comma-separated")
    args = parser.parse_args()

    create_draft_reply(args.account, args.message_id, args.body, args.html, args.attach, args.cc, args.bcc)


if __name__ == "__main__":
    main()
