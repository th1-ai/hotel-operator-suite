# Cloudbeds API Setup

> The reference setup uses Cloudbeds. If your PMS is different, replace this workflow
> with the equivalent setup steps for your provider. The agents only need a way to
> look up reservations, fetch rate plans, post notes, and (optionally) patch rates.

## Objective
Configure and verify Cloudbeds API access via OAuth2.

## Required Inputs
- Cloudbeds OAuth2 credentials: client_id, client_secret, redirect_uri
- These are obtained from the Cloudbeds dashboard under Settings > API

## Steps

1. Fill in your OAuth2 credentials in `.env`:
   - `CLOUDBEDS_CLIENT_ID`
   - `CLOUDBEDS_CLIENT_SECRET`
   - `CLOUDBEDS_REDIRECT_URI` is preset to `https://localhost:5000/callback` — set this same URI in the Cloudbeds dashboard

2. Install dependencies:
   ```
   pip install -r requirements.txt
   ```

3. Run the OAuth2 authorization flow (opens browser, catches redirect, saves tokens):
   ```
   python tools/cloudbeds_auth.py
   ```

4. Run connection test:
   ```
   python tools/test_connection.py
   ```

## Expected Output
- List of properties accessible via the API
- Confirmation message: "Connection successful!"

## Troubleshooting
- **401 Unauthorized**: Access token may be expired — refresh it using the refresh token
- **ConnectionError**: Verify network access and base URL
- **Rate limiting**: Cloudbeds may limit requests; add delays between calls

## Notes
- API documentation: https://hotels.cloudbeds.com/api/docs/
- Access tokens expire — a token refresh tool will be needed for long-running operations
- Once connected, copy your property ID into `.env` as `PMS_PROPERTY_ID` and your room-type IDs into `PMS_ROOM_TYPE_ID_*`. The agents read these placeholders.
