"""
Fetch a full Gmail thread (all messages, oldest first).

Returns the complete conversation history — including what was actually sent
(not drafts, which are not part of the thread). Use this before drafting
replies so Claude has full context of what has already been said.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/fetch_thread.py --account primary --message-id abc123
    python tools/fetch_thread.py --account bookings --message-id abc123 --format json
"""

import os
import sys
import json
import argparse
import base64
import re

import requests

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


def gmail_get(token, path):
    r = requests.get(f"{GMAIL_API}/{path}", headers={"Authorization": f"Bearer {token}"})
    r.raise_for_status()
    return r.json()


def get_header(message, name):
    for header in message.get("payload", {}).get("headers", []):
        if header["name"].lower() == name.lower():
            return header["value"]
    return None


def decode_part(data):
    """Decode base64url encoded Gmail message part."""
    try:
        return base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="replace")
    except Exception:
        return ""


def extract_body(payload):
    """Extract plain text body from a Gmail message payload (handles multipart)."""
    mime_type = payload.get("mimeType", "")
    parts = payload.get("parts", [])
    body_data = payload.get("body", {}).get("data", "")

    if mime_type == "text/plain" and body_data:
        return decode_part(body_data)

    if mime_type == "text/html" and body_data and not parts:
        # Strip basic HTML tags for readability
        text = decode_part(body_data)
        text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
        text = re.sub(r"<[^>]+>", "", text)
        return text.strip()

    # Prefer text/plain part in multipart
    for part in parts:
        if part.get("mimeType") == "text/plain":
            data = part.get("body", {}).get("data", "")
            if data:
                return decode_part(data)

    # Fall back to text/html
    for part in parts:
        if part.get("mimeType") == "text/html":
            data = part.get("body", {}).get("data", "")
            if data:
                text = decode_part(data)
                text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
                text = re.sub(r"<[^>]+>", "", text)
                return text.strip()

    # Recurse into nested multipart
    for part in parts:
        result = extract_body(part)
        if result:
            return result

    return ""


def strip_quoted_reply(body):
    """Remove standard email reply quotes (lines starting with >) to show only the new content."""
    lines = body.splitlines()
    cleaned = []
    for line in lines:
        if line.startswith(">"):
            break
        cleaned.append(line)
    return "\n".join(cleaned).strip()


def fetch_thread(account, message_id, include_quoted=False):
    """
    Fetch all messages in the thread containing message_id.
    Returns list of messages (oldest first) with sender, date, and body.
    """
    token = get_access_token(account)

    # Get threadId from the message
    msg_meta = gmail_get(token, f"users/me/messages/{message_id}?format=metadata"
                         f"&metadataHeaders=threadId")
    thread_id = msg_meta.get("threadId")
    if not thread_id:
        print(f"Error: Could not get threadId for message {message_id}", file=sys.stderr)
        sys.exit(1)

    # Fetch full thread
    thread = gmail_get(token, f"users/me/threads/{thread_id}?format=full")
    messages = thread.get("messages", [])

    # Sort oldest first
    messages.sort(key=lambda m: int(m.get("internalDate", 0)))

    result = []
    for msg in messages:
        sender = get_header(msg, "From") or "Unknown"
        date = get_header(msg, "Date") or ""
        subject = get_header(msg, "Subject") or ""
        body = extract_body(msg.get("payload", {}))
        if not include_quoted:
            body = strip_quoted_reply(body)

        result.append({
            "message_id": msg.get("id"),
            "sender": sender,
            "date": date,
            "subject": subject,
            "body": body.strip(),
        })

    return {
        "thread_id": thread_id,
        "message_count": len(result),
        "messages": result,
    }


def print_thread(thread_data):
    """Print thread in a readable format."""
    print(f"Thread ID: {thread_data['thread_id']}")
    print(f"Messages:  {thread_data['message_count']}")
    print("=" * 60)
    for i, msg in enumerate(thread_data["messages"], 1):
        print(f"\n[{i}/{thread_data['message_count']}] {msg['sender']}")
        print(f"Date:    {msg['date']}")
        print(f"Subject: {msg['subject']}")
        print("-" * 40)
        print(msg["body"] or "(empty)")


def main():
    parser = argparse.ArgumentParser(description="Fetch full Gmail thread history")
    parser.add_argument("--account", required=True, choices=ACCOUNTS.keys(),
                        help="Account alias (primary, bookings, rentals)")
    parser.add_argument("--message-id", required=True,
                        help="Any Gmail message ID in the thread")
    parser.add_argument("--format", choices=["text", "json"], default="text",
                        help="Output format (default: text)")
    parser.add_argument("--include-quoted", action="store_true",
                        help="Include quoted reply text (default: strip it)")
    args = parser.parse_args()

    thread_data = fetch_thread(args.account, args.message_id, args.include_quoted)

    if args.format == "json":
        print(json.dumps(thread_data, indent=2, ensure_ascii=False))
    else:
        print_thread(thread_data)


if __name__ == "__main__":
    main()
