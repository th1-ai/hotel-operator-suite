# Skill: Booking Inquiry Responder

Answer a guest booking enquiry by checking availability and creating an email draft reply. Always drafts — never sends.

> **Template note:** Replace `{{INBOX_*}}`, `{{EMAIL_CLI}}`, `{{PMS_LOOKUP_TOOL}}`, `{{AVAILABILITY_TOOL}}`, `{{PMS_NOTES_TOOL}}`, `{{PMS_PROPERTY_ID}}`, `{{HOTEL_NAME}}`, `{{OPERATOR_NAME}}` and `{{CRM_TOOL}}` with the wrappers and identifiers your setup uses. See `README.md` for guidance.

## Trigger

Operator provides an email (pasted, forwarded, or from "check emails") that is a booking enquiry.

## Input

One of:
- **Pasted email** — the operator copies the email content directly
- **Email message context** — account alias + message ID from an inbox check
- **Verbal summary** — "someone asked about 4 nights in July for 2 adults and a child on the bookings inbox"

From the input, extract:
- `account` — which inbox. Ask if unclear.
- `message_id` — message ID. Null if email was pasted (no draft created, reply given as text).
- `guest_name`
- `guest_email`
- `guest_language` — detect from email content (en, fr, de, etc.)
- `check_in_date` — YYYY-MM-DD or null
- `check_out_date` — YYYY-MM-DD or null
- `dates_are_vague` — true if "mid-July", "a week in August", "when are you free?", etc.
- `adults` — int or null
- `children` — int or null
- `room_preferences` — twin beds, ground floor, view, specific room type, etc.
- `special_requests` — extra bed, cot, early check-in, late checkout, airport transfer, dietary needs

## Process

### 1. Fetch email thread context

**If we have a message_id**, always fetch the full thread first:
```bash
{{EMAIL_CLI}} {account} thread-get --message-id <message_id>
```

This shows the complete conversation history — what was actually sent (not just drafted). Read it carefully before drafting. Note:
- What has already been discussed or offered
- Whether this is a new conversation or an ongoing exchange
- Any commitments or information already given to the guest

If no message_id (email was pasted), skip this step and work from the pasted content only.

### 2. Look up guest in the PMS

```bash
{{PMS_LOOKUP_TOOL}} --email <guest_email>
```

This is the authoritative source for booking status. Use the result to set context:

| Status | What it means | How to treat them |
|--------|---------------|-------------------|
| `future` | Confirmed reservation, not yet arrived | **Follow-up** — they already have a booking. Reference their dates and reservation. |
| `current` | Currently checked in | **In-house guest** — answer as if they're at the property. |
| `past_only` | Stayed before, no upcoming booking | **Returning guest** — warm recognition, they know the property. |
| `none` | No record in the PMS | **New inquiry** — standard booking response flow. |

If status is `future` or `current`: extract the reservation ID for use later (logging special requests).

### 3. Classify

Determine the type — informed by thread history and PMS status:
- **Spam / phishing** — see spam detection below. **Do NOT draft a reply. Flag to the operator and stop.**
- **Booking request** — new inquiry asking about dates, rooms, availability, pricing (PMS status: `none` or `past_only`)
- **Follow-up** — references existing booking or prior conversation (PMS status: `future` or `current`, OR thread shows prior exchange)
- **General enquiry** — property info, amenities, directions, area questions
- **Needs attention** — group bookings (5+ rooms / 10+ guests), long stays (14+ nights), complaints, payment issues. **Stop here and flag to the operator.**

#### Spam / phishing detection

Before drafting any reply to a new sender, check for these red flags. If 2+ are present, classify as spam/phishing — **do not draft a reply**, just flag it.

| Red flag | Example |
|----------|---------|
| Vague, generic language with no specific dates or room details | "clarify certain points", "verify arrangements" |
| References amenities or services you don't offer | "spa", "pool bar", "golf course" (if you don't have them) |
| Random or disposable-looking email address | long random strings, throwaway domains |
| Not found in the PMS AND claims prior contact or arrangements | "previously requested special arrangements" |
| Asks to click a link, open an attachment, or move to another platform | "confirm here", "view booking", "contact me on WhatsApp" |
| Subject line reads like a scam template | "Assistance required to verify...", "Urgent action needed" |
| Sender domain doesn't match claimed identity | Claims to be from an OTA but sent from a gmail/random domain |

**When flagging spam, report:**
```
**Suspected spam/phishing** — {account} inbox
From: {sender name} <{email}>
Subject: {subject}
Red flags: {list the specific flags triggered}
Action: No draft created. Delete or ignore?
```

**Important:** If the PMS shows a confirmed future booking, do NOT treat the email as a new booking request, even if the email reads like one. The guest already booked — they may be following up on details.

### 4. Check availability (skip if guest has a confirmed future booking)

