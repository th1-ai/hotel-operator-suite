# Hotel Operator Suite

A complete Claude Code operator suite for boutique hotels. 21 agents that handle email triage, dynamic pricing, room upgrades, finance filing, F&B, marketing, CRM, and the daily morning routine that ties it all together.

Built on the **WAT framework** (Workflows, Agents, Tools): probabilistic AI handles reasoning, deterministic Python handles execution. The reference setup is a small boutique property running Cloudbeds + Google Workspace, but every agent is designed to be PMS-agnostic via placeholders in `.env` and `context/`.

After setup, just say **"good morning"** in Claude Code.

---

## What it does each morning

1. **Triages every inbox** — reads all configured email accounts, classifies each message (booking inquiry, OTA notification, supplier, urgent, ignorable, phishing), surfaces action items first, and drafts replies for you to approve.
2. **Sweeps your PMS** — pulls upcoming reservations, flags unassigned rooms, unconfirmed bookings, tight same-day turnarounds, and missing arrival times.
3. **Reviews your calendar** — check-ins, check-outs, deliveries, contractor visits, anything scheduled for today.
4. **Proposes pricing moves** — last-minute rate drops and MLOS overrides for the next 30 days. Dry-run first; you approve before anything is pushed back to the PMS.
5. **Spots upgrade opportunities** — guests arriving into a category with empty rooms one tier up. Drafts the offer; if accepted, executes the charge, room move, and confirmation reply.
6. **Generates the F&B shopping list** — pulls guest counts from the PMS, multiplies by per-guest consumption rates, subtracts what's on hand, and writes the list to your inventory sheet.
7. **Drafts pre-arrival outreach** — for premium bookings, generates a warm personal welcome message a few days before check-in.
8. **Updates the CRM pipeline** — every email becomes a lead row; stale leads get follow-up drafts; bookings get matched back automatically.
9. **Files invoices and receipts** — drop a PDF into your invoices folder, the agent reads it, names it, files it to Drive, and logs it to your finances sheet.
10. **Tells you what to focus on** — the morning briefing ends with three specific things to act on today.

The whole check-in takes under 3 minutes to read.

---

## What's in this suite

The suite ships **18 specialised agents** plus the **3 Claude Code built-ins** (Explore, Plan, general-purpose) for a total of 21. Skills live in `.claude/skills/` and run inline in your main Claude Code session. Sub-agents live in `.claude/agents/` and can be invoked in parallel for isolated work.

### Daily Ops
| Agent | Trigger | What it does |
|---|---|---|
| [Morning Routine](.claude/skills/morning-routine/SKILL.md) | "good morning", "daily check" | The orchestrator — runs every other skill that has new work and produces the briefing. |
| [Cleaning Schedule](.claude/skills/cleaning-schedule/SKILL.md) | "cleaning schedule", "staff schedule" | Generates the day's housekeeping plan from PMS bookings. |

### Email & Comms
| Agent | Trigger | What it does |
|---|---|---|
| [Email Triage](.claude/agents/email-triage.md) | Auto / "triage emails" | Sub-agent: scans every inbox, classifies, surfaces what needs reply, runs PMS cross-checks for phishing detection. |
| [Email Processor](.claude/skills/email-processor/SKILL.md) | Every 15 min via CronCreate | Full pipeline: read inboxes -> classify -> draft -> log to sheet. |
| [Email Draft](.claude/skills/email-draft/SKILL.md) | "draft email", "reply to" | One-off email drafting in the operator's voice. |
| [Booking Inquiry](.claude/skills/booking-inquiry/SKILL.md) | New inquiry email | Drafts warm, personal replies to booking inquiries with availability and room recommendations. |

### Guest Experience
| Agent | Trigger | What it does |
|---|---|---|
| [Pre-Arrival Outreach](.claude/skills/pre-arrival-outreach/SKILL.md) | "pre-arrival", "welcome messages" | Scans premium upcoming bookings and drafts personalised welcome messages. |
| [Arrival Time Check](.claude/skills/arrival-time-check/SKILL.md) | Weekly / "check arrival times" | Flags guests arriving in the next 7 days who haven't confirmed an arrival time, drafts the request. |
| [Concierge](.claude/skills/concierge/SKILL.md) | Restaurant / activity / transfer mention | Consults your vetted contacts and references. Drafts replies, makes bookings on the guest's behalf. Never invents recommendations. |

