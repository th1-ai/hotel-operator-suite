# Workflow: Dynamic Pricing & MLOS

## Purpose

Automate two last-minute revenue actions for hotel rooms:

1. **MLOS = 1** for any hotel room within 29 days of arrival (override whatever MLOS was set manually).
2. **Drop the rate** to a per-room floor when the date falls in the 0–6 day window AND at least one other hotel room is already booked on that night.

Whole-property / villa rentals are typically **out of scope** for last-minute drops because they're sold via separate channels. Configure which room types participate in `tools/dynamic_pricing.py` (the `ROOMS` dict).

## When this runs

Inside the morning routine. The sub-agent runs `tools/dynamic_pricing.py` (dry-run by default), shows the operator a diff, and pushes via the PMS rate-patch endpoint only after explicit approval. Never auto-pushes.

## Floor prices (per night, your currency)

Configure these in `tools/dynamic_pricing.py` (the `ROOMS` dict). The shape:

| Room | roomTypeID | Tier A (0–3d) | Tier B (4–6d) |
|---|---|---|---|
| <RoomType A> | `{{PMS_ROOM_TYPE_ID_TIER1}}` | ... | ... |
| <RoomType B> | `{{PMS_ROOM_TYPE_ID_TIER2}}` | ... | ... |
| <RoomType C> | `{{PMS_ROOM_TYPE_ID_TIER3}}` | ... | ... |
| <RoomType D> | `{{PMS_ROOM_TYPE_ID_TIER4}}` | ... | ... |
| <RoomType E> | `{{PMS_ROOM_TYPE_ID_TIER5}}` | ... | ... |
| <RoomType F> | `{{PMS_ROOM_TYPE_ID_TIER6}}` | — | — |

The source of truth for these numbers is `tools/dynamic_pricing.py`. Update there when prices change, then update this table to match. If a Tier B value is lower than Tier A for a particular room, the tool flags it informationally but never raises a price back up to the floor.

## Conditions

- **MLOS=1 trigger**: any date in `today .. today + 29` where `rooms_available > 0`. No other condition.
- **Rate drop trigger**: tier window AND `rooms_available > 0` AND at least one hotel reservation overlaps the night (status in `confirmed`, `checked_in`, `not_confirmed`). Source: the availability mirror (kept fresh by webhooks).
- **Day 7–29**: never touch the rate. Only MLOS.
- **Sold-out date**: skip entirely. No reason to set price/MLOS on a night with zero inventory.

## Idempotency & bump-back-up

- The morning routine recomputes from scratch every day. If a date was dropped to a Tier A/B floor and then the only other booking cancels, the next morning's run will see the condition no longer holds and will propose reverting to rack rate.
- The PMS has no automatic "expire" for a posted rate — explicitly post the new value each day.
- If the operator manually sets an unusual rate in the PMS, the morning run will treat it as the current rate. As long as no Tier A/B condition fires, nothing is overwritten.

## What the tool does

`tools/dynamic_pricing.py`:

1. Calls the PMS rate-plans endpoint with detailed mode for the next 30 days. Reads `rateID`, current `rate`, `minLos`, `roomsAvailable` per room type per date.
2. Pulls overlapping reservations from the availability mirror to build the booked-dates set.
3. For each room × date in scope, computes target `rate` and `minLos`.
4. Groups consecutive dates per `rateID` with the same target into rate-patch intervals.
5. Dry-run (default) prints the diff. `--push` sends the rate-patch request and returns the job reference ID.

## API: patchRate (Cloudbeds reference)

**Endpoint**: `POST /api/v1.2/patchRate` (JSON body, async)

```json
{
  "rates": [
    {
      "rateID": "{{PMS_RATE_PLAN_ID}}",
      "interval": [
        {"startDate": "2026-04-28", "endDate": "2026-04-30", "rate": 290, "minLos": 1}
      ]
    }
  ]
}
```

Wrapped in [tools/cloudbeds_api.py](../tools/cloudbeds_api.py) as `api.patch_rate(body)`. Only non-derived (base) rate plans accept rate updates. Restrictions (minLos, etc.) work on derived rates too, but never touch derived plans here — discount and rental-channel rate plans inherit from base.

## Approval flow

1. Run dry-run: `.venv/bin/python3 tools/dynamic_pricing.py`
2. Render the diff to the operator.
3. Ask: approve / edit / skip.
4. **Approve** → run with `--push`.
5. **Edit** → operator names specific (date, roomTypeID) pairs to drop. Re-run with `--exclude DATE:ROOMTYPEID ...` and `--push`.
6. **Skip** → do nothing today.
7. After push, re-run `tools/sync_availability.py --start <today> --end <today+30>` so the availability mirror reflects the new rates and MLOS.

## Troubleshooting

- **Rate-plans endpoint returns no `rateID` in detailed mode** → confirm detailed mode is being requested. The wrapper at `cloudbeds_api.py:get_rate_plans(detailed=True)` handles this.
- **`patchRate` returns 4xx** → most likely `rateID` is wrong (check it's the base plan, not a derived plan). Less likely: trying to set a `rate` on a derived rate plan.
- **`patchRate` succeeds but the PMS calendar still shows the old rate** → patchRate is async. Wait ~30s, re-check, and run `tools/sync_availability.py` to refresh the mirror.
- **Current rate is below the floor** → the tool **flags** it (informational) but never pushes a raise. Patch body excludes the row. If you want to actually raise the price back to the floor, do it manually in the PMS.
- **Booking-date condition behaves wrong** → check the database `reservations` table; webhooks may be lagging. As a sanity check, compare to the PMS `getReservations` for the same window.

## Out of scope

- Whole-property rentals — pricing managed elsewhere (separate sales channels, partner agencies).
- Rooms you've configured to opt out of rate drops.
- Day 7+ rate changes.
- maxLos, closedToArrival, closedToDeparture (could be added later if needed).
