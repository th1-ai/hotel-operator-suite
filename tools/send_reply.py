"""
Send an email reply via gws CLI with proper threading + idempotency guard.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Idempotency: hashes (account, to, subject, threadId, html_body) and refuses to
re-send the same message within IDEMPOTENCY_WINDOW_SECONDS. Cache lives at
.tmp/sent_cache.json.

Usage as a module:
    from send_reply import send_reply
    send_reply(account="primary", to_addr="x@y.com", subject="Re: ...",
               in_reply_to="<msgid>", thread_id="...", html=html)

Usage from CLI:
    .venv/bin/python3 tools/send_reply.py \\
        --account primary --to x@y.com --subject "Re: ..." \\
        --in-reply-to "<msgid>" --thread-id "..." --html-file /tmp/body.html
"""
from __future__ import annotations

import argparse
import base64
import email.utils
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CACHE_PATH = REPO_ROOT / ".tmp" / "sent_cache.json"
IDEMPOTENCY_WINDOW_SECONDS = 3600  # 1 hour

ACCOUNTS = {
    "primary":  os.getenv("INBOX_PRIMARY",  "primary@yourhotel.com"),
    "bookings": os.getenv("INBOX_BOOKINGS", "bookings@yourhotel.com"),
    "rentals":  os.getenv("INBOX_RENTALS",  "rentals@yourhotel.com"),
}

HOTEL_DOMAIN = os.getenv("HOTEL_DOMAIN", "yourhotel.com")
DEFAULT_SENDER_NAME = os.getenv("OPERATOR_NAME", "")


def _content_hash(account: str, to_addr: str, subject: str, thread_id: str, html: str) -> str:
    h = hashlib.sha256()
    h.update(f"{account}\0{to_addr}\0{subject}\0{thread_id}\0{html}".encode("utf-8"))
    return h.hexdigest()


def _load_cache() -> dict:
    if not CACHE_PATH.exists():
        return {}
    try:
        with CACHE_PATH.open() as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def _save_cache(cache: dict) -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CACHE_PATH.with_suffix(".json.tmp")
    with tmp.open("w") as f:
        json.dump(cache, f, indent=2)
    tmp.replace(CACHE_PATH)


def _check_idempotency(content_hash: str) -> dict | None:
    """Return the cache entry if a recent send matches; else None."""
    cache = _load_cache()
    entry = cache.get(content_hash)
    if not entry:
        return None
    age = time.time() - entry.get("timestamp", 0)
    if age < IDEMPOTENCY_WINDOW_SECONDS:
        return entry
    return None


def _record_send(content_hash: str, *, account: str, to_addr: str, subject: str,
                 thread_id: str, message_id: str) -> None:
    cache = _load_cache()
    cutoff = time.time() - IDEMPOTENCY_WINDOW_SECONDS * 24  # keep 24h history
    cache = {k: v for k, v in cache.items() if v.get("timestamp", 0) > cutoff}
    cache[content_hash] = {
        "timestamp": time.time(),
        "account": account,
        "to": to_addr,
        "subject": subject,
        "thread_id": thread_id,
        "message_id": message_id,
    }
    _save_cache(cache)


