# Booking Email Processing

## Objective
Monitor all configured inboxes for booking requests. Check room availability against the PMS (or its mirror). Create draft responses for the operator to review and send.

## Trigger
User says "check emails" (or similar).

## Accounts

Each inbox is referenced by a short alias matching the OAuth token file under `~/.config/gws/`. Configure aliases for whatever accounts you have:

| Alias   | Email                    | Token File                |
|---------|--------------------------|---------------------------|
| primary | {{INBOX_PRIMARY}}        | ~/.config/gws/primary.json |
| bookings | {{INBOX_BOOKINGS}}      | ~/.config/gws/bookings.json |
| rentals | {{INBOX_RENTALS}}        | ~/.config/gws/rentals.json |

## Steps

### Step 0: Determine check window
Read `.tmp/last_email_check.json` to get the last checked timestamp. Convert to Gmail date format (`YYYY/MM/DD`).
- If the file exists, use `q: "after:YYYY/MM/DD"` to filter messages to only those received since the last check.
- If the file doesn't exist, fall back to `q: "is:unread"` (safe default).
- **NEVER scan full email history** — this is expensive and slow. Only fetch incremental updates.

### Step 1: Triage all inboxes
For each account, fetch new emails since the last check:
```
python tools/gws_account.py {alias} -- gws gmail users messages list --params '{"userId": "me", "q": "after:YYYY/MM/DD is:unread", "maxResults": 50}'
```
If no new emails across all accounts, report "No new emails" and stop.

### Step 2: Read full email content
For each unread message that looks potentially booking-related (from subject/snippet):
```
python tools/gws_account.py {alias} -- gws gmail users messages get --params '{"userId": "me", "id": "{messageId}", "format": "full"}'
```

### Step 3: Classify (agent reasoning)
For each email, determine:
- **Booking request** — mentions dates, guests, rooms, or asks about availability
- **Follow-up** — references an existing booking or prior conversation
- **General inquiry** — questions about property, pricing, amenities, location
- **Not relevant** — spam, newsletters, operational/system emails

Only proceed with booking requests and follow-ups. Skip the rest.

### Step 4: Extract booking details (agent reasoning)
From each booking request, extract:
- **Dates**: check-in and check-out (or duration)
- **Guests**: adults + children
- **Room preferences**: bedding type, specific room categories, views, ground floor
- **Special requests**: extra beds, early check-in, late checkout, transfers, cot
- **Guest info**: name, email, phone
- **Language**: detect for response drafting

If dates are vague ("mid-July", "a week in August"), note this — ask for specifics in the response.

### Step 5: Check availability

**Specific dates** (guest provides check-in/check-out):
```
python tools/check_availability.py --start YYYY-MM-DD --end YYYY-MM-DD
```
Returns: available rooms (with names and types), occupied rooms (with guest/dates), alternatives if fully booked.

**Vague dates** ("when are you next free?", "anything in summer?"):
```
python tools/check_availability.py --next-available --after YYYY-MM-DD
python tools/check_availability.py --month YYYY-MM
```
Uses the availability mirror (synced daily from the PMS). Shows which room types are available and when, including contiguous date stretches.

**Dates not available** — use `--next-available` to find alternative dates to suggest.

### Step 6: Draft response (agent reasoning)
Create a reply draft in the **same inbox** that received the email:
```
python tools/create_draft_reply.py --account {alias} --message-id {messageId} --body '<html>' --html
```

This creates a **DRAFT only** — the operator reviews and sends manually.

See [Response Guidelines](#response-guidelines) below.

### Step 7: Add notes to the PMS (if applicable)
If the guest has an existing reservation and made special requests:
```
python tools/cloudbeds_notes.py --reservation-id {ID} --note "Email request: twin beds, early check-in"
```

### Step 8: Update last-checked timestamp
Write the current UTC timestamp to `.tmp/last_email_check.json`:
```json
{"last_checked": "2026-03-15T14:30:00Z"}
```
This ensures the next run only fetches emails received after this point.

### Step 9: Report summary
Present to the user:
- Emails checked per inbox (and time window: "since {last_checked}")
- Booking requests found
- Drafts created (inbox, subject, availability outcome)
- Special requests logged to the PMS
- Items needing manual attention (group bookings, vague dates, unusual requests)

## Response Guidelines

### Tone
- Warm, personal, like a boutique hotel owner writing directly
- Not corporate, not templated
- Use the spelling and phrasing the operator uses (configurable in `context/me.md`)
- First name basis after initial greeting
- Keep paragraphs short (2-3 sentences max)
- Mention specific room names — it makes the property feel personal
- Non-English emails: reply in the same language

### Sign-off
All emails signed with the operator's name and the hotel name (configured in `.env`).

### Available dates
- Confirm dates are available
- Mention which rooms would suit their party size and preferences
- Reference room features relevant to their request
- Soft call to action: "Shall I go ahead and hold these dates for you?"

### Dates not available
- Acknowledge their requested dates
- Brief explanation (booked, not over-apologetic)
- Suggest 1-2 alternative date ranges that ARE available
- "We do have availability from X to Y if those dates might work for you."

### Vague dates
- Thank them for their interest
- Ask for specific dates or narrower range
- Optionally mention general availability for the period

### Avoid
- "Thank you for reaching out"
- "I hope this email finds you well"
- Over-apologising
- Generic/corporate phrasing

## Edge Cases

| Scenario | Action |
|----------|--------|
| **Bedding / room type request** | Extract as special request. Match to room types. Mention in response. Log to the PMS. |
| **Vague dates** | Use `--next-available` or `--month` to check the calendar. Include available periods in the draft. Still ask for specific dates. |
| **"When are you next free?"** | Use `--next-available --after {today}`. List the first 2-3 available stretches per room type in the response. |
| **Group booking (5+ rooms / 10+ guests)** | Flag for manual attention. Draft created but pricing deferred. |
| **Long stay (14+ nights)** | Flag for manual attention. Mention extended stay rates may apply. |
| **Repeat guest** | Check the database `guests` table by email. Flag in summary so the operator can personalise. |
| **Multiple date options** | Run `check_availability.py` for each range. Present all results in one draft. |
| **Non-English email** | Draft response in same language. Sign-off matches. |

## Guardrails
- **NEVER send emails directly** — only create drafts
- **NEVER delete or modify existing emails**
- **NEVER expose API keys, tokens, or credentials** in email content
- Read availability data before making any availability claims
- PMS notes are additive (POST only, never overwrite)
