# Skill: Agent Price Notification

Notify partner rental agencies when pricing, availability, or terms change at your hotel/villa.

> **Template note:** Replace `{{INBOX_PRIMARY}}`, `{{EMAIL_CLI}}`, `{{SHEET_ID_PARTNERS}}`, `{{PARTNER_AGENT_EMAILS}}` and `{{PMS_RATES_TOOL}}` with the values for your setup. See [README.md](../../../README.md#customising) for guidance.

## Trigger

User says "notify agents about price change", "update agents", "send rate update to partners", or any time a pricing or availability decision is made that requires agent notification.

## Context

A property that distributes through multiple partner agencies (private villa agents, luxury rental marketplaces, OTAs that work on a personal-relationship basis) needs to keep all of them in sync. When pricing or terms change, **every agency must be notified at the same time** so no one gets a head-start. This is a fairness/business principle — treat it as non-negotiable.

Examples of partner agencies you might configure (these are illustrative, not the agent's preset list — set your own):

- Private villa agents (regional specialists)
- Luxury rental marketplaces
- Curated travel collections
- Family- or kid-focused rental platforms
- Generalist OTAs that handle whole-property bookings

Configure your list in `{{SHEET_ID_PARTNERS}}` or `{{PARTNER_AGENT_EMAILS}}`.

## Agent Contact List

**Source:** A Google Sheet (recommended) or an env-var list.

- **Sheet ID:** `{{SHEET_ID_PARTNERS}}` — one row per agent: Name, Email, Notes/Terms, Preferred language.
- **Or:** `{{PARTNER_AGENT_EMAILS}}` — comma-separated emails for a quick start.
- **Sending account:** `{{INBOX_PRIMARY}}`

If the source is empty, ask the operator to populate it before proceeding. Never send to a partial list.

## Process

### 1. Read agent contacts

If using a Sheet:

```bash
{{EMAIL_CLI}} sheets spreadsheets values get \
  --params '{"spreadsheetId": "{{SHEET_ID_PARTNERS}}", "range": "Sheet1!A1:Z200"}'
```

Look for rows tagged as "agent" (or whatever column convention you use). Extract name, email, preferred language, and any commission/terms notes.

### 2. Draft notification email

Write a short, professional, partnership-toned email that includes:

- The change being made (new rate, new availability window, new terms)
- Effective date
- Any conditions (minimum stay, booking window, blackout dates)
- Updated rate card if applicable
- A clear line inviting them to promote the new rates to their clients

**Tone:** Professional, partnership-oriented. These are business partners, not guests.

**Language:** Default to English. If a contact's preferred language column says otherwise, draft in that language.

### 3. Create individual drafts

Create a **separate Gmail draft for each agency** (do not BCC — every email should be personalised with the contact's name and any agency-specific notes):

```bash
{{EMAIL_CLI}} drafts create \
  --account {{INBOX_PRIMARY}} \
  --to "<agency_email>" \
  --subject "<subject>" \
  --html-body "<html_body>"
```

Or, if your `{{EMAIL_CLI}}` exposes a higher-level wrapper:

```bash
<your_create_draft_tool> --account {{INBOX_PRIMARY}} --to "<agency_email>" --html-body "<html_body>"
```

### 4. Attach a rate snapshot (optional)

If the change is a rate change, pull a fresh rate card from the PMS so the email contains the most current data:

```bash
{{PMS_RATES_TOOL}} --snapshot --format html
```

Paste the HTML table into each draft.

### 5. Present to the operator for review

Show all drafts before any are sent. List:

- Agency name
- Email
- Key message (one line)
- Any personalisation applied
- Language

## Guardrails

- **Never send directly** — always create drafts for review.
- **Notify all agencies simultaneously** — no preferential treatment, no staggered sends.
- **Always use HTML** for email formatting.
- **Always include the effective date.**
- If the agency list is incomplete, flag it and stop — do not send to a partial list.