**If specific dates provided:**
```bash
{{AVAILABILITY_TOOL}} --start YYYY-MM-DD --end YYYY-MM-DD --format json
```
This calls the PMS API directly — authoritative source for exact dates.

**If requested dates are NOT available**, also run:
```bash
{{AVAILABILITY_TOOL}} --next-available --after YYYY-MM-DD --format json
```
To find alternative dates to suggest.

**If dates are vague** (e.g. "mid-July", "summer", "when are you free?"):
```bash
{{AVAILABILITY_TOOL}} --next-available --after YYYY-MM-DD --format json
{{AVAILABILITY_TOOL}} --month YYYY-MM --format json
```

**If multiple date options** — run availability for each range separately.

### 5. Draft the reply

Write the reply following the tone and content rules below. Output as HTML.

#### Tone rules
- Warm, personal — like a boutique hotel owner writing directly
- NOT corporate, NOT templated
- British English ("enquiry" not "inquiry", "favourite" not "favorite") — adjust to your operator's preference
- First name basis after initial greeting
- Short paragraphs (2-3 sentences max)
- Mention specific room names and features relevant to their request
- Give insider tips about your area when natural
- Make the guest feel like the only person that matters
- Be proactive — anticipate needs they didn't mention

#### Language
- Reply in the same language as the guest's email
- French: use "vous" (formal)
- Sign-off is always in English (or match operator preference)

#### Content by scenario

**Dates available:**
- Confirm dates are available
- Recommend specific rooms that suit their party size and preferences
- **Quote the per-night price as per-night** — many availability tools return both `rate_per_night` and `rate_total`. Be explicit about which one you're quoting.
- Include a personal recommendation: "My personal favourite would be X because..."
- Reference room features relevant to their request (view, bed config, size)
- Soft CTA: "Shall I go ahead and hold these dates for you?"

**Dates NOT available:**
- Acknowledge their requested dates without over-apologising
- Brief explanation: "Those dates are unfortunately already booked"
- Suggest 1-2 alternative date ranges that ARE available (from the next-available check)
- "We do have availability from X to Y if those dates might work for you."

**Vague dates:**
- Thank them for their interest
- Share what's available for their approximate period (from month/next-available check)
- Ask for specific dates to confirm: "If you could let me know your preferred dates, I can check exactly what we have."

**General enquiry (no dates):**
- Answer their question directly
- Offer to check availability if they share dates
- Include relevant property info

#### Phrases to avoid
- "Thank you for reaching out"
- "I hope this email finds you well"
- "We regret to inform you"
- "Dear Sir/Madam"
- Over-apologising

#### Sign-off (default)
```
Best regards,
{{OPERATOR_NAME}}
{{HOTEL_NAME}}
```

### 6. Create email draft

**If we have a message_id** (came from an inbox check):
```bash
{{DRAFT_REPLY_TOOL}} --account {account} --message-id <message_id> --body '<html_body>' --html
```
This creates a properly threaded draft.

**If email was pasted** (no message_id): present the draft as formatted text for the operator to copy. Mention which account to send from.

### 7. Log special requests to the PMS

If the guest has an existing reservation AND made special requests (bed type, early check-in, dietary, etc.):
```bash
{{PMS_NOTES_TOOL}} --reservation-id <RES_ID> --note "Email request: {details}"
```

### 8. Report to the operator

Present a short summary:

```
**<Guest>** — {account} inbox
PMS: {future (arrives YYYY-MM-DD) / current (in house) / past guest / new inquiry}
Dates: {check-in} to {check-out} ({nights} nights)
Guests: {adults} adults, {children} children
Request: {one-line summary}
Availability: {available / not available / vague dates / n/a — existing booking}
Action: Draft created in {account} | Needs attention: {reason}
```

If there are special requests or items needing attention, list them.

### 9. Update CRM Pipeline

After the draft is approved and sent, update the lead pipeline:

```bash
# Check if lead exists
{{CRM_TOOL}} get-lead --email <guest_email> --format json

# If no lead exists (and this is a new inquiry), add one
{{CRM_TOOL}} add-lead --name "<guest_name>" --email "<guest_email>" --source "{account}-inbox" \
  --dates "{check_in} to {check_out}" --guests "{adults}A {children}C" \
  --room "{room_preference}" --thread "{thread_id}" --value <estimated_value>

# When the draft is sent (approved by the operator), update status to REPLIED
{{CRM_TOOL}} update-status --email <guest_email> --status REPLIED
```

The estimated value is based on availability rates for the dates, or estimated by room type multiplied by nights.

## OTA Relay Messages (VRBO, Booking.com, etc.)

Guest messages relayed through OTAs (e.g. `sender@messages.homeaway.com`, `noreply-messaging@booking.com`) require extra context-gathering because:
- The guest almost certainly has an **existing booking** — OTA messaging channels are tied to reservations
- The message may be a **modification, cancellation, or follow-up** — not a new enquiry
- Previous drafts without this context will be wrong (e.g. saying "dates are booked" when the guest already has the booking)

