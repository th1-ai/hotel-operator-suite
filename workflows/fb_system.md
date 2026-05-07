# F&B Inventory & Shopping List System

Automates grocery planning for shop runs based on actual guest counts from the PMS.

**Excludes:** Bakery / boulangerie delivery (handled separately on a fixed standing order).

---

## How It Works

1. Staff count stock and enter quantities into the Google Sheet (created by `tools/fb_setup_sheet.py`)
2. Run `fb_shopping_list.py` — it pulls PMS guest counts and calculates what to buy
3. Shopping list appears in the terminal and in the sheet's "Shopping List" tab
4. Go shopping

---

## Shopping Schedule

Configurable. Pick the days that work for your operation. The tool auto-detects which window to use based on the day you run it.

A typical pattern is two shop runs per week, each covering ~4 days plus a 10% buffer.

---

## Before Each Shop: Staff Stock Check

Open the F&B Inventory Google Sheet -> **Stock** tab.

Add rows in this format:

| Date | Item | Quantity on Hand | Checked By |
|------|------|-----------------|------------|
| 2026-03-24 | Eggs | 6 | <Staff> |
| 2026-03-24 | Raspberries | 0 | <Staff> |
| 2026-03-24 | Coffee capsules (regular) | 1 | <Staff> |

- **Date:** today's date (YYYY-MM-DD)
- **Item:** exact name as it appears in the Inventory tab
- **Quantity:** in the same units as the Inventory tab (e.g., packs, boxes, each)
- Items not entered default to 0 — the tool will buy as if you have none

Only enter items you've physically counted. Don't need to do every item every time.

---

## Running the Tool

```bash
# Standard — auto window, writes to sheet
.venv/bin/python3 tools/fb_shopping_list.py

# Print only, don't write to sheet
.venv/bin/python3 tools/fb_shopping_list.py --dry-run

# Override days to cover (e.g. shopping on an off-day)
.venv/bin/python3 tools/fb_shopping_list.py --days 5
```

Output: grouped by category (breakfast / drinks-fridge / cocktails), showing on-hand quantity and what to buy.

---

## Calibration: Logging Unplanned Purchases

If something runs out before the next shop, log it:

```bash
.venv/bin/python3 tools/fb_shopping_list.py --log "Raspberries" "ran-out" "Ran out on day 3 with 8 guests"
.venv/bin/python3 tools/fb_shopping_list.py --log "Butter" "over-stocked" "Had 4 units left after 4 days"
```

This adds a row to the **Rate Log** tab. Over time, patterns show which consumption rates need adjusting.

**To adjust a rate:** Edit the "Guests/Unit" value directly in the **Inventory** tab.

---

## Consumption Models

**Per-guest:** quantity scales with guest count from the PMS.
- Formula: `ceil(total_guest_days / guests_per_unit × 1.10) − on_hand`
- Example: Raspberries (1 punnet per 6 guests). 8 guests × 4 days = 32 guest-days -> need ceil(32/6 × 1.1) = 6 punnets

**Par-level:** fixed minimum stock, independent of guest count.
- If `on_hand < par_min` -> buy up to `par_target`
- Example: Almond milk (par_min=1, par_target=2). If 0 in stock -> buy 2.

---

## Setup (one-time)

```bash
# Create the Google Sheet
.venv/bin/python3 tools/fb_setup_sheet.py

# Add the sheet ID to .env
# FB_SHEET_ID=<printed ID>
```

---

## Adjusting Items

The **Inventory** tab is the source of truth. Edit directly in the sheet:
- Change "Guests/Unit" to tune consumption rates
- Add new items (follow the same column structure)
- Change "Model" between `per-guest` and `par-level`

Changes take effect on the next run — no code changes needed.
