# Automated Email Processing

## Objective
Automatically detect new emails across all configured inboxes, classify them, take action (draft replies, flag items, update systems), and log everything to the Email Inbox Google Sheet for the operator to review.

## Architecture

```
CronCreate (every 15 min, working hours)
  -> Claude Code reads configured inboxes via gws CLI
  -> Classifies each email (Claude's own reasoning)
  -> Takes action: draft reply, flag, log, delegate to skill
  -> Appends row to Email Inbox Google Sheet
  -> Morning routine: operator reviews sheet, approves/rejects drafts
```

## Components

| Component | Location | Purpose |
|-----------|----------|---------|
| Email Processor Skill | `.claude/skills/email-processor/SKILL.md` | Full classification and action logic |
| Email Inbox Sheet | Google Sheets `{{EMAIL_INBOX_SHEET_ID}}` | Dashboard + audit trail |
| Sheet Setup | `tools/setup_email_inbox_sheet.py` | One-time sheet creation script |
| CronCreate | Session-based, durable | Triggers email processor every 15 min |
| Morning Routine | `.claude/skills/morning-routine/SKILL.md` | Reviews sheet, approves drafts |

## Email Classifications

| Classification | Meaning | Action |
|----------------|---------|--------|
| `booking-inquiry` | New guest asking about dates/rooms/pricing | Draft reply via booking-inquiry skill |
| `guest-message` | Existing guest with question/request | Draft reply with PMS context |
| `concierge` | High-value guest requesting services | Update concierge tracker, draft reply |
| `ota-notification` | OTA system email (new booking, cancellation) | Log only |
| `supplier` | Invoice, delivery, contractor | Log, flag if action needed |
| `needs-attention` | Group booking, complaint, modification, uncertain | Log, mark HIGH, operator handles |
| `phishing` | Failed sender verification | Log red flags, no action |
| `ignore` | Newsletter, spam, marketing | Minimal log |

## How It Runs

### Automatic (CronCreate)
- Fires every 15 min while Claude Code session is active
- Runs during your configured working hours
- `durable: true` — survives session restarts
- Auto-expires after 7 days — recreate during morning routine if needed

### Manual
- Say "process emails" or "check emails and handle them"
- Morning routine always catches up on anything missed overnight

### Requirements
- Laptop must be on AC power (won't sleep when plugged in)
- Claude Code session must be open (terminal can be backgrounded, screen can sleep)
- macOS display sleep is fine — CPU stays awake on AC power

## Sheet Structure

**Inbox tab:**

| Col | Header | Description |
|-----|--------|-------------|
| A | Timestamp | Email received time |
| B | Account | Inbox alias |
| C | From | Sender name + email |
| D | Subject | Email subject |
| E | Classification | See table above |
| F | Urgency | HIGH / NORMAL / LOW |
| G | Summary | 1-2 sentence summary |
| H | Action Taken | What the agent did |
| I | Draft Status | PENDING REVIEW / APPROVED / SENT / REJECTED / N/A |
| J | Gmail Message ID | For programmatic reference |
| K | Gmail Draft ID | If draft was created |
| L | Processed At | When agent processed this |

**Config tab:** `last_check_{account}` timestamps for dedup.

## Guardrails
- **NEVER send emails** — only create drafts. Operator approves during morning routine.
- **NEVER click links** in emails from unverified senders.
- **NEVER modify PMS reservations** without approval.
- All emails logged regardless of classification (full audit trail).

## Troubleshooting

| Issue | Fix |
|-------|-----|
| Emails not being processed | Check if CronCreate is active. Recreate if expired. |
| Sheet not updating | Check `gws_account.py {alias}` auth. Run manually to debug. |
| Missed overnight emails | Morning routine catches up automatically. |
| Bad classification | Review and refine the skill at `.claude/skills/email-processor/SKILL.md` |
| Token errors | Re-authenticate via `gws` CLI for the affected account. |
