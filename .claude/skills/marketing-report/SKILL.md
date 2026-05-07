# Skill: Marketing Report

Generate a comprehensive 2-page marketing analysis report as a Google Doc. Covers website traffic, Google Ads, PMS occupancy, and booking sources with concrete recommendations.

> **Template note:** Replace `{{GA4_PROPERTY_ID}}`, `{{GA4_TOKEN_PATH}}`, `{{PMS_*}}`, `{{DRIVE_FOLDER_ID}}`, `{{EMAIL_CLI}}` and `{{INBOX_PRIMARY}}` with your values. See the README for guidance.

## Trigger

User says "marketing report", "marketing analysis", "how's marketing doing", "run the marketing report", or similar.

## Process

### 1. Pull GA4 Website Traffic (parallel)

- **Token:** `{{GA4_TOKEN_PATH}}`
- **GA4 Property:** `{{GA4_PROPERTY_ID}}`
- **Default period:** 90 days (adjustable on request)

Load credentials:

```python
from google.analytics.data_v1beta import BetaAnalyticsDataClient
from google.analytics.data_v1beta.types import RunReportRequest, DateRange, Dimension, Metric, OrderBy, FilterExpression, Filter
from google.oauth2.credentials import Credentials
import json, os

with open(os.path.expanduser("{{GA4_TOKEN_PATH}}")) as f:
    token_data = json.load(f)

creds = Credentials(
    token=token_data['token'],
    refresh_token=token_data['refresh_token'],
    token_uri=token_data['token_uri'],
    client_id=token_data['client_id'],
    client_secret=token_data['client_secret'],
    scopes=token_data.get('scopes', []),
)

client = BetaAnalyticsDataClient(credentials=creds)
PROPERTY = "{{GA4_PROPERTY_ID}}"
```

Run these reports in parallel where possible:

**a) Weekly traffic trend** — dimensions: `week`. Metrics: `sessions`, `totalUsers`, `newUsers`, `engagementRate`, `averageSessionDuration`.

**b) Traffic by channel** — run twice, once for current period and once for the prior period of the same length. Dimension: `sessionDefaultChannelGroup`. Metrics: `sessions`, `totalUsers`, `conversions`, `engagementRate`.

**c) Google Ads campaigns** — dimension: `sessionCampaignName`. Metrics: `advertiserAdClicks`, `advertiserAdCost`, `advertiserAdCostPerClick`, `advertiserAdImpressions`, `sessions`. Note: `advertiserAd*` metrics are **incompatible** with `sessionGoogleAds*` dimensions — always use `sessionCampaignName` as the dimension for cost data.

**d) Google Ads by ad group** — dimension: `sessionGoogleAdsAdGroupName`. Metrics: `sessions`, `totalUsers`, `conversions`, `engagementRate`, `averageSessionDuration`. Note: do NOT combine with `advertiserAd*` cost metrics (incompatible).

**e) Paid search weekly trend** — dimension: `week` with filter `sessionDefaultChannelGroup = "Paid Search"`. Metrics: `sessions`, `totalUsers`, `conversions`, `engagementRate`.

**f) Top pages** — dimension: `pagePath`, limit 15. Metrics: `sessions`, `engagementRate`, `averageSessionDuration`.

**g) Top countries** — dimension: `country`, limit 15. Metrics: `sessions`, `totalUsers`, `engagementRate`.

**h) Devices** — dimension: `deviceCategory`. Metrics: `sessions`, `engagementRate`.

### 2. Pull PMS Availability & Bookings (parallel with GA4)

```python
from tools.pms_api import PMSAPI  # adapter around {{PMS_REPORTS_TOOL}}
api = PMSAPI()
pid = "{{PMS_PROPERTY_ID}}"
```

**a) Availability** — run `{{PMS_AVAILABILITY_TOOL}} --month YYYY-MM` for the next 5 months to identify gaps.

**b) Reservations** — `api.get_reservations(pid, checkInFrom=..., checkInTo=..., pageSize=100, status='confirmed,checked_in,checked_out,not_confirmed')`. Response is a dict with `data` key containing list of reservation dicts. Key fields: `startDate`, `endDate`, `guestName`, `sourceName`, `balance`, `status`.

**c) Prior period reservations** — for comparison (e.g. prior 2 months).

### 3. Analyse the Data

Identify and flag:

- **Traffic trend** — growing, flat, or declining? Compare to prior period.
- **Channel quality** — rank channels by engagement rate, not just sessions. Flag bot traffic (high sessions, <5% engagement = likely bot).
- **Google Ads ROAS** — total spend vs conversions. CPC trends. Campaign comparison.
- **Paid search consistency** — are there weeks with near-zero sessions suggesting budget exhaustion?
- **Landing page funnel** — landing page engagement vs availability page vs contact page drop-off.
- **Occupancy gaps** — which room types and months have the most availability? Calculate revenue at risk.
- **Booking source mix** — count by `sourceName`, identify dependency on any single channel.
- **Premium vs standard rooms** — are premium room types filling? Are standard rooms filling? Where's the revenue gap?