def _build_raw(*, sender_name: str, sender_addr: str, to_addr: str, subject: str,
               in_reply_to: str, references: str, html: str) -> str:
    msg_id = email.utils.make_msgid(domain=HOTEL_DOMAIN)
    headers = [
        f"From: {sender_name} <{sender_addr}>",
        f"To: {to_addr}",
        f"Subject: {subject}",
        f"Message-ID: {msg_id}",
        f"In-Reply-To: {in_reply_to}",
        f"References: {references}",
        "MIME-Version: 1.0",
        'Content-Type: text/html; charset="UTF-8"',
        "Content-Transfer-Encoding: 8bit",
    ]
    raw = "\r\n".join(headers) + "\r\n\r\n" + html
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def send_reply(*, account: str, to_addr: str, subject: str, in_reply_to: str,
               thread_id: str, html: str, sender_name: str = DEFAULT_SENDER_NAME,
               force: bool = False) -> dict:
    """
    Send a threaded HTML reply.

    Returns: dict with keys: ok (bool), id (str|None), thread_id (str),
             skipped_reason (str|None), error (str|None).
    """
    if account not in ACCOUNTS:
        raise ValueError(f"Unknown account: {account}. Must be one of {list(ACCOUNTS)}")
    sender_addr = ACCOUNTS[account]

    chash = _content_hash(account, to_addr, subject, thread_id, html)

    if not force:
        existing = _check_idempotency(chash)
        if existing:
            return {
                "ok": False,
                "id": existing.get("message_id"),
                "thread_id": thread_id,
                "skipped_reason": (
                    f"DUPLICATE: identical message sent to {to_addr} in thread "
                    f"{thread_id} {int(time.time() - existing['timestamp'])}s ago "
                    f"(message id {existing.get('message_id')}). Pass force=True to override."
                ),
                "error": None,
            }

    raw = _build_raw(
        sender_name=sender_name, sender_addr=sender_addr,
        to_addr=to_addr, subject=subject,
        in_reply_to=in_reply_to, references=in_reply_to, html=html,
    )
    payload = json.dumps({"raw": raw, "threadId": thread_id})

    cmd = [
        ".venv/bin/python3", "tools/gws_account.py", account, "--",
        "gws", "gmail", "users", "messages", "send",
        "--params", '{"userId":"me"}',
        "--json", payload,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(REPO_ROOT))
    if proc.returncode != 0:
        return {"ok": False, "id": None, "thread_id": thread_id,
                "skipped_reason": None,
                "error": (proc.stderr or proc.stdout or "send failed").strip()}

    try:
        resp = json.loads(proc.stdout.split("\n", 1)[-1] if proc.stdout.strip().startswith("Using") else proc.stdout)
    except json.JSONDecodeError:
        # fall back: try last JSON object
        resp = {}
        for line in proc.stdout.splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    resp = json.loads(line + (proc.stdout.split(line, 1)[1] if False else ""))
                    break
                except json.JSONDecodeError:
                    pass
        if not resp:
            try:
                start = proc.stdout.index("{")
                resp = json.loads(proc.stdout[start:])
            except (ValueError, json.JSONDecodeError):
                return {"ok": False, "id": None, "thread_id": thread_id,
                        "skipped_reason": None,
                        "error": f"could not parse response: {proc.stdout[:300]}"}

    msg_id = resp.get("id")
    _record_send(chash, account=account, to_addr=to_addr, subject=subject,
                 thread_id=thread_id, message_id=msg_id or "")

    return {
        "ok": bool(msg_id),
        "id": msg_id,
        "thread_id": resp.get("threadId", thread_id),
        "skipped_reason": None,
        "error": None,
    }


def _cli() -> int:
    p = argparse.ArgumentParser(description="Send a threaded HTML email reply with idempotency guard.")
    p.add_argument("--account", required=True, choices=list(ACCOUNTS))
    p.add_argument("--to", dest="to_addr", required=True)
    p.add_argument("--subject", required=True)
    p.add_argument("--in-reply-to", required=True, help="Message-ID header of the message being replied to (with angle brackets)")
    p.add_argument("--thread-id", required=True)
    p.add_argument("--html-file", required=True, help="Path to a file containing the HTML body")
    p.add_argument("--sender-name", default=DEFAULT_SENDER_NAME)
    p.add_argument("--force", action="store_true", help="Bypass idempotency check")
    p.add_argument("--format", default="json", choices=["json", "text"])
    args = p.parse_args()

    with open(args.html_file) as f:
        html = f.read()

    result = send_reply(
        account=args.account, to_addr=args.to_addr, subject=args.subject,
        in_reply_to=args.in_reply_to, thread_id=args.thread_id, html=html,
        sender_name=args.sender_name, force=args.force,
    )
    if args.format == "json":
        print(json.dumps(result, indent=2))
    else:
        if result["ok"]:
            print(f"sent: {result['id']} (thread {result['thread_id']})")
        elif result["skipped_reason"]:
            print(f"skipped: {result['skipped_reason']}")
        else:
            print(f"error: {result['error']}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(_cli())
