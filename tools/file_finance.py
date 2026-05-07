"""
Upload a renamed PDF to Google Drive and append a row to the Finances spreadsheet.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    python tools/file_finance.py --type receipt --source /path/to/file.pdf \
        --name "2026-03-15_Rcpt#295_Smith_€1250_CB12345.pdf" \
        --folder-id FOLDER_ID --sheet-id SHEET_ID --tab Income \
        --row '["20260315","295","Smith","FALSE","FALSE","UK","1250","..."]' \
        --dry-run

    python tools/file_finance.py --type expense --source /path/to/invoice.pdf \
        --name "2026-03-15_Vendor_INV001.pdf" \
        --folder-id FOLDER_ID --sheet-id SHEET_ID --tab Expenses \
        --row '["20260315","","vendor","groceries","11.50","","Groceries / Wine","0.60","Hotel CC","","2026","3","","INV001"]' \
        --dry-run
"""

import os
import sys
import json
import shutil
import argparse
import subprocess

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(TOOLS_DIR)
TMP_DIR = os.path.join(PROJECT_DIR, ".tmp")
GWS_ACCOUNT_SCRIPT = os.path.join(TOOLS_DIR, "gws_account.py")
PYTHON = os.path.join(PROJECT_DIR, ".venv", "bin", "python3")

# RAW Bills & Receipts folder. Set DRIVE_FOLDER_RAW_RECEIPTS in your .env.
RAW_FOLDER_ID = os.getenv("DRIVE_FOLDER_RAW_RECEIPTS", "")

# Dedup column mappings: doc_type -> (tab_name, column_letter)
DEDUP_COLUMNS = {
    "receipt": ("Income", "U"),    # Booking Reference
    "expense": ("Expenses", "N"),  # Invoice Number
}


def run_gws(args, dry_run=False):
    """Run a gws command via gws_account.py with the primary account."""
    cmd = [PYTHON, GWS_ACCOUNT_SCRIPT, "primary", "--"] + args
    if dry_run:
        print(f"[DRY RUN] Would run: {' '.join(cmd)}")
        return None
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"Error running gws command: {result.stderr}", file=sys.stderr)
        sys.exit(1)
    return result.stdout


def upload_to_drive(source_path, new_name, folder_id, dry_run=False):
    """Copy PDF to .tmp/ with new name, then upload to Google Drive."""
    os.makedirs(TMP_DIR, exist_ok=True)
    tmp_path = os.path.join(TMP_DIR, new_name)
    shutil.copy2(source_path, tmp_path)
    print(f"Copied to: {tmp_path}")

    output = run_gws([
        "gws", "drive", "+upload", tmp_path,
        "--parent", folder_id,
        "--name", new_name,
    ], dry_run=dry_run)

    if output:
        try:
            data = json.loads(output)
            file_id = data.get("id", "unknown")
            print(f"Uploaded to Drive: {new_name} (id: {file_id})")
            return file_id
        except json.JSONDecodeError:
            print(f"Upload output: {output}")
            return None
    return None


def upload_raw_backup(source_path, dry_run=False):
    """Upload the original PDF (unchanged name) to the RAW Bills & Receipts folder."""
    if not RAW_FOLDER_ID:
        print("Warning: DRIVE_FOLDER_RAW_RECEIPTS not set in .env — skipping raw backup.")
        return None
    original_name = os.path.basename(source_path)
    print(f"Uploading raw backup: {original_name}")

    output = run_gws([
        "gws", "drive", "+upload", source_path,
        "--parent", RAW_FOLDER_ID,
        "--name", original_name,
    ], dry_run=dry_run)

    if output:
        try:
            data = json.loads(output)
            file_id = data.get("id", "unknown")
            print(f"Raw backup uploaded: {original_name} (id: {file_id})")
            return file_id
        except json.JSONDecodeError:
            print(f"Raw upload output: {output}")
            return None
    return None


