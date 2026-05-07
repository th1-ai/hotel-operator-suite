"""
Process pending emails: classify via AI (OpenRouter) and create Gmail drafts.
Polls the `emails` table for pending items, classifies each,
optionally checks availability, and creates Gmail draft replies.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Uses OpenRouter API (OpenAI-compatible) — model is configurable via OPENROUTER_MODEL env var.

Usage:
    python tools/process_emails.py              # process all pending
    python tools/process_emails.py --limit 5    # process up to 5
    python tools/process_emails.py --dry-run    # preview without processing
    python tools/process_emails.py --model anthropic/claude-3.5-haiku  # override model
"""

import os
import sys
import json
import argparse
import subprocess
from datetime import datetime

sys.path.insert(0, os.path.dirname(__file__))

import requests
from dotenv import load_dotenv
from email_classifier_prompt import CLASSIFICATION_PROMPT, AVAILABILITY_FOLLOW_UP_PROMPT
from create_draft_reply import create_draft_reply, get_access_token
from lookup_guest import lookup_by_booking_ref, lookup_by_name, lookup_guest

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

OPERATOR_NAME = os.getenv("OPERATOR_NAME", "")
HOTEL_NAME = os.getenv("HOTEL_NAME", "your hotel")

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
    "Prefer": "return=minimal",
}

TOOLS_DIR = os.path.dirname(__file__)
MAX_ATTEMPTS = 3
DEFAULT_MODEL = os.getenv("OPENROUTER_MODEL", "anthropic/claude-sonnet-4")


# ── Supabase helpers ──────────────────────────────────────

def supabase_get(path, params=None):
    r = requests.get(f"{SUPABASE_URL}/rest/v1/{path}", headers=HEADERS, params=params)
    r.raise_for_status()
    return r.json()


def supabase_patch(path, data):
    r = requests.patch(f"{SUPABASE_URL}/rest/v1/{path}", headers=HEADERS, json=data)
    r.raise_for_status()


# ── OpenRouter API (direct HTTP, no SDK needed) ──────────

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")


def call_llm(model, system_prompt, user_message):
    """Call OpenRouter and parse JSON response."""
    resp = requests.post(OPENROUTER_URL, headers={
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
    }, json={
        "model": model,
        "max_tokens": 2000,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
    })
    resp.raise_for_status()
    text = resp.json()["choices"][0]["message"]["content"].strip()
    # Handle potential markdown code blocks
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    return json.loads(text)


def classify_email(model, from_email, from_name, subject, body_text, body_html):
    """First pass: classify the email and extract booking details."""
    content = body_text or ""
    if not content and body_html:
        content = body_html[:5000]

    user_message = f"""From: {from_name or ''} <{from_email or 'unknown'}>
Subject: {subject or '(no subject)'}

{content[:8000]}"""

    return call_llm(model, CLASSIFICATION_PROMPT, user_message)


def draft_with_availability(model, original_classification, availability_data):
    """Second pass: rewrite draft with actual availability data."""
    prompt = AVAILABILITY_FOLLOW_UP_PROMPT.format(
        availability_data=json.dumps(availability_data, indent=2),
        original_classification=json.dumps(original_classification, indent=2),
    )
    return call_llm(model, CLASSIFICATION_PROMPT, prompt)


# ── Availability check ────────────────────────────────────

def check_availability(start_date, end_date):
    """Run check_availability.py and return JSON result."""
    result = subprocess.run(
        [sys.executable, os.path.join(TOOLS_DIR, "check_availability.py"),
         "--start", start_date, "--end", end_date, "--format", "json"],
        capture_output=True, text=True, timeout=30,
    )
    if result.returncode != 0:
        print(f"    Availability check failed: {result.stderr}")
        return None
    return json.loads(result.stdout)


# ── Gmail draft creation ──────────────────────────────────

def create_gmail_draft(account, gmail_message_id, draft_body):
    """Create a threaded draft reply in Gmail using existing create_draft_reply logic."""
    try:
        draft_id = create_draft_reply(account, gmail_message_id, draft_body, is_html=True)
        return draft_id
    except Exception as e:
        print(f"    Draft creation failed: {e}")
        return None


# ── Booking lookup for existing guests ────────────────────

def lookup_existing_booking(booking_details):
    """Look up an existing booking in Cloudbeds using OTA ref or guest name.
    Returns reservation data dict or None."""
    try:
        # Prefer OTA booking reference (most precise)
        ota_ref = booking_details.get("ota_booking_ref")
        if ota_ref:
            result = lookup_by_booking_ref(ota_ref)
            if result["status"] != "none":
                return result

        # Fall back to guest name
        guest_name = booking_details.get("guest_name")
        if guest_name:
            result = lookup_by_name(guest_name)
            if result["status"] != "none":
                return result
    except Exception as e:
        print(f"    Booking lookup failed: {e}")

    return None


EXISTING_BOOKING_PROMPT = f"""You previously classified this email and extracted booking details. This is a message about an EXISTING booking — the guest already has a reservation with us. Here is their booking data from Cloudbeds:

## Existing Booking Data
{{booking_data}}

## Original Classification
{{original_classification}}

## Reply Guidelines
- This guest ALREADY HAS a booking. Do NOT treat this as a new inquiry.
- Address their specific request (date change, early check-in, question, etc.) in the context of their existing reservation.
- If they want to change dates: confirm the new dates work, or explain if there's a conflict.
- If they have a question: answer it with specifics from their booking.
- Keep the same warm, personal tone.
- HTML format.
- Sign off: Best regards, {OPERATOR_NAME}, {HOTEL_NAME}

Respond with valid JSON only:
{{{{
  "draft_body": "<html>...</html>"
}}}}
"""


# ── Main processing loop ──────────────────────────────────

