#!/usr/bin/env python3
"""
Export receipt JSON data to CSV for Google Sheets import.
Compiles data from multiple folders into a single CSV file.
"""

import os
import json
import csv
import argparse
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BOOKKEEPING_DIR = "/home/caile/Documents/intellimass/bookkeeping"

# Default folders to process
DEFAULT_FOLDERS = [
    "supplies expenses",
    "supplies general reciepts",
    "Scout costs reciepts"
]

def load_json_files(folder_path):
    """Load all JSON files from a folder."""
    receipts = []
    if not os.path.exists(folder_path):
        print(f"  Warning: Folder not found: {folder_path}")
        return receipts

    for filename in os.listdir(folder_path):
        if filename.endswith('.json'):
            filepath = os.path.join(folder_path, filename)
            try:
                with open(filepath, 'r') as f:
                    data = json.load(f)
                    data['_source_folder'] = os.path.basename(folder_path)
                    data['_source_file'] = filename
                    receipts.append(data)
            except (json.JSONDecodeError, IOError) as e:
                print(f"  Warning: Could not load {filename}: {e}")

    return receipts

def safe_get(data, *keys, default=""):
    """Safely get nested dictionary values."""
    current = data
    for key in keys:
        if isinstance(current, dict) and key in current:
            current = current[key]
        else:
            return default
    return current if current is not None else default

def format_date(date_str):
    """Format date for spreadsheet (YYYY-MM-DD)."""
    if not date_str:
        return ""
    # Try to parse and reformat common date formats
    formats = [
        "%Y-%m-%d",
        "%m/%d/%Y",
        "%d/%m/%Y",
        "%B %d, %Y",
        "%b %d, %Y",
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(str(date_str), fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return str(date_str)

def format_currency(value):
    """Format currency value as number (strip $ and other chars)."""
    if value is None or value == "" or value == "None":
        return ""
    try:
        # Remove $ and commas, then convert
        cleaned = str(value).replace('$', '').replace(',', '').strip()
        if not cleaned:
            return ""
        num = float(cleaned)
        return f"{num:.2f}"
    except (ValueError, TypeError):
        return ""

def extract_receipt_data(receipt):
    """Extract relevant fields from a receipt JSON."""
    data = receipt.get('data', {})
    validation = receipt.get('validation', {})

    # Pull directly from data fields as stored in JSON
    date = data.get('date', '')
    vendor = data.get('vendor', '')
    description = data.get('description', '')
    amount = data.get('amount', '')  # Subtotal before tax
    tax = data.get('tax', '')        # Total tax
    total = data.get('total_amount', '')  # Final total

    return {
        'date': format_date(date),
        'vendor': vendor if vendor else '',
        'description': description if description else '',
        'amount': format_currency(amount),
        'tax': format_currency(tax),
        'total': format_currency(total),
        'source_folder': receipt.get('_source_folder', ''),
        'source_file': receipt.get('_source_file', ''),
        'needs_review': validation.get('needs_review', False)
    }

def main():
    parser = argparse.ArgumentParser(description='Export receipt data to CSV for Google Sheets')
    parser.add_argument('--output', '-o', default=None,
                        help='Output CSV file path (default: receipts_export_YYYYMMDD.csv)')
    parser.add_argument('--folders', '-f', nargs='+', default=DEFAULT_FOLDERS,
                        help='Folders to process (default: supplies expenses, supplies general reciepts, Scout costs reciepts)')
    parser.add_argument('--include-review-status', action='store_true',
                        help='Include needs_review column')
    parser.add_argument('--include-source', action='store_true',
                        help='Include source folder/file columns')
    args = parser.parse_args()

    # Generate default output filename
    if args.output is None:
        timestamp = datetime.now().strftime("%Y%m%d")
        args.output = os.path.join(SCRIPT_DIR, f"receipts_export_{timestamp}.csv")

    print("Receipt Export to Google Sheets CSV")
    print("=" * 50)
    print(f"Output file: {args.output}")
    print(f"Folders to process: {', '.join(args.folders)}")
    print()

    # Collect all receipts
    all_receipts = []
    for folder_name in args.folders:
        folder_path = os.path.join(BOOKKEEPING_DIR, folder_name)
        print(f"Processing: {folder_name}")
        receipts = load_json_files(folder_path)
        print(f"  Found {len(receipts)} receipts")
        all_receipts.extend(receipts)

    print()
    print(f"Total receipts: {len(all_receipts)}")

    # Extract data from all receipts
    rows = []
    for receipt in all_receipts:
        row = extract_receipt_data(receipt)
        rows.append(row)

    # Sort by date
    rows.sort(key=lambda x: x['date'] or '9999-99-99')

    # Write CSV
    fieldnames = ['date', 'vendor', 'description', 'amount', 'tax', 'total']
    if args.include_source:
        fieldnames.extend(['source_folder', 'source_file'])
    if args.include_review_status:
        fieldnames.append('needs_review')

    # Use Google Sheets friendly headers
    header_map = {
        'date': 'Date',
        'vendor': 'Vendor',
        'description': 'Description',
        'amount': 'Amount',
        'tax': 'Tax',
        'total': 'Total Amount',
        'source_folder': 'Source Folder',
        'source_file': 'Source File',
        'needs_review': 'Needs Review'
    }

    with open(args.output, 'w', newline='', encoding='utf-8') as csvfile:
        writer = csv.writer(csvfile)

        # Write header
        writer.writerow([header_map[f] for f in fieldnames])

        # Write data rows
        for row in rows:
            writer.writerow([row[f] for f in fieldnames])

    print(f"\nExported {len(rows)} receipts to: {args.output}")

    # Summary statistics
    total_amount = sum(float(r['total']) for r in rows if r['total'])
    needs_review_count = sum(1 for r in rows if r['needs_review'])

    print(f"\nSummary:")
    print(f"  Total amount: ${total_amount:,.2f}")
    print(f"  Receipts needing review: {needs_review_count}")
    print(f"\nTo import into Google Sheets:")
    print(f"  1. Open Google Sheets")
    print(f"  2. File > Import > Upload")
    print(f"  3. Select: {args.output}")
    print(f"  4. Choose 'Replace current sheet' or 'Insert new sheet'")

if __name__ == "__main__":
    main()