def delete_source(source_path, dry_run=False):
    """Delete the source PDF after successful filing."""
    if dry_run:
        print(f"[DRY RUN] Would delete: {source_path}")
        return
    try:
        os.remove(source_path)
        print(f"Deleted source: {source_path}")
    except OSError as e:
        print(f"Warning: Could not delete {source_path}: {e}", file=sys.stderr)


def append_to_sheet(sheet_id, tab, row_values, dry_run=False):
    """Append a row to the specified tab in the Finances spreadsheet."""
    params = json.dumps({
        "spreadsheetId": sheet_id,
        "range": f"{tab}!A:U",
        "valueInputOption": "USER_ENTERED",
    })
    body = json.dumps({"values": [row_values]})

    output = run_gws([
        "gws", "sheets", "spreadsheets", "values", "append",
        "--params", params,
        "--json", body,
    ], dry_run=dry_run)

    if output:
        try:
            data = json.loads(output)
            updated_range = data.get("updates", {}).get("updatedRange", "unknown")
            print(f"Appended row to {tab}: {updated_range}")
            return updated_range
        except json.JSONDecodeError:
            print(f"Append output: {output}")
            return None
    return None


def get_next_receipt_number(sheet_id):
    """Read the Income tab's Rcpt # column and return the next number."""
    params = json.dumps({
        "spreadsheetId": sheet_id,
        "range": "Income!B:B",
    })
    output = run_gws([
        "gws", "sheets", "spreadsheets", "values", "get",
        "--params", params,
    ])
    if not output:
        return None
    data = json.loads(output)
    values = data.get("values", [])
    # Find the highest numeric receipt number
    max_num = 0
    for row in values[1:]:  # skip header
        if row:
            try:
                num = int(row[0])
                if num > max_num:
                    max_num = num
            except (ValueError, IndexError):
                pass
    return max_num + 1


def normalize_identifier(value):
    """Normalize an identifier for comparison: strip, uppercase, remove common prefixes.
    Also strips leading zeros since Google Sheets drops them from numeric-looking values."""
    v = value.strip().upper()
    for prefix in ["INV-", "INV ", "INVOICE ", "INVOICE-", "#"]:
        if v.startswith(prefix):
            v = v[len(prefix):]
    # Strip leading zeros — Sheets auto-converts "0260001015" to "260001015"
    if v and v.isdigit():
        v = v.lstrip("0") or "0"
    return v


def download_column(sheet_id, tab, column_letter):
    """Download all values from a single column (skipping header). Returns list of strings."""
    params = json.dumps({
        "spreadsheetId": sheet_id,
        "range": f"{tab}!{column_letter}:{column_letter}",
    })
    output = run_gws([
        "gws", "sheets", "spreadsheets", "values", "get",
        "--params", params,
    ])
    if not output:
        return []
    data = json.loads(output)
    values = data.get("values", [])
    # Flatten and skip header row
    return [row[0] for row in values[1:] if row and row[0].strip()]


def check_sheet_exists(sheet_id, tab, column_letter, search_value):
    """Check if a value exists in a specific column of a sheet tab."""
    values = download_column(sheet_id, tab, column_letter)
    normalized_search = normalize_identifier(search_value)
    for val in values:
        if normalize_identifier(val) == normalized_search:
            return True
    return False


def check_drive_exists(folder_id, search_term):
    """Search for files in a Drive folder whose name contains search_term."""
    # Escape single quotes in search term for Drive API query
    safe_term = search_term.replace("'", "\\'")
    q = f"'{folder_id}' in parents and name contains '{safe_term}' and trashed = false"
    params = json.dumps({"q": q, "fields": "files(id,name)"})
    output = run_gws([
        "gws", "drive", "files", "list",
        "--params", params,
    ])
    if not output:
        return []
    try:
        data = json.loads(output)
        return data.get("files", [])
    except json.JSONDecodeError:
        return []


