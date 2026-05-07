# Skill: CRM Lead Pipeline

Manage the lead pipeline — check for stale leads, draft follow-ups, match bookings, and report on funnel metrics.

> **Template note:** Replace `{{SHEET_ID_LEADS}}`, `{{INBOX_*}}`, `{{EMAIL_CLI}}`, `{{PMS_*}}` and `{{CRM_TOOL}}` with the values for your setup. See the README for guidance.

## Trigger

- User says "pipeline", "leads", "CRM", "follow-ups", "lead status", "show me leads"
- Called by a morning-routine agent (lead-status section)
- Called by an email-processor agent after classifying booking inquiries
- Scheduled afternoon check (e.g. RemoteTrigger at 14:00 CET)

## Pipeline Sheet

**Sheet ID:** `{{SHEET_ID_LEADS}}`

**Pipeline tab columns:**

`Lead ID | Created | Guest Name | Email | Phone | Source | Dates Requested | Nights | Guests | Room Interest | Est. Value | Status | Last Activity | Next Follow-up | Follow-up Count | Notes | PMS Reservation ID | Email Thread ID | Closed Reason | Assigned To`

**Status lifecycle:**

```
NEW -> REPLIED -> FOLLOW_UP_DUE -> FOLLOW_UP_SENT -> NEGOTIATING -> BOOKED
                                                                 -> LOST / STALE
BOOKED -> PRE_ARRIVAL -> CHECKED_IN -> CHECKED_OUT -> POST_STAY
```

## Process

### 1. Check for Stale Leads

```bash
{{CRM_TOOL}} check-stale --format json
```

This finds leads in REPLIED or FOLLOW_UP_SENT status where enough time has elapsed:

- If follow-up count < max (default 2): sets status to `FOLLOW_UP_DUE`
- If follow-up count >= max and > stale_days (default 14): sets status to `STALE`

### 2. Draft Follow-up Emails

For each lead now in `FOLLOW_UP_DUE` status:

**Get the lead details:**

```bash
{{CRM_TOOL}} get-lead --lead-id {lead_id} --format json
```

**Draft the follow-up email** using the Email Thread ID to thread the reply:

- **Follow-up #1** (`follow_up_count = 0`): Warm, helpful check-in. Example tone: *"Just wanted to follow up on your inquiry about [dates]. Happy to help if you have any questions about the property or availability."*
- **Follow-up #2** (`follow_up_count = 1`): Gentle last-chance. Example tone: *"Wanted to make sure you saw my earlier message. We'd love to host you. If your plans have changed, no worries at all — just let me know."*

**Create the draft (threaded reply):**

```bash
{{EMAIL_CLI}} drafts create \
  --account {account} \
  --thread-id {email_thread_id} \
  --html-body "{html_body}"
```

**IMPORTANT:** Always present the draft to the operator for approval before sending. Never send automatically.

### 3. After Draft Approved and Sent

Update the lead status:

```bash
{{CRM_TOOL}} update-status --lead-id {lead_id} --status FOLLOW_UP_SENT
```

### 4. Check for Booking Conversions

```bash
{{CRM_TOOL}} check-bookings --format json
```

This matches active leads (NEW, REPLIED, FOLLOW_UP_DUE, FOLLOW_UP_SENT, NEGOTIATING) against PMS reservations by email. If a matching future/current reservation is found, the lead is automatically converted to BOOKED.

The match query uses `{{PMS_LOOKUP_TOOL}}`:

```bash
{{PMS_LOOKUP_TOOL}} --email "<lead_email>"
```

### 5. Advance Post-Booking Lifecycle

```bash
{{CRM_TOOL}} check-lifecycle --format json
```

Advances `BOOKED -> PRE_ARRIVAL -> CHECKED_IN -> CHECKED_OUT -> POST_STAY` based on PMS reservation status and dates.

### 6. Pipeline Summary

```bash
{{CRM_TOOL}} summary --format json
```

Reports: active leads, pipeline value, conversion rate, follow-ups due, recent conversions/losses.

## Manual Operations

When the operator asks to:

- **"Show me the pipeline"** / **"lead status"**: run `summary`
- **"Mark X as lost"**: run `update-status --email {email} --status LOST --reason "{reason}"`
- **"Add a lead for Y"**: run `add-lead` with provided details
- **"What happened to the inquiry from Z?"**: run `get-lead --email {email}`

## Follow-up Email Rules

- Use the same account that received the original inquiry. Map the Source field to an inbox env var:
  - `bookings-inbox` → `{{INBOX_BOOKINGS}}`
  - `rentals-inbox` → `{{INBOX_RENTALS}}`
  - `primary-inbox` → `{{INBOX_PRIMARY}}`
- Always thread the reply to the original conversation (use the Email Thread ID).
- Warm, personal tone — not pushy. Boutique-property energy, not sales-team energy.
- Avoid em-dashes if the original inquiry didn't use them — match the operator's style.
- Always present to the operator for approval before sending.
- Reply in the guest's language if the original inquiry was not in English.

## Config

Configurable via the `Config` tab in the Pipeline sheet:

- `follow_up_hours`: hours before flagging a replied lead (default: 72)
- `stale_days`: days before marking a lead as stale (default: 14)
- `max_follow_ups`: maximum follow-up attempts before giving up (default: 2)
