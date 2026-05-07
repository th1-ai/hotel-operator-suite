# Finance Filing Workflow

File guest receipts and business expenses from PDF to Google Drive + Finances spreadsheet.

## When to Run

- After guest checkouts (file the receipt)
- When expense invoices arrive (email, download, etc.)
- Batch: periodically clear out your local invoices folder (e.g. `~/Desktop/Invoices/`)

## Quick Start

Say: "File these receipts" or "Process the invoices in my invoices folder"

Claude will:
1. Read each PDF and extract data
2. Classify as receipt or expense
3. Look up guest details from the PMS (for receipts)
4. Generate the correct filename
5. Show you a summary for approval
6. Upload to the correct Drive folder and log to the Finances spreadsheet

## Where Things Go

| Type | Drive Folder | Sheet Tab |
|------|-------------|-----------|
| Guest receipt | Guest Receipts | Income |
| Business expense | Expenses | Expenses |

## Filename Conventions

- **Receipts:** `YYYYMMDD_Number_LastName_Amount_BookingRef.pdf`
  - Example: `20260310_<NN>_<Guest>_<Amount>_<BookingRef>.pdf`
- **Expenses:** `YYYYMMDD_BusinessName_Amount_InvoiceNumber.pdf`
  - Example: `20260309_<Vendor>_<Amount>_<InvoiceNumber>.pdf`

No dashes in dates. No "Rcpt#" prefix. Expenses include the amount before the invoice number.

## Receipt Numbers

Sequential, pulled from the Income tab's Rcpt # column. Claude looks up the highest existing number and adds 1.

## Tourist / City Tax

Calculated as: **number of nights x number of guests x per-guest rate**. Guest count comes from the PMS reservation lookup, not the PDF. Configure your local rate in `tools/file_finance.py`.

## Foreign-Currency Invoices

Converted to your base currency using a live exchange rate. Original amount and currency noted in a comment column.

## Manual Fixes

- **Wrong data in spreadsheet:** Edit the row directly in Google Sheets
- **Wrong filename on Drive:** Rename the file in Google Drive
- **Missing receipt:** Re-run the filing process with the PDF

## What the Tool Does (Per File)

`tools/file_finance.py` handles the full pipeline automatically:
1. Uploads raw original PDF (unchanged name) to **RAW Bills & Receipts** on Drive
2. Uploads renamed PDF to the correct destination folder (Guest Receipts or Expenses)
3. Appends row to the Finances spreadsheet
4. Deletes source PDF from the local invoices folder

Supports `--dry-run` to preview without making changes.

## Deduplication

The tool automatically checks both Google Sheets and Google Drive before filing each document, using the booking reference (receipts) or invoice number (expenses) as the unique identifier.

**Four possible outcomes:**

| Status | Meaning | Action |
|--------|---------|--------|
| `new` | Not in Sheet or Drive | Full filing (upload + append) |
| `complete` | Already in both | Skip — already filed |
| `missing_drive` | In Sheet, not in Drive | Upload to Drive only (auto-repair) |
| `missing_sheet` | In Drive, not in Sheet | Append to Sheet only (auto-repair) |

**Manual check:** `--check-dup "IDENTIFIER"` or `--check-dup-batch "ID1,ID2,ID3"`

## Skill

Full process documented in `.claude/skills/finance-filing/SKILL.md`.