def check_duplicate(doc_type, sheet_id, folder_id, identifier):
    """
    Check both Sheet and Drive for an existing record.

    Returns dict with:
      identifier: the value checked
      in_sheet: bool
      in_drive: bool
      status: "new" | "complete" | "missing_drive" | "missing_sheet"
      drive_files: list of matching filenames
    """
    tab, col = DEDUP_COLUMNS[doc_type]

    in_sheet = check_sheet_exists(sheet_id, tab, col, identifier)
    drive_matches = check_drive_exists(folder_id, identifier)
    in_drive = len(drive_matches) > 0

    if not in_sheet and not in_drive:
        status = "new"
    elif in_sheet and in_drive:
        status = "complete"
    elif in_sheet and not in_drive:
        status = "missing_drive"
    else:
        status = "missing_sheet"

    return {
        "identifier": identifier,
        "in_sheet": in_sheet,
        "in_drive": in_drive,
        "status": status,
        "drive_files": [f["name"] for f in drive_matches],
    }


def check_duplicate_batch(doc_type, sheet_id, folder_id, identifiers):
    """
    Batch dedup check. Downloads the sheet column once, then checks each
    identifier against Drive individually.
    """
    tab, col = DEDUP_COLUMNS[doc_type]

    # Download column once, build normalized set
    raw_values = download_column(sheet_id, tab, col)
    sheet_set = {normalize_identifier(v) for v in raw_values}

    results = []
    for ident in identifiers:
        normalized = normalize_identifier(ident)
        in_sheet = normalized in sheet_set

        drive_matches = check_drive_exists(folder_id, ident)
        in_drive = len(drive_matches) > 0

        if not in_sheet and not in_drive:
            status = "new"
        elif in_sheet and in_drive:
            status = "complete"
        elif in_sheet and not in_drive:
            status = "missing_drive"
        else:
            status = "missing_sheet"

        results.append({
            "identifier": ident,
            "in_sheet": in_sheet,
            "in_drive": in_drive,
            "status": status,
            "drive_files": [f["name"] for f in drive_matches],
        })

    return results


