---
name: finance-filing
---

# Skill: Finance Filing

File guest receipts and business expenses: read PDFs, extract data, rename, upload to Drive, log to the Finances spreadsheet.

## Trigger

User says "file these receipts", "process these invoices", "file this PDF", "log this expense", "add this receipt", or provides PDF paths to file.

> **Template note:** Replace `{{HOTEL_NAME}}`, `{{INBOX_*}}`, `{{EMAIL_CLI}}`, `{{PMS_*}}` placeholders, `{{FINANCE_FILING_TOOL}}`, `{{SHEET_ID_FINANCES}}` and `{{DRIVE_FOLDER_ID_*}}` with the wrappers your setup uses. See [README.md](../../../README.md#customising) for guidance.

## Config

- **Spreadsheet:** Finances (`{{SHEET_ID_FINANCES}}`)
- **PDF source:** user-provided paths, `~/Desktop/<your-invoices-folder>/`, `.tmp/invoices/`, or **email attachments** from your configured inboxes. If Desktop is blocked by macOS sandbox, copy PDFs to `.tmp/invoices/` first.
- **Tool:** `{{FINANCE_FILING_TOOL}}`

### Drive folders

| Type | Folder ID |
|------|-----------|
| Guest Receipts | `{{DRIVE_FOLDER_ID_RECEIPTS}}` |
| Hotel Expenses | `{{DRIVE_FOLDER_ID_EXPENSES}}` |
| RAW Bills & Receipts | `{{DRIVE_FOLDER_ID_RAW}}` (raw backups, auto-uploaded) |

### Income tab columns (A–U)

Adapt to your accountant's column shape. Reference setup:

| Col | Field | Notes |
|-----|-------|-------|
| A | Date | YYYYMMDD, no dashes |
| B | Rcpt # | Sequential integer, look up next from sheet |
| C | Name | Guest full name |
| D | Returning Guests | "FALSE" unless known |
| E | Reconcile flag | "FALSE" (legacy column) |
| F | Nationality | From PDF or PMS |
| G | Total Bill | Amount in euros (e.g., "<AMOUNT>") |
| H | VAT | VAT amount from receipt |
| I | PD By | Leave empty unless known |
| J | Nbr Nites | Number of nights |
| K | Nbr People | Total guests (adults + children) |
| L | Date Arr | Format: Mon-DD |
| M | Date Dep | Format: Mon-DD |
| N | Channel | Booking.com, Expedia, direct, etc. |
| O | Payment Method | |
| P | Taxe Sejour | **= Nbr Nites × Nbr People** |
| Q | Notes | |
| R | nbr nights | Same as J |
| S | Year | e.g., "2026" |
| T | Month | Numeric (e.g., "3" for March) |
| U | Booking Ref. | PMS reservation ID |

### Expenses tab columns (A–N)

| Col | Field | Notes |
|-----|-------|-------|
| A | Date | YYYYMMDD, no dashes |
| B | Drive | Leave empty |
| C | Company / Item | Business name |
| D | Comment | Description. For non-EUR: "Originally $X.XX USD" |
| E | Amount | Amount in EUR |
| F | Acts | Leave empty |
| G | Category | Must match category list below |
| H | VAT | VAT amount |
| I | Paid | Must match payment method list below |
| J | Cash to Owner | Leave empty (legacy column — adapt to your accountant's chart) |
| K | Year | e.g., "2026" |
| L | Month | Numeric |
| M | Pref. col | Leave empty |
| N | Invoice Number | |

### Expense categories (example — adapt to your chart of accounts)

Cleaner, Commissions, Furniture & Fixtures, Garden Pool, Groceries / Wine, House, MISC, Management, Marketing, Travel, Professional Services, SARL Investment, SCI Cost, SCI Investment, Taxes, Utilities

### Expense payment methods (example — adapt to your chart of accounts)

CASH, CC commissions, OPERATOR PAID, OWNER PAID, PARTNER PAID, OPS BANK, OPS CC, ENTITY BANK

### Known vendors (template — fill in your own)

Build this table over time. Each row pins a vendor to a default category and payment method so the agent doesn't have to ask every month.

| Vendor | Category | Typical Payment |
|--------|----------|-----------------|
| `<Vendor Name>` (utility provider) | Utilities | OPS BANK |
| `<Vendor Name>` (supermarket) | Groceries / Wine | OPS CC |
| `<Vendor Name>` (marketing tool) | Marketing | OPS CC |

## Process

### 1. Locate PDFs

Check sources in this order:

1. **User-provided paths** — if the user specifies a file or folder, use that
2. **Local folders** — `.tmp/invoices/` and `~/Desktop/<your-invoices-folder>/`
3. **Email inboxes** — if no local PDFs found (or the operator says "it's in email"), search all configured inboxes for emails with PDF attachments from known vendors

```bash
ls .tmp/invoices/*.pdf 2>/dev/null || ls ~/Desktop/<your-invoices-folder>/*.pdf
```

#### Searching email for invoices

```bash
{{EMAIL_CLI}} search --account {{INBOX_PRIMARY}} --query "from:<vendor> has:attachment" --max 5
{{EMAIL_CLI}} search --account {{INBOX_BOOKINGS}} --query "from:<vendor> has:attachment" --max 5
{{EMAIL_CLI}} search --account {{INBOX_RENTALS}} --query "from:<vendor> has:attachment" --max 5
```

#### Downloading email attachments

```bash
# 1. Get the email with full payload to find attachment IDs
{{EMAIL_CLI}} message-get --account <account> --id <messageId> --format full

# 2. Parse the response to find the attachment part (filename ending in .pdf).
#    Extract: attachmentId, filename.

# 3. Download the attachment
{{EMAIL_CLI}} attachment-get --account <account> --message-id <messageId> --attachment-id <full_attachmentId>

# 4. Decode base64url and save to .tmp/invoices/<filename>
```

**Important:** the attachmentId may be truncated in display output. Always parse the full JSON response to get the complete string — truncated IDs fail with "Invalid attachment token".

### 2. Read each PDF

Use the Read tool to view each PDF. Extract all relevant fields.

**For guest receipts, extract:**
- Date of the receipt
- Guest full name (last name → filename)
- Total bill amount (EUR)
- VAT amount
- Number of nights
- Arrival and departure dates
- Booking reference (PMS reservation ID)
- Tourist tax amount (if shown)

**For expenses, extract:**
- Date of the invoice
- Business / company name
- Item description
- Amount **actually paid** (with currency — check if EUR or another)
- VAT amount
- Invoice number

**Important — discounts and actual payment amount:**

If the invoice shows a "payment method" section, use the **sum of actual payments** (e.g., the CB / card line), NOT the gross total. Supermarket invoices often have instant discounts ("bon immédiat") that reduce the final amount. The amount to log is what was actually paid, not the pre-discount total.

For example, if Total = €<X> but card payment = €<Y> and instant discount = €<Z>, log €<Y>.

### 3. Classify

Determine if each document is a **guest receipt** (Income) or a **business expense** (Expense).

**It's a GUEST RECEIPT (Income) if ANY of these are true:**
- Generated by your PMS (has a reservation ID / booking reference)
- Issued by your hotel TO a guest (you are the seller)
- Shows an OTA name as the channel with stay details (nights, room, dates)
- Contains room charges, tourist tax, or accommodation line items
- Has an invoice number in your PMS's sequential format

**It's a BUSINESS EXPENSE (Expense) if:**
- Issued BY an external vendor TO your hotel (you are the buyer)
- Examples: utility bills, groceries, contractors, marketing services

**Key distinction:** *who is being billed?* If you are billing a guest = income. If a vendor is billing you = expense. The hotel name on the document does NOT make it an expense — check the direction of the transaction.

### 4. PMS lookup (receipts only)

For guest receipts, look up the reservation in the PMS to get details not on the PDF:

```bash
{{PMS_LOOKUP_TOOL}} get-reservations \
  --check-in-from YYYY-MM-DD \
  --check-in-to YYYY-MM-DD
```

From the reservation, extract:
- **Number of guests** (adults + children) — needed for tourist tax
- **Channel** (`sourceName` field — e.g., "Booking.com")
- **Nationality** (if available in guest details)
- **Booking reference** (reservation ID)

### 5. Look up next receipt number (receipts only)

```bash
{{FINANCE_FILING_TOOL}} \
  --type receipt \
  --sheet-id {{SHEET_ID_FINANCES}} \
  --tab Income \
  --next-rcpt
```

### 6. Deduplication check

Before filing, check if this document has already been filed (fully or partially). This prevents duplicates and repairs interrupted filings.

**For receipts** — check by booking reference:
```bash
{{FINANCE_FILING_TOOL}} \
  --type receipt \
  --sheet-id {{SHEET_ID_FINANCES}} \
  --folder-id {{DRIVE_FOLDER_ID_RECEIPTS}} \
  --check-dup "<BOOKING_REF>"
```

**For expenses** — check by invoice number:
```bash
{{FINANCE_FILING_TOOL}} \
  --type expense \
  --sheet-id {{SHEET_ID_FINANCES}} \
  --folder-id {{DRIVE_FOLDER_ID_EXPENSES}} \
  --check-dup "<INV_NUM>"
```

**Handle the 4 cases:**

| Status | Sheet | Drive | Action |
|--------|-------|-------|--------|
| `new` | No | No | Proceed with full filing |
| `complete` | Yes | Yes | **Skip** — already filed. Tell the operator. |
| `missing_drive` | Yes | No | Tool auto-repairs: uploads to Drive only |
| `missing_sheet` | No | Yes | Tool auto-repairs: appends to Sheet only |

The dedup check also runs automatically during filing (step 11). The manual check above is for pre-screening batches.

### 7. Handle non-EUR invoices

If an invoice is in another currency:
1. Fetch today's exchange rate (e.g. USD → EUR):
   ```bash
   curl -s https://open.er-api.com/v6/latest/USD \
     | python3 -c "import sys,json; print(json.load(sys.stdin)['rates']['EUR'])"
   ```
2. Convert: `amount * rate = EUR amount`
3. Round to 2 decimal places
4. Put the EUR amount in the Amount column
5. Put `"Originally $X.XX USD"` (or equivalent) in the Comment column

### 8. Calculate tourist tax (receipts only)

**Formula:** `Taxe Sejour = Number of nights × Number of guests`

Use the guest count from the PMS (step 4), not from the PDF — the PDF may not show guest count.

### 9. Generate filename

- **Receipts:** `YYYYMMDD_RcptNumber_LastName_€Amount_BookingRef.pdf`
- **Expenses:** `YYYYMMDD_BusinessName_€Amount_<INV_NUM>.pdf`

**Rules:**
- No dashes in dates (YYYYMMDD)
- No "Rcpt#" prefix — just the number
- Expenses include €amount between business name and invoice number
- Sanitize filenames: spaces → hyphens, remove special characters except `€` and `-`

### 10. Build the spreadsheet row

**For receipts (Income tab, columns A–U):** build the JSON array in column order. Key rules:

- Date: YYYYMMDD (no dashes)
- Date Arr/Dep: `Mon-DD` (e.g., "Mar-08")
- Taxe Sejour (P): `nights × guests` (calculated, not from PDF)
- Returning Guests / Reconcile flag: "FALSE" unless known

**For expenses (Expenses tab, columns A–N):** key rules:

- Drive (B): leave empty
- Category: must match the predefined list exactly
- Paid: must match the payment-methods list exactly
- If payment method or category is unclear, **ask — don't guess**

### 11. Present for approval

Show a clear summary table for each document. For example:

```
## 1. Guest Receipt — <Guest>

| Field | Value |
|-------|-------|
| Filename | YYYYMMDD_<RcptNum>_<Lastname>_€<Amount>_<BookingRef>.pdf |
| Upload to | Guest Receipts (Drive) |
| Tab | Income |
| Date | YYYYMMDD |
| Rcpt # | <RcptNum> |
| Name | <Lastname> |
| Nationality | <NAT> |
| Total Bill | <Amount> |
| VAT | <VAT> |
| Nbr Nites | <N> |
| Nbr People | <N> |
| Date Arr | Mon-DD |
| Date Dep | Mon-DD |
| Channel | <Channel> |
| Taxe Sejour | <N×N> |
| Year | <YYYY> |
| Month | <M> |
| Booking Ref | <BookingRef> |
```

For expenses with currency conversion, highlight the conversion:

```
| Amount | €<EUR> (originally $<USD> USD @ <rate>) |
```

**WAIT for explicit approval before proceeding.**

### 12. Execute

The tool handles the full pipeline automatically:

1. Uploads raw original PDF (unchanged name) to **{{DRIVE_FOLDER_ID_RAW}}**
2. Uploads renamed PDF to the destination folder
3. Appends the row to the Finances spreadsheet
4. Deletes the source PDF from the local invoices folder

```bash
{{FINANCE_FILING_TOOL}} \
  --type receipt \
  --source "/path/to/original.pdf" \
  --name "<filename>" \
  --folder-id "{{DRIVE_FOLDER_ID_RECEIPTS}}" \
  --sheet-id "{{SHEET_ID_FINANCES}}" \
  --tab "Income" \
  --row '[...]'
```

For expenses: `--folder-id "{{DRIVE_FOLDER_ID_EXPENSES}}"` and `--tab "Expenses"`.

### 13. Confirm

Report: "Filed `<filename>` to `<folder>`, backed up raw to RAW Bills & Receipts, logged row in `<tab>`, and deleted source."

## Batch processing

When multiple PDFs are provided:

1. Read and extract ALL PDFs first
2. Look up reservations for any guest receipts
3. **Run a batch dedup check** on all identifiers at once:
   ```bash
   # For expenses:
   {{FINANCE_FILING_TOOL}} --type expense \
     --sheet-id {{SHEET_ID_FINANCES}} \
     --folder-id {{DRIVE_FOLDER_ID_EXPENSES}} \
     --check-dup-batch "<INV_1>,<INV_2>,<INV_3>"
   # For receipts:
   {{FINANCE_FILING_TOOL}} --type receipt \
     --sheet-id {{SHEET_ID_FINANCES}} \
     --folder-id {{DRIVE_FOLDER_ID_RECEIPTS}} \
     --check-dup-batch "<REF_1>,<REF_2>"
   ```
4. Skip any with status `complete`. Flag `missing_drive` / `missing_sheet` as repairs.
5. Look up the next receipt number once (then increment for each receipt in the batch)
6. Present a summary table of ALL documents for approval — include dedup status for each
7. After approval, process all documents sequentially (the tool auto-handles repairs)
8. Report a summary at the end

## Duplicate detection

The tool checks both Sheet and Drive before filing each document. This is automatic — no manual check needed.

**Identifiers used:**
- Receipts: booking reference (Income column U)
- Expenses: invoice number (Expenses column N)

**Also skip:** PDFs with `(1)` or `(2)` in the filename — these are download duplicates. Note in the summary.

## Guardrails

- ALWAYS show extracted data for approval before uploading or writing
- ALWAYS use `--dry-run` first if uncertain about data
- Never delete or overwrite existing rows — append only
- If a PDF is unreadable or ambiguous, ask — don't guess
- If payment method or category is unclear, ask — don't default to MISC
- Receipt numbers must be sequential — always look up the latest before filing
- For non-EUR invoices: always convert to EUR and note the original amount in the Comment column