### How to identify OTA relay emails

| OTA | Sender pattern |
|-----|---------------|
| VRBO / HomeAway | `sender@messages.homeaway.com` |
| Booking.com | `noreply-messaging@booking.com`, `*@guest.booking.com` |
| Expedia / Hotels.com | `*@messages.expedia.com` |

### Mandatory steps for OTA relay messages

**Before drafting ANY reply:**

1. **Get full thread history** — fetch the complete thread, not just the latest message:
   ```bash
   {{EMAIL_CLI}} {account} thread-get --id <threadId>
   ```

2. **Search for ALL past messages from this guest** — there may be multiple threads:
   ```bash
   {{EMAIL_CLI}} {account} messages-list --query "from:<sender_email> <guest_name>"
   ```
   Read the most recent threads to build full context of the relationship.

3. **Look up the guest in the PMS** — check by name (OTA relay emails don't use the guest's real email):
   ```bash
   {{PMS_LOOKUP_TOOL}} --name "<guest_name>"
   ```
   Or search reservations by date range if the email mentions dates.

4. **Classify the request type** based on all gathered context:

   | Request type | Indicators | Response approach |
   |-------------|-----------|-------------------|
   | **Modification** | "change dates", "shorten", "extend", "different room" | Confirm whether you can accommodate, update booking |
   | **Cancellation** | "cancel", "won't be able to make it", "refund" | Check cancellation policy, flag to the operator if financial implications |
   | **Pre-arrival question** | "what time check-in", "directions", "parking" | Answer directly with property info |
   | **Special request** | "early check-in", "extra bed", "birthday" | Confirm and log to the PMS notes |
   | **New enquiry on existing booking** | Adding nights, asking about an upgrade | Check availability for the additional dates |

5. **Draft the reply** with full context — reference their existing booking dates, acknowledge their history, and answer what they actually asked.

### Common mistakes to avoid

- **NEVER say "those dates are booked"** if the guest already has a reservation for those dates
- **NEVER treat an OTA message as a new booking enquiry** without checking the PMS first
- **NEVER draft a reply based only on the latest message** — always read the full thread
- **If a guest asks to modify a booking, the operator may need to action this on the OTA platform** — flag this clearly

## Creating a Reservation

When the operator confirms a booking should be created (guest has confirmed, walk-in, or phone booking):

### Using the API

```bash
{{PMS_RESERVATION_TOOL}} create \
  --property-id "{{PMS_PROPERTY_ID}}" \
  --start-date YYYY-MM-DD --end-date YYYY-MM-DD \
  --first-name "First" --last-name "Last" \
  --country "GB" \
  --email "guest@email.com" \
  --rooms '[{"roomTypeID": "<room_type_id>", "quantity": 1}]' \
  --adults 2 --children 0 \
  --payment-method credit \
  --send-confirmation false
```

Field semantics depend on your PMS — adapt to whatever wrapper you build around its create-reservation endpoint.

### Important notes

- **Country codes** must be 2-letter ISO (GB, FR, US, DE, etc.) for most PMSes
- **After creation**, rooms may be unassigned — assign them to specific room numbers if needed
- **Always confirm with the operator** before creating a reservation (guardrails)
- The API typically returns the reservation ID, total, and room breakdown
- Only auto-send a confirmation email if the operator explicitly asks

### After creating

1. Report the reservation ID, rooms, and total to the operator
2. Assign rooms if specific room numbers are known
3. Add any guest notes
4. Update the CRM pipeline if the lead came from an inquiry

## Edge Cases

| Scenario | Action |
|----------|--------|
| Group booking (5+ rooms / 10+ guests) | Flag for the operator. Create draft but note pricing needs manual review. |
| Long stay (14+ nights) | Flag for the operator. Mention extended-stay rates may apply. |
| Twin beds / bed type request | Extract as special request. Match to room types that offer it. Mention in reply. Log to the PMS if reservation exists. |
| "When are you next free?" | Run `--next-available --after {today}`. List first 2-3 available stretches per room type. |
| Multiple date options from the guest | Run availability for each range. Present all results in one draft. |
| Non-English email | Draft in same language. Sign-off can stay English. |
| Repeat guest | Note in summary. The operator may want to add a personal touch. |
| No dates, no room preference | Answer what was asked. Invite them to share dates. |
| Whole-property rental enquiry | Check if all rooms are free for the dates. Price at current whole-property rate. |

## Guardrails

- **NEVER send emails** — only create drafts
- **NEVER delete or modify existing emails**
- **NEVER expose API keys or credentials** in email content or logs
- **NEVER fabricate availability** — always check first
- **PMS notes are additive** — POST only, never overwrite
- If the PMS API fails, say so — don't guess at availability