def main():
    parser = argparse.ArgumentParser(
        description="Upload a renamed PDF to Drive and log to Finances spreadsheet"
    )
    parser.add_argument("--type", required=True, choices=["receipt", "expense"],
                        help="Document type")
    parser.add_argument("--source", help="Path to source PDF")
    parser.add_argument("--name", help="New filename for the PDF")
    parser.add_argument("--folder-id", help="Google Drive folder ID")
    parser.add_argument("--sheet-id", help="Finances spreadsheet ID (env: SHEET_ID_FINANCES)")
    parser.add_argument("--tab", help="Sheet tab name (Income or Expenses)")
    parser.add_argument("--row", help="JSON array of values to append as a row")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show what would happen without making changes")
    parser.add_argument("--next-rcpt", action="store_true",
                        help="Print the next receipt number and exit")
    parser.add_argument("--check-dup", metavar="IDENTIFIER",
                        help="Check if identifier exists in Sheet and Drive, print status JSON")
    parser.add_argument("--check-dup-batch", metavar="ID1,ID2,...",
                        help="Comma-separated identifiers to batch check")
    args = parser.parse_args()

    # Allow falling back to SHEET_ID_FINANCES env var if --sheet-id not passed.
    if not args.sheet_id:
        args.sheet_id = os.getenv("SHEET_ID_FINANCES", "")

    # --- Early-exit modes (only need --type and --sheet-id / --folder-id) ---

    if args.next_rcpt:
        if not args.sheet_id:
            print("Error: --sheet-id (or SHEET_ID_FINANCES in .env) is required with --next-rcpt", file=sys.stderr)
            sys.exit(1)
        num = get_next_receipt_number(args.sheet_id)
        print(num)
        return

    if args.check_dup:
        if not args.sheet_id or not args.folder_id:
            print("Error: --sheet-id and --folder-id are required with --check-dup", file=sys.stderr)
            sys.exit(1)
        result = check_duplicate(args.type, args.sheet_id, args.folder_id, args.check_dup)
        print(json.dumps(result, indent=2))
        return

    if args.check_dup_batch:
        if not args.sheet_id or not args.folder_id:
            print("Error: --sheet-id and --folder-id are required with --check-dup-batch", file=sys.stderr)
            sys.exit(1)
        identifiers = [x.strip() for x in args.check_dup_batch.split(",") if x.strip()]
        results = check_duplicate_batch(args.type, args.sheet_id, args.folder_id, identifiers)
        print(json.dumps(results, indent=2))
        return

    # --- Full filing mode: validate required args ---

    missing = []
    for arg_name in ["source", "name", "folder_id", "sheet_id", "tab", "row"]:
        if not getattr(args, arg_name):
            missing.append(f"--{arg_name.replace('_', '-')}")
    if missing:
        print(f"Error: Missing required arguments for filing: {', '.join(missing)}", file=sys.stderr)
        sys.exit(1)

    # Validate source file
    if not os.path.exists(args.source):
        print(f"Error: Source file not found: {args.source}", file=sys.stderr)
        sys.exit(1)

    # Parse row values
    try:
        row_values = json.loads(args.row)
    except json.JSONDecodeError as e:
        print(f"Error: Invalid JSON in --row: {e}", file=sys.stderr)
        sys.exit(1)

    if args.dry_run:
        print("=" * 60)
        print("DRY RUN — no changes will be made")
        print("=" * 60)

    # --- Dedup check before filing ---

    # Extract identifier from row data
    if args.type == "receipt":
        identifier = row_values[20] if len(row_values) > 20 else None  # Column U (index 20)
    else:
        identifier = row_values[13] if len(row_values) > 13 else None  # Column N (index 13)

    if identifier and identifier.strip():
        dup = check_duplicate(args.type, args.sheet_id, args.folder_id, identifier)
        print(f"\nDedup check for '{identifier}': {dup['status']}")

        if dup["status"] == "complete":
            print(f"SKIPPED: Already fully filed. Drive files: {dup['drive_files']}")
            return

        if dup["status"] == "missing_drive":
            print("REPAIR MODE: Sheet row exists — uploading to Drive only.")
            upload_raw_backup(args.source, dry_run=args.dry_run)
            upload_to_drive(args.source, args.name, args.folder_id, dry_run=args.dry_run)
            delete_source(args.source, dry_run=args.dry_run)
            print("\nRepair complete.")
            return

        if dup["status"] == "missing_sheet":
            print("REPAIR MODE: Drive file exists — appending to Sheet only.")
            append_to_sheet(args.sheet_id, args.tab, row_values, dry_run=args.dry_run)
            delete_source(args.source, dry_run=args.dry_run)
            print("\nRepair complete.")
            return

        # status == "new" — proceed with full pipeline
        print("Status: new — proceeding with full filing.\n")
    else:
        print("\nWarning: No identifier found in row data — skipping dedup check.\n")

    print(f"Type:     {args.type}")
    print(f"Source:   {args.source}")
    print(f"Name:     {args.name}")
    print(f"Folder:   {args.folder_id}")
    print(f"Sheet:    {args.sheet_id}")
    print(f"Tab:      {args.tab}")
    print(f"Row:      {row_values}")
    print()

    # Step 1: Upload raw original to RAW Bills & Receipts
    print("--- Uploading raw backup ---")
    upload_raw_backup(args.source, dry_run=args.dry_run)

    # Step 2: Upload renamed PDF to destination folder
    print("\n--- Uploading renamed PDF to Drive ---")
    upload_to_drive(args.source, args.name, args.folder_id, dry_run=args.dry_run)

    # Step 3: Append to spreadsheet
    print("\n--- Appending to spreadsheet ---")
    append_to_sheet(args.sheet_id, args.tab, row_values, dry_run=args.dry_run)

    # Step 4: Delete source PDF from local invoices folder
    print("\n--- Cleaning up ---")
    delete_source(args.source, dry_run=args.dry_run)

    print("\nDone.")


if __name__ == "__main__":
    main()
