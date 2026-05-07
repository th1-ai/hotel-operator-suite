# Gmail Push Notification Setup (Optional)

> Optional. The default email-processor skill polls inboxes on a schedule, which is
> simpler and works without any cloud infrastructure. Use this push setup only if
> you have a Supabase project (or equivalent) and want near-instant email handling.

One-time setup to enable Gmail -> Pub/Sub -> Edge Function push notifications.

## Prerequisites
- GCP project: `{{GCP_PROJECT_ID}}`
- Supabase project with `email-receiver` Edge Function deployed
- Gmail API already enabled in GCP
- `EMAIL_WEBHOOK_SECRET` generated and stored in `.env` and Supabase secrets

## Step 1: Enable Pub/Sub API

```bash
gcloud services enable pubsub.googleapis.com --project={{GCP_PROJECT_ID}}
```

## Step 2: Create Pub/Sub Topic

```bash
gcloud pubsub topics create gmail-notifications --project={{GCP_PROJECT_ID}}
```

## Step 3: Grant Gmail Permission to Publish

Gmail's push notification service needs permission to publish to the topic:

```bash
gcloud pubsub topics add-iam-policy-binding gmail-notifications \
  --project={{GCP_PROJECT_ID}} \
  --member="serviceAccount:gmail-api-push@system.gserviceaccount.com" \
  --role="roles/pubsub.publisher"
```

## Step 4: Create Push Subscription

This tells Pub/Sub to forward messages to the Edge Function:

```bash
gcloud pubsub subscriptions create gmail-push-to-supabase \
  --project={{GCP_PROJECT_ID}} \
  --topic=gmail-notifications \
  --push-endpoint="${SUPABASE_URL}/functions/v1/email-receiver?secret=EMAIL_WEBHOOK_SECRET_VALUE" \
  --ack-deadline=60 \
  --message-retention-duration=1h
```

Replace `EMAIL_WEBHOOK_SECRET_VALUE` with the actual secret from your `.env`.

## Step 5: Store Gmail Credentials as Supabase Secrets

The Edge Function needs OAuth credentials to fetch emails from Gmail:

```bash
# Read each token file and set as Supabase secret. One per inbox alias.
npx supabase secrets set \
  EMAIL_WEBHOOK_SECRET="<value from .env>" \
  GMAIL_PRIMARY_CREDS="$(cat ~/.config/gws/primary.json)" \
  GMAIL_BOOKINGS_CREDS="$(cat ~/.config/gws/bookings.json)" \
  GMAIL_RENTALS_CREDS="$(cat ~/.config/gws/rentals.json)"
```

## Step 6: Deploy the Edge Function

```bash
npx supabase functions deploy email-receiver
```

## Step 7: Push Database Migration

```bash
npx supabase db push
```

## Step 8: Register Gmail Watches

```bash
python tools/gmail_watch.py
```

This registers push notifications for all configured accounts and stores the initial `historyId` in the `gmail_sync_state` table.

## Step 9: Test End-to-End

1. Send a test email to one of the configured accounts
2. Check Edge Function logs: Supabase dashboard -> Edge Functions -> email-receiver -> Logs
3. Verify the email appeared in the `emails` table
4. Run: `python tools/process_emails.py --dry-run` (should show the test email)
5. Run: `python tools/process_emails.py` (should classify and optionally create a draft)

## Watch Renewal

Gmail watches expire after ~7 days. Renew with:

```bash
python tools/gmail_watch.py
```

Check status:
```bash
python tools/gmail_watch.py --status
```

**TODO:** Automate renewal with a weekly cron (GitHub Actions, Supabase pg_cron, or local crontab).

## Architecture Notes

- Pub/Sub push sends a minimal payload: `{emailAddress, historyId}`. The Edge Function does the heavy lifting of fetching the actual email.
- The Edge Function uses `history.list` for incremental fetches. If the historyId is stale (>7 days gap), it falls back to `messages.list(q: "is:unread")`.
- All accounts use the same Pub/Sub topic. The Edge Function identifies the account from the `emailAddress` field.
- Authentication: shared secret in the URL query parameter (same pattern as `webhook-receiver`).
