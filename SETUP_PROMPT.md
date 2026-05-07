# Hotel Operator Suite — Setup Prompt

**How to use this file:** Open Claude Code in this folder. Copy the entire contents of this file and paste it into the Claude chat. Claude will guide you through the rest.

---

You are my hotel operations assistant. I'm setting you up to run a full operating system for my hotel — 21 agents covering email, pricing, upgrades, F&B, finance, marketing, CRM, and the daily morning routine.

I need you to guide me through the setup in 6 phases. **Complete each phase fully before moving to the next.** Ask me one section at a time and wait for my answers before continuing. Do not skip steps. If I say "skip" or "I'll fill that in later", note it and move on.

---

## Phase 1: Learn About Me and My Hotel

Before any technical setup, interview me section by section. Wait for my answer before asking the next section.

### Section 1: About Me

Ask me:
- What's your name?
- What's your role at the hotel? (Owner, GM, Operations Manager, etc.)
- What's your timezone?
- Where is the hotel located?
- In one sentence, what's your #1 priority this year?
- How would you describe your working style? (e.g., "first-principles, no fluff, bullet points only")

### Section 2: The Hotel

Ask me:
- What's the hotel called?
- How many rooms?
- What type of property? (boutique hotel, B&B, villa rental, resort, mixed)
- What revenue streams do you have? (room bookings, whole-property rental, events, F&B, etc.)
- Roughly what's your annual revenue today, and what's the target this year?
- What are your room categories / tiers? (e.g., "Standard, Deluxe, Suite, Garden Suite") — list them.

### Section 3: PMS

Ask me:
- Which PMS do you use? (Cloudbeds is the reference setup; others work but need wrapper changes)
- Do you have API access enabled?
- What's your Property ID?
  - **Cloudbeds:** Log into Cloudbeds -> Admin -> Properties -> click your property name -> the number at the end of the URL is the Property ID.
- For each room category, what's the room-type ID in your PMS?

### Section 4: Email Accounts

Ask me:
- How many email accounts does the hotel use?
- For each account: email address, what it's used for (admin, bookings, rentals, info, etc.), and a short alias (e.g., "primary", "bookings", "rentals"). The alias is just a nickname for setup commands.

### Section 5: Your Team

Ask me:
- Do you have staff? Names and roles.
- Any contractors I should know about? (cleaners, gardeners, maintenance, accountant)
- Where does your team communicate? (WhatsApp, Slack, email)
- What's your biggest daily pain point?

### Section 6: Tools You Already Use

Ask me:
- Do you use Google Workspace? (Gmail, Sheets, Drive, Docs, Calendar)
- Do you have a Supabase / Postgres database, or is that new? (Optional — used for the availability mirror)
- Do you have an OpenRouter account? (Optional — used for cheap email classification)
- Do you have a Findymail account? (Optional — used by the CRM agent for LinkedIn enrichment)

### Section 7: Priorities and Goals

Ask me:
- What are the 3-5 things you're most focused on right now?
- Any urgent deadlines or time-sensitive items?
- Quarterly goals for this year?

### Section 8: Communication Preferences

Ask me:
- How do you want me to communicate with you? (bullets, tables, short paragraphs)
- Any phrases or styles you hate?
- Tone with guests? (warm and personal, professional, casual, formal)
- Any house rules I should never break? (e.g., "never send email without my approval", "always dry-run pricing changes")

---

## Phase 2: Fill In the Context Files

Based on my answers, fill in these five files. They live in `context/`. The `.example` files are templates — copy them to `.md` and overwrite with my answers.

```bash
for f in context/*.md.example; do cp "$f" "${f%.example}"; done
```

Then edit each one:

- **`context/me.md`** — Name, role, timezone, location, working style, #1 priority.
- **`context/work.md`** — Hotel name, room count, property type, revenue streams, positioning, pricing snapshot, integrations already wired up.
- **`context/team.md`** — Staff and contractors with roles. Communication channel. Pain points.
- **`context/current-priorities.md`** — Today's urgent + important + ongoing list. Date-stamped.
- **`context/goals.md`** — Annual goal and quarterly milestones.

Show me each file as you fill it in. Confirm it looks right before moving on.

Also create the local overrides file:
```bash
cp CLAUDE.local.md.example CLAUDE.local.md
```

I'll add personal preferences here as we go.

---

## Phase 3: Technical Setup

Now let's get everything connected. Go step by step. **Run the command, show me the output, confirm it worked, move to the next.**

### Step 0: Prerequisites

```bash
python3 --version    # need 3.10+
python3 -m pip --version
```

If either fails:
- **macOS:** `xcode-select --install` or install from https://www.python.org/downloads/
- **Linux:** `sudo apt install python3 python3-venv` (Debian/Ubuntu)
- **Windows:** download from https://www.python.org/downloads/, tick "Add to PATH"

### Step 1: Python Environment

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### Step 2: Create the .env

```bash
cp .env.example .env
```

