# Arrival Time Check — Weekly Workflow

## Purpose

Ensure all guests arriving in the next 7 days have communicated their estimated arrival time. Allows the team to plan room preparation, key handoff for late arrivals, and staffing.

## When to Run

Weekly, typically Monday morning as part of weekly prep. Can also be run mid-week for last-minute bookings.

## Prerequisites

- PMS API credentials in `.env`
- Gmail OAuth tokens for sending account in `~/.config/gws/`
- Python venv at `.venv/`

## Steps

### 1. Check arrival times

```bash
.venv/bin/python3 tools/check_arrival_times.py --days 7 --format json
```

For each confirmed/not-confirmed reservation checking in within 7 days:
1. Calls the PMS reservation lookup to check the arrival-time field
2. Parses reservation notes for time patterns (multi-language)
3. Flags reservations with no arrival time

### 2. Review results

Tool outputs:
- Summary counts (total arrivals, with/without arrival time)
- Per-reservation details with source of arrival time if found
- Email classification (direct, OTA relay, missing)

### 3. Draft emails for missing arrival times

For each guest with a direct email and no arrival time:

```bash
.venv/bin/python3 tools/create_draft_email.py \
  --account {{INBOX_BOOKINGS_ALIAS}} \
  --to "guest@example.com" \
  --subject "Your upcoming stay at {{HOTEL_NAME}}" \
  --body "<p>...</p>" \
  --html
```

For OTA relay emails: request arrival time via the OTA platform directly.

### 4. Review and send

Open Gmail (the configured sending inbox) and review each draft before sending.

### 5. Log (optional)

After sending, add a note to the PMS reservation:

```bash
.venv/bin/python3 tools/cloudbeds_notes.py \
  --reservation-id {ID} \
  --note "Arrival time email sent {date}"
```

## Notes

- The tool auto-discovers arrival-time field names from the PMS API response (logs to stderr on first run)
- Notes parsing handles multi-language time expressions
- Rate limit: 1 API call per reservation. At 4 calls/sec, 15 reservations take ~4 seconds
- Default sending account: configurable in `.env`

## Related

- `tools/guests_of_week.py` — Guest research report
- `tools/create_draft_reply.py` — Reply to existing email threads
- `.claude/skills/arrival-time-check/SKILL.md` — Claude Code skill definition