def process_emails(limit=None, dry_run=False, model=None):
    model = model or DEFAULT_MODEL
    params = {
        "status": "eq.pending",
        "order": "stored_at.asc",
        "select": "*",
    }
    if limit:
        params["limit"] = limit

    items = supabase_get("emails", params)

    if not items:
        print("No pending emails to process.")
        return

    if dry_run:
        print(f"[DRY RUN] {len(items)} pending email(s):\n")
        for item in items:
            print(f"  {item['account']} | {item['from_email']} | {item['subject']}")
        print(f"\n[DRY RUN] Would process {len(items)} email(s). No changes made.")
        return

    print(f"Processing {len(items)} email(s) with {model}...\n")

    for item in items:
        item_id = item["id"]
        account = item["account"]
        subject = item["subject"] or "(no subject)"
        from_email = item["from_email"] or "unknown"

        print(f"  [{account}] {from_email}: {subject[:60]}...", end=" ")

        # Mark as processing
        supabase_patch(f"emails?id=eq.{item_id}", {
            "status": "processing",
            "attempts": item["attempts"] + 1,
        })

        try:
            # Step 1: Classify email
            result = classify_email(
                model,
                item["from_email"],
                item["from_name"],
                item["subject"],
                item["body_text"],
                item["body_html"],
            )

            classification = result["classification"]
            reason = result.get("classification_reason", "")
            booking_details = result.get("booking_details")
            draft_body = result.get("draft_body")

            print(f"→ {classification}")
            if reason:
                print(f"    Reason: {reason}")

            # Step 1b: Always check Cloudbeds for existing guest (by email, then name)
            # The classifier only flags OTA relays as existing bookings, but guests
            # also email directly — we must verify against Cloudbeds before assuming
            # this is a new inquiry.
            draft_gmail_id = None
            if (booking_details
                    and not booking_details.get("is_existing_booking")
                    and classification in ("draft_reply", "needs_attention")):
                cb_result = None
                try:
                    if item["from_email"]:
                        cb_result = lookup_guest(item["from_email"])
                    if (not cb_result or cb_result.get("status") == "none") and booking_details.get("guest_name"):
                        cb_result = lookup_by_name(booking_details["guest_name"])
                except Exception as e:
                    print(f"\n    Cloudbeds pre-check failed: {e}")

                if cb_result and cb_result.get("status") in ("future", "current"):
                    print(f"\n    Existing guest found in Cloudbeds: {cb_result.get('guest_name')} ({cb_result['status']})")
                    booking_details["is_existing_booking"] = True

            # Step 2: Look up existing booking details and redraft with context
            if (booking_details
                    and booking_details.get("is_existing_booking")
                    and (classification in ("draft_reply", "needs_attention"))):

                print(f"    Looking up existing booking...")
                booking_data = lookup_existing_booking(booking_details)

                if booking_data and booking_data["status"] != "none":
                    print(f"    Found: {booking_data['guest_name']} — {len(booking_data['reservations'])} reservation(s)")

                    # If classified as needs_attention but we found the booking,
                    # we can try to draft a reply with context
                    if classification == "needs_attention":
                        classification = "draft_reply"

                    # Redraft with booking context
                    prompt = EXISTING_BOOKING_PROMPT.format(
                        booking_data=json.dumps(booking_data, indent=2),
                        original_classification=json.dumps(result, indent=2),
                    )
                    follow_up = call_llm(model, CLASSIFICATION_PROMPT, prompt)
                    draft_body = follow_up.get("draft_body", draft_body)
                else:
                    print(f"    No booking found in Cloudbeds")

            # Step 2b: If new inquiry with specific dates, check availability and redraft
            elif (classification == "draft_reply"
                    and booking_details
                    and booking_details.get("check_in_date")
                    and booking_details.get("check_out_date")
                    and not booking_details.get("dates_are_vague")
                    and not booking_details.get("is_existing_booking")):

                print(f"    Checking availability: {booking_details['check_in_date']} → {booking_details['check_out_date']}")
                avail = check_availability(
                    booking_details["check_in_date"],
                    booking_details["check_out_date"],
                )

                if avail:
                    # Second call with availability data
                    follow_up = draft_with_availability(model, result, avail)
                    draft_body = follow_up.get("draft_body", draft_body)

            # Step 3: Create Gmail draft if classified as draft_reply
            if classification == "draft_reply" and draft_body:
                print(f"    Creating Gmail draft...")
                draft_gmail_id = create_gmail_draft(
                    account, item["gmail_message_id"], draft_body
                )
                if draft_gmail_id:
                    print(f"    Draft created: {draft_gmail_id}")

            # Step 4: Update the email row
            supabase_patch(f"emails?id=eq.{item_id}", {
                "status": "completed",
                "classification": classification,
                "classification_reason": reason,
                "draft_body": draft_body,
                "draft_gmail_id": draft_gmail_id,
                "processed_at": datetime.utcnow().isoformat(),
            })

        except Exception as e:
            print(f"FAILED: {e}")
            new_status = "failed" if item["attempts"] + 1 >= MAX_ATTEMPTS else "pending"
            supabase_patch(f"emails?id=eq.{item_id}", {
                "status": new_status,
                "last_error": str(e)[:500],
            })

    print("\nDone.")


def main():
    parser = argparse.ArgumentParser(description="Process pending emails via OpenRouter")
    parser.add_argument("--limit", type=int, help="Max emails to process")
    parser.add_argument("--dry-run", action="store_true",
                        help="Preview pending emails without processing")
    parser.add_argument("--model", help=f"OpenRouter model (default: {DEFAULT_MODEL})")
    args = parser.parse_args()

    process_emails(limit=args.limit, dry_run=args.dry_run, model=args.model)


if __name__ == "__main__":
    main()