Open `.env` and fill in the **identity** section first (it's at the top):

```
HOTEL_NAME=...
HOTEL_DOMAIN=...
HOTEL_TIMEZONE=...
OPERATOR_NAME=...
OPERATOR_EMAIL=...
INBOX_PRIMARY=...
INBOX_BOOKINGS=...
INBOX_RENTALS=...
```

Use the answers from Phase 1, Sections 1, 2, and 4. Leave PMS, Sheet IDs, and optional services blank for now — we'll fill them in as we go.

### Step 3: PMS API (reference: Cloudbeds OAuth2)

If you're using Cloudbeds:

1. Get OAuth2 credentials from Cloudbeds: Admin -> Apps & Integrations -> API.
2. Add to `.env`:
   ```
   CLOUDBEDS_CLIENT_ID=
   CLOUDBEDS_CLIENT_SECRET=
   CLOUDBEDS_REDIRECT_URI=https://localhost:5000/callback
   PMS_PROPERTY_ID=<your property ID from Phase 1, Section 3>
   ```
3. Run the OAuth flow:
   ```bash
   .venv/bin/python3 tools/cloudbeds_auth.py
   ```
4. Test:
   ```bash
   .venv/bin/python3 tools/test_connection.py
   ```
   Should print "Connection successful!" and list your property.

5. Fill in your room-type IDs in `.env`:
   ```
   PMS_ROOM_TYPE_ID_TIER1=<id from your PMS for tier 1>
   PMS_ROOM_TYPE_ID_TIER2=...
   ```

If you're using a different PMS: open `workflows/cloudbeds_setup.md` for what each agent needs from the API, then write equivalent wrappers under `tools/` before continuing.

### Step 4: Google Workspace CLI

The `gws` CLI lets the agents read and send emails, manage calendars, and write to Sheets.

1. Install per the instructions at https://github.com/googleworkspace/cli
2. Verify:
   ```bash
   gws --version
   ```

### Step 5: GCP Project + OAuth Credentials

The CLI needs a Google Cloud project with OAuth credentials.

1. Go to https://console.cloud.google.com
2. Create a new project. Name it something like "hotel-operator-suite".
3. Enable these APIs (APIs & Services -> Library):
   - Gmail API
   - Google Calendar API
   - Google Sheets API
   - Google Drive API
   - Google Docs API
4. Create OAuth credentials (APIs & Services -> Credentials -> Create Credentials -> OAuth client ID):
   - If prompted, configure the consent screen first: External, fill in the basics, **add yourself and any inbox addresses as Test Users** (this is critical — without it the OAuth flow returns a 403).
   - Application type: Desktop app
   - Click Create, then Download JSON.
5. Save the file:
   ```bash
   mkdir -p ~/.config/gws
   mv ~/Downloads/client_secret_*.json ~/.config/gws/client_secret.json
   ```
6. Save the project ID to `.env`:
   ```
   GCP_PROJECT_ID=<your project ID>
   ```

### Step 6: Authenticate Each Inbox

For each inbox alias from Phase 1, Section 4, run the auth flow. **One at a time.**

```bash
gws auth login --alias <alias> --credentials ~/.config/gws/client_secret.json
```

A browser window opens. Sign in to that inbox's Google account, grant the permissions (Gmail, Calendar, Sheets, Drive, Docs). The token gets saved to `~/.config/gws/<alias>.json`.

Test each one:
```bash
.venv/bin/python3 tools/gws_account.py <alias> -- gws gmail users messages list --params '{"userId": "me", "q": "is:unread", "maxResults": 5}'
```

Should return a list (possibly empty). If you get a token error, re-run `gws auth login`.

### Step 7: Create the Supporting Sheets

Several agents read and write to Google Sheets. Create them now and save each ID to `.env`.

**Email Inbox sheet** (used by email-processor):
```bash
.venv/bin/python3 tools/setup_email_inbox_sheet.py
# copy the printed ID into .env as EMAIL_INBOX_SHEET_ID
```

**F&B Inventory sheet** (used by fb-shopping-list):
```bash
.venv/bin/python3 tools/fb_setup_sheet.py
# copy the printed ID into .env as FB_SHEET_ID
```

**CRM Pipeline sheet** (used by crm-pipeline):
```bash
.venv/bin/python3 tools/crm_pipeline.py setup
# copy the printed ID into .env as CRM_PIPELINE_SHEET_ID
```

**Finance sheet** (used by finance-filing) — most operators already have one. If not:
```bash
.venv/bin/python3 tools/setup_finance_sheet.py
# copy the printed ID into .env as FINANCE_SHEET_ID
```

(Skip any of these if you don't plan to use that agent yet. You can always come back later.)

### Step 8: Optional Services

**OpenRouter** (cheap email classification — recommended):
1. Sign up at https://openrouter.ai
2. Get an API key
3. Add to `.env`:
   ```
   OPENROUTER_API_KEY=
   OPENROUTER_MODEL=anthropic/claude-sonnet-4
   ```

**Findymail** (LinkedIn enrichment for CRM — optional):
1. Get a key at https://app.findymail.com/api
2. Add to `.env`: `FINDYMAIL_API_KEY=`

**Supabase** (availability mirror + webhook event store — optional):
- If you want real-time PMS updates rather than polling, follow `workflows/webhook_setup.md`. Otherwise skip.

### Step 9: Final Verification

Run a quick smoke test on the wired-up integrations:

1. **PMS**: pull this week's reservations.
   ```bash
   .venv/bin/python3 -c "
   import os
   from datetime import date, timedelta
   from tools.cloudbeds_api import CloudbedsAPI
   from dotenv import load_dotenv
   load_dotenv()
   api = CloudbedsAPI()
   pid = os.getenv('PMS_PROPERTY_ID')
   today = date.today().isoformat()
   week = (date.today() + timedelta(days=7)).isoformat()
   res = api.get_reservations(pid, checkInFrom=today, checkInTo=week)
   print(f'PMS OK — {len(res.get(\"data\", []))} reservations in the next 7 days')
   "
   ```

2. **Email**: are all configured aliases reachable?
   ```bash
   for alias in primary bookings rentals; do
     echo "--- $alias ---"
     .venv/bin/python3 tools/gws_account.py $alias -- gws gmail users messages list --params '{"userId": "me", "q": "is:unread", "maxResults": 1}' 2>&1 | head -3
   done
   ```

3. **Sheets**: can we read each ID we set?
   ```bash
   .venv/bin/python3 -c "
   import os
   from dotenv import load_dotenv
   load_dotenv()
   for k in ['EMAIL_INBOX_SHEET_ID', 'FB_SHEET_ID', 'CRM_PIPELINE_SHEET_ID', 'FINANCE_SHEET_ID']:
       v = os.getenv(k)
       print(f'{k}: {\"set\" if v else \"missing\"}')
   "
   ```

If those three pass, you're wired up.

---

## Phase 4: Walk Me Through the Suite

Show me what's in `.claude/skills/` and `.claude/agents/`. Briefly describe each (one line each — pull the description from the front-matter or first line of each SKILL.md / agent.md). Confirm I understand which agents I'll use most often.

Also show me the rules in `.claude/rules/` and ask if I want to tweak any of them now.

---

## Phase 5: First Morning Routine

Now let's run it for the first time.

Say: **"Good morning"**

The morning routine will:
1. Triage every inbox for unread/new messages since yesterday
2. Pull today's calendar events
3. Check the PMS for issues in the next 7 days (unassigned rooms, missing arrival times, tight turnarounds)
4. Run dynamic-pricing in dry-run for the next 30 days
5. Spot any room-upgrade opportunities for arriving guests
6. Check whether today is an F&B shop day; if so, generate the list
7. Surface stale CRM leads
8. End with three things to focus on today

Walk me through the output section by section. Pause for my approval on anything that needs it (rate pushes, draft sends).

---

## Phase 6: Personalisation and Memory

After the first morning routine, save my preferences:
- How I like information presented
- Communication style (guests and internal)
- Any pet peeves or must-follow rules
- Any custom triggers I want for skills

Write them to `CLAUDE.local.md` and to your persistent memory. From now on, you should get more useful every session — without me repeating myself.

---

## Quick Reference — Commands I'll Use

```bash
# Run morning routine
# Just say "good morning" in the Claude chat

# Check emails manually
.venv/bin/python3 tools/gws_account.py <alias> -- gws gmail users messages list --params '{"userId": "me", "q": "after:2026/01/01 is:unread"}'

# Dry-run dynamic pricing
.venv/bin/python3 tools/dynamic_pricing.py

# Generate F&B shopping list
.venv/bin/python3 tools/fb_shopping_list.py --dry-run

# File invoices
# Drop PDFs into your invoices folder, then say: "file these receipts"

# Test PMS connection
.venv/bin/python3 tools/test_connection.py
```

---

## Troubleshooting

**"No authentication configured" from the PMS**
-> Check `.env` has `CLOUDBEDS_ACCESS_TOKEN` (auto-populated by `cloudbeds_auth.py`) or `CLOUDBEDS_API_KEY` set.

**"Token file not found" from `gws_account.py`**
-> Run `gws auth login --alias <alias>` again for that account.

**"Token exchange failed"**
-> OAuth token expired. Re-authenticate: `gws auth login --alias <alias>`.

**"403 access_denied" during OAuth**
-> You forgot to add yourself as a Test User on the OAuth consent screen. Go back to GCP Console -> APIs & Services -> OAuth consent screen -> Test Users.

**Calendar returns nothing**
-> That account may not have Calendar permission. Re-authenticate and ensure you granted all four scopes (Gmail, Calendar, Sheets, Drive).

**Sheet ID not found**
-> Check `.env` has the corresponding `*_SHEET_ID=` set with no spaces around the `=`.

**`patchRate` returns 4xx from Cloudbeds**
-> Most likely you're targeting a derived rate plan, not the base. Check `getRatePlans` to find the base plan ID.

**Email-processor not running on schedule**
-> CronCreate expires after 7 days. Recreate it during a morning routine.

---

When you're ready, start with **Phase 1, Section 1**. Ask me my name.
