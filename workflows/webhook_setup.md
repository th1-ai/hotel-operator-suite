# Webhook Pipeline Setup

> Optional. The webhook pipeline keeps a local availability mirror in sync with
> the PMS in real time. If you don't run a database / mirror, the agents will
> call the PMS directly — slower but simpler. The reference setup uses Supabase.

## Objective
Receive real-time PMS events via webhooks and store enriched data in your database.

## Architecture
```
PMS webhooks -> Edge Function (webhook-receiver) -> webhook_events + enrichment_queue
                                                        |
                                                        v
                              enrich_webhooks.py -> PMS API -> reservations/guests/rooms
```

## Setup Steps

1. **Initialize Supabase**:
   ```
   npx supabase init
   npx supabase link --project-ref <your-project-ref>
   npx supabase db push
   ```

2. **Deploy Edge Function**:
   ```
   npx supabase functions deploy webhook-receiver --no-verify-jwt
   ```

3. **Register webhooks with the PMS**:
   ```
   python tools/register_webhooks.py
   ```

4. **Run initial data sync**:
   ```
   python tools/initial_sync.py
   ```

5. **Process enrichment queue** (run periodically or after webhook activity):
   ```
   python tools/enrich_webhooks.py
   ```

## Management Commands

- List registered webhooks: `python tools/register_webhooks.py --list`
- Delete all webhooks: `python tools/register_webhooks.py --delete`
- Process limited queue items: `python tools/enrich_webhooks.py --limit 10`

## Troubleshooting

- **Webhooks not arriving**: Check `python tools/register_webhooks.py --list` to verify registration
- **Edge Function errors**: Check Supabase dashboard > Functions > webhook-receiver > Logs
- **Enrichment failing**: Check `enrichment_queue` table for rows with status='failed' and read last_error
- **401 on PMS API**: API key may be expired or invalid — check `.env`

## Database Tables

- `webhook_events` — raw event log (append-only)
- `enrichment_queue` — processing queue for async enrichment
- `properties` — property info
- `reservations` — full reservation data
- `guests` — guest details
- `rooms` — room inventory
- `housekeeping` — room cleaning status
- `availability_summary` — view for quick availability checks