### 4. Create Google Doc Report

Create a new Google Doc titled "Marketing Report — {date}":

```bash
{{EMAIL_CLI}} docs documents create \
  --account {{INBOX_PRIMARY}} \
  --json '{"title": "Marketing Report — DD Month YYYY"}'
```

Save the `documentId` from the response. If `{{DRIVE_FOLDER_ID}}` is set, move the doc into that folder afterwards.

Build the report with these sections using `batchUpdate`. Keep to **2 pages max** by using:

- 9pt body font, 105% line spacing
- Reduced margins (36pt top/bottom, 50pt left/right)
- 8pt monospace (Roboto Mono) for data tables

**Report structure:**

1. **Title** (TITLE style) + date/period subtitle (SUBTITLE style)
2. **Executive Summary** — 3-4 sentence overview of the key takeaways
3. **Website Traffic** — overall trend, channel breakdown table, country highlights, bot traffic flags
4. **Google Ads Performance** — campaign table (clicks, cost, CPC, CTR), weekly trend summary, conversion assessment
5. **Top Landing Pages** — table with engagement rates, funnel analysis
6. **Bookings & Occupancy** — room status by month, gaps with revenue-at-risk calculation
7. **Booking Sources** — table by source with count and notes
8. **Recommendations** — 4-5 numbered, actionable items based on the data

**batchUpdate approach:**

- Insert all text incrementally, tracking the current index
- Apply `updateParagraphStyle` with `namedStyleType` for headings
- Apply `updateTextStyle` with Roboto Mono 8pt for data tables
- Apply `updateDocumentStyle` for margins

```python
# Pattern for building batchUpdate
sections = []  # list of (text, style) tuples
requests = []
idx = 1

for text, style in sections:
    requests.append({"insertText": {"location": {"index": idx}, "text": text + "\n"}})
    end_idx = idx + len(text) + 1
    requests.append({"updateParagraphStyle": {
        "range": {"startIndex": idx, "endIndex": end_idx},
        "paragraphStyle": {"namedStyleType": style},
        "fields": "namedStyleType"
    }})
    idx = end_idx
```

Then call:

```bash
{{EMAIL_CLI}} docs documents batchUpdate \
  --account {{INBOX_PRIMARY}} \
  --params '{"documentId": "DOC_ID"}' \
  --json '{"requests": [...]}'
```

### 5. Deliver to the Operator

Share the Google Doc link: `https://docs.google.com/document/d/{documentId}/edit`

Optionally email the link to `{{INBOX_PRIMARY}}` (or any address the user names) using `{{EMAIL_CLI}}`.

Summarise the 3-4 most important findings in the chat message.

## GA4 API Compatibility Notes

These dimension/metric combinations are **incompatible** — they will throw 400 errors:

- `advertiserAd*` metrics + `sessionGoogleAdsAdGroupName` dimension
- `advertiserAd*` metrics + `sessionGoogleAdsKeyword` dimension
- `advertiserAd*` metrics + `googleAdsKeyword` dimension
- `advertiserAd*` metrics + `week` dimension (without campaign dimension)

**Always use `sessionCampaignName`** as the dimension when pulling `advertiserAdCost`, `advertiserAdClicks`, `advertiserAdCostPerClick`, `advertiserAdImpressions`.

For ad group and keyword session data (without cost), use `sessionGoogleAdsAdGroupName` / `sessionGoogleAdsKeyword` with session-based metrics only (`sessions`, `totalUsers`, `engagementRate`, etc.).

## Key Benchmarks

| Metric | Target | Red Flag |
|--------|--------|----------|
| Paid Search engagement rate | >50% | <30% |
| Premium-room landing-page engagement | >50% | <30% |
| Google Ads CPC (premium rentals) | <EUR 0.50 | >EUR 1.00 |
| Google Ads CPC (standard rooms) | <EUR 1.00 | >EUR 2.00 |
| Bot traffic (low engagement countries) | <10% of total | >20% of total |
| High-season premium occupancy | >80% | <50% |
| Single-channel dependency | <50% of bookings | >70% of bookings |

> Tune these thresholds to your market — the values above come from a small luxury-boutique reference setup.

## Guardrails

- Read-only for GA4 and Google Ads — never modify settings.
- Read-only for the PMS — never modify reservations.
- Use `.venv/bin/python3`, not system python.
- If the GA4 token is expired, credentials should auto-refresh; if that fails, re-run the OAuth flow.