### Revenue & Pricing
| Agent | Trigger | What it does |
|---|---|---|
| [Dynamic Pricing](.claude/skills/dynamic-pricing/SKILL.md) | Morning routine / "drop the price" | Proposes rate + MLOS changes for the next 30 days. Dry-run, approval, then push. |
| [Room Upgrade](.claude/skills/room-upgrade/SKILL.md) | "upgrades", guest accepts upgrade | Scans for upgrade opportunities AND executes accepted upgrades end-to-end. |
| [Agent Notification](.claude/skills/agent-notification/SKILL.md) | Price/availability change | Notifies your rental partner agencies of changes. |

### Housekeeping & F&B
| Agent | Trigger | What it does |
|---|---|---|
| [F&B Shopping List](.claude/skills/fb-shopping-list/SKILL.md) | Configured shop days / "shopping list" | Generates the grocery list from PMS guest counts + on-hand stock. |

### Finance & Reporting
| Agent | Trigger | What it does |
|---|---|---|
| [Finance Filing](.claude/skills/finance-filing/SKILL.md) | "file these receipts" | Reads PDFs, extracts data, renames, uploads to Drive, logs to the finances sheet. |
| [Marketing Report](.claude/skills/marketing-report/SKILL.md) | "marketing report" | Multi-page Google Doc: GA4 traffic, Google Ads, PMS occupancy, recommendations. |
| [Analytics](.claude/skills/villa-analytics/SKILL.md) | "analytics", "how are we doing" | Pulls and analyses booking and revenue data. |

### Sales
| Agent | Trigger | What it does |
|---|---|---|
| [CRM Lead Pipeline](.claude/skills/crm-pipeline/SKILL.md) | "pipeline", "leads", "follow-ups" | Tracks every inquiry from first contact to post-stay. Auto-detects stale leads, drafts follow-ups, matches bookings, reports funnel metrics. |

### Build & Research
| Agent | Trigger | What it does |
|---|---|---|
| [Web Research](.claude/agents/web-research.md) | "research X", deep web tasks | Sub-agent: open-ended web research with citations. |

### Built-ins (Claude Code, no file in this repo)
- **Explore** — read-only codebase exploration
- **Plan** — multi-step task planning
- **general-purpose** — fallback general agent

---

## What you need

