# Data Protection Guardrails

## What's Protected

### Database-Level (PostgreSQL triggers & permissions)

> Reference setup uses Supabase. If you don't use a database mirror, skip this section.

**DELETE triggers** on `reservations`, `guests`, `rooms`, `properties`:
- Any DELETE query will fail with: `DELETE blocked on <table>. Set app.allow_delete to override.`
- This applies to all connections including the service role key
- Upserts (INSERT ON CONFLICT UPDATE) are unaffected

**TRUNCATE revoked** on all entity tables:
- `reservations`, `guests`, `rooms`, `properties`, `webhook_events`, `housekeeping`
- Only the `postgres` superuser can TRUNCATE

**Audit log** on `reservations` and `guests`:
- Every INSERT, UPDATE, and DELETE is logged to `audit_log` with old/new data
- Use this for debugging or recovering from bad updates

**Anon key read-only**:
- The Supabase anon key can only SELECT on entity tables
- If the anon key is ever exposed, damage is limited to data reads

### Tool-Level (Python CLI flags)

| Tool | Protection | Flag |
|------|-----------|------|
| `initial_sync.py` | Preview mode | `--dry-run` |
| `enrich_webhooks.py` | Preview mode | `--dry-run` |
| `register_webhooks.py` | Confirmation before delete | `--delete` prompts for "yes" |
| `register_webhooks.py` | Skip confirmation | `--delete --force` |

### Agent-Level (CLAUDE.md rules)

See the "Guardrails" section in `CLAUDE.md` for the full list of rules the agent must follow.

## Emergency Procedures

### Recover overwritten data from audit log

```sql
-- Find recent changes to a reservation
SELECT * FROM audit_log
WHERE table_name = 'reservations'
  AND record_id = '<uuid>'
ORDER BY timestamp DESC;

-- The old_data column contains the previous state as JSONB
-- Use it to manually restore values
```

### Override DELETE trigger (emergency only)

```sql
-- In a single transaction:
BEGIN;
SET LOCAL app.allow_delete = 'true';
DELETE FROM reservations WHERE reservation_id = '12345' AND property_id = {{PMS_PROPERTY_ID}};
COMMIT;
-- The SET LOCAL only lasts for this transaction
```

### Re-register webhooks after accidental deletion

```bash
python tools/register_webhooks.py
# This re-registers all webhook events with the PMS
```

### Re-sync all data after corruption

```bash
# Preview first
python tools/initial_sync.py --dry-run

# Then sync (upserts only — won't delete anything)
python tools/initial_sync.py
```

## Credential Security

- All credentials stored in `.env` (gitignored)
- Never log or print API keys, tokens, or secrets
- Service role key grants full database access — treat it like a root password
- Webhook secret validates incoming events — if compromised, rotate it:
  1. Generate new secret: `openssl rand -hex 32`
  2. Update `.env` with new `WEBHOOK_SECRET`
  3. Update Supabase: `npx supabase secrets set WEBHOOK_SECRET=<new_value>`
  4. Re-deploy Edge Function: `npx supabase functions deploy webhook-receiver --no-verify-jwt`
  5. Re-register webhooks: `python tools/register_webhooks.py`
