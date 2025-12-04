# Receipt OCR Extraction Tool

A Claude Code-powered tool that extracts vendor, date, amounts, and tax from receipt images. Uses OCR + AI to automate receipt data extraction with 90%+ accuracy.

## Quick Start

1. Open this folder in Claude Code
2. Run `./ailearn.sh`
3. Say `"process /path/to/your/receipts/folder"`

That's it! Claude handles the rest.

## Requirements

### System Dependencies

```bash
# Ubuntu/Debian
sudo apt install tesseract-ocr

# macOS
brew install tesseract

# Verify installation
tesseract --version
```

### Python Dependencies

```bash
pip install requests pillow pytesseract
```

### Ollama (Local LLM)

The tool uses Ollama for initial OCR text structuring:

```bash
# Install Ollama (https://ollama.ai)
curl -fsSL https://ollama.ai/install.sh | sh

# Pull the required model
ollama pull llama3.2

# Start Ollama (runs on http://localhost:11434)
ollama serve
```

## Setup

### Option 1: Process Any Folder Directly

Just tell Claude Code:
```
process /path/to/your/receipts/folder
```

### Option 2: Configure a Default Receipts Location

Copy the example config and edit it:

```bash
cp config.sh.example config.sh
# Edit config.sh and set BOOKKEEPING to your receipts folder path
```

Or create it directly:

```bash
echo 'BOOKKEEPING="/path/to/your/receipts"' > config.sh
```

This enables the folder listing feature when you run `./ailearn.sh`.

## Folder Structure

Your receipts folder should contain subfolders with images:

```
/path/to/your/receipts/
├── business_meals/
│   ├── receipt1.jpg
│   └── receipt2.png
├── office_supplies/
│   └── receipt3.jpg
└── travel/
    ├── hotel.jpg
    └── flight.png
```

Supported image formats: `.jpg`, `.jpeg`, `.png`, `.webp`, `.gif`

## How It Works

### Step 1: You Say "process [folder]"

Claude runs OCR on every image and extracts:
- Vendor name
- Date
- Subtotal/amount
- Tax (with breakdown if multiple tax types)
- Total amount

### Step 2: Claude Fixes Errors Automatically

After OCR, Claude reads each receipt that failed validation (math doesn't add up, missing fields) and fixes them by re-reading the raw OCR text. Most errors get auto-corrected.

### Step 3: You Review the Few Remaining Issues

Claude reports how many receipts need human review (usually <10%). For those, you get a command to open a visual review tool.

## Commands

| Command | Description |
|---------|-------------|
| `"process /path/to/folder"` | Run OCR and extract data from all images |
| `"export [folder] to CSV"` | Create spreadsheet-ready CSV file |
| `"show folder status"` | Show processing status of all folders |
| `./ailearn.sh` | Show help and available folders |
| `./ailearn.sh kanban` | Show project kanban board |
| `./ailearn.sh status` | Detailed status of all folders |

## Output

For each image, a JSON file is created with the extracted data:

```json
{
  "vendor": "Office Depot",
  "date": "2024-03-15",
  "amount": 45.99,
  "tax": 3.68,
  "tax_breakdown": {
    "state_tax": 2.76,
    "local_tax": 0.92
  },
  "total_amount": 49.67,
  "needs_review": false,
  "ocr_text": "...",
  "validation": {
    "math_check": {
      "calculated_total": 49.67,
      "stated_total": 49.67,
      "math_ok": true
    }
  }
}
```

## Manual Review

When receipts need manual review:

```bash
python receipt_extract.py --folder "/path/to/folder" --review
```

This opens a side-by-side view of the receipt image and extracted data.

## Troubleshooting

### "Ollama not running"
```bash
ollama serve
```

### "Tesseract not found"
Install Tesseract OCR (see Requirements above)

### "No images found"
Ensure your folder contains `.jpg`, `.jpeg`, or `.png` files

### Poor OCR quality
- Ensure images are well-lit and not blurry
- Rotate images so text is upright
- Crop to just the receipt

## License

MIT