- [Claude Code](https://claude.ai/code) installed and running
- A PMS with API access — the reference setup is [Cloudbeds](https://www.cloudbeds.com), but any PMS that exposes reservation lookup, rate plans, and notes endpoints works
- Gmail (one or more accounts) for email triage, via the [Google Workspace CLI](https://github.com/googleworkspace/cli)
- A Google account for Sheets, Drive, Docs, and Calendar
- Python 3.10+
- A terminal (macOS Terminal, Windows Command Prompt, or similar)
- Optional: a Supabase project (or another Postgres host) if you want the availability mirror and webhook event store
- Optional: an [OpenRouter](https://openrouter.ai) key for low-cost email classification, a [Findymail](https://app.findymail.com/api) key for CRM enrichment

No prior coding experience needed — `SETUP_PROMPT.md` walks you through every step.

---

## Quick start

```bash
git clone https://github.com/th1-ai/hotel-operator-suite.git
cd hotel-operator-suite
cp .env.example .env
cp CLAUDE.local.md.example CLAUDE.local.md
for f in context/*.md.example; do cp "$f" "${f%.example}"; done
```

Then open Claude Code in the folder, paste the contents of `SETUP_PROMPT.md` into the chat, and follow the interview. Once setup completes, say:

> "Good morning"

That's it.

---

## File structure

```
hotel-operator-suite/
├── README.md                       # This file
├── SETUP_PROMPT.md                 # Paste this into Claude Code on first run
├── CLAUDE.md                       # Master system prompt (orchestrates everything)
├── CLAUDE.local.md.example         # Personal overrides template
├── LICENSE                         # MIT
├── .gitignore
├── .env.example                    # All env vars in one place
├── requirements.txt                # Python deps
│
├── context/                        # Tell the agent about your business
│   ├── me.md.example
│   ├── work.md.example
│   ├── team.md.example
│   ├── current-priorities.md.example
│   └── goals.md.example
│
├── workflows/                      # Markdown SOPs the agent reads at runtime
│   ├── arrival_time_check.md
│   ├── booking_emails.md
│   ├── cloudbeds_setup.md
│   ├── dynamic_pricing.md
│   ├── email_processing.md
│   ├── email_push_setup.md
│   ├── fb_system.md
│   ├── finance_filing.md
│   ├── guardrails.md
│   └── webhook_setup.md
│
├── templates/
│   └── session-summary.md
│
├── tools/                          # Python scripts (PMS, Gmail, Sheets, Drive)
│   └── ...
│
└── .claude/
    ├── settings.json               # Permissions (allow/deny)
    ├── rules/
    │   ├── operations.md
    │   ├── communication-style.md
    │   └── guest-communications.md
    ├── agents/                     # Sub-agents (parallel, isolated)
    ├── skills/                     # Skills (inline, in your main session)
    └── agent-memory/               # Per-agent persistent memory
```

---

## The WAT framework

Every agent in this suite follows the same shape:

- **Workflow** (`workflows/*.md`) — markdown SOP describing how the work gets done
- **Agent** (`.claude/agents/*.md` or `.claude/skills/*/SKILL.md`) — the reasoning loop that reads the workflow, picks tools, handles failures, and reports
- **Tools** (`tools/*.py`) — deterministic Python scripts that do the actual API calls and data manipulation

Why split it like this: probabilistic models are great at deciding *what* to do but unreliable at *executing* repeatable steps with precision. Pushing rates to a PMS, parsing a PDF, computing a grocery list — those are tools' jobs. Reading a vague guest email and deciding whether to draft a reply, ask for clarification, or escalate — that's the agent's job.

See [`CLAUDE.md`](CLAUDE.md) for the full framework and the operating rules.

---

## Customising

The agents, skills, and workflows reference your hotel via placeholders that get filled in by your `.env` and `context/` files:

- `{{HOTEL_NAME}}`, `{{HOTEL_DOMAIN}}`, `{{OPERATOR_NAME}}`, `{{OPERATOR_EMAIL}}`
- `{{INBOX_PRIMARY}}`, `{{INBOX_BOOKINGS}}`, `{{INBOX_RENTALS}}`
- `{{PMS_PROPERTY_ID}}`, `{{PMS_ROOM_TYPE_ID_TIER1..6}}`
- `{{GCP_PROJECT_ID}}`, `{{EMAIL_INBOX_SHEET_ID}}`, `{{FB_SHEET_ID}}`, `{{CRM_PIPELINE_SHEET_ID}}`, `{{FINANCE_SHEET_ID}}`

`SETUP_PROMPT.md` walks through filling these in. After setup, you rarely need to touch `.env` again.

The PMS layer is the most opinionated. The reference implementation uses Cloudbeds OAuth2; the wrappers live under `tools/cloudbeds_*.py`. To swap to a different PMS, replace those wrappers — the agent files reference them by purpose (`PMS_LOOKUP_TOOL`, `PMS_NOTES_TOOL`, `PMS_PATCH_RATE_TOOL`) rather than by Cloudbeds-specific names.

---

## Companion repos

Each of the 21 agents is also published as its own standalone repo at `github.com/th1-ai/<agent-name>-agent` for cherry-picking. Use those if you only want one piece — for example, just the email triage, or just the finance filing.

The bundle in this repo is the full operating system: every agent, the master CLAUDE.md that orchestrates them, the rules, the workflows, and the shared tool layer.

---

## Guardrails

The agent will never, without explicit confirmation:
- Send emails — drafts only, you approve and send
- Modify or cancel reservations in the PMS
- Push rate or MLOS changes to the PMS
- Delete data from the database
- Rotate or change credentials in `.env`

See [`CLAUDE.md`](CLAUDE.md#guardrails--data-protection) for the full list.

---

## License

MIT — see [LICENSE](LICENSE).

---

## About

Built by [TH1.ai](https://th1.ai) — AI automation for independent hotels.

Questions or issues: open a GitHub issue.
