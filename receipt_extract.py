#!/usr/bin/env python3
"""
Receipt/Invoice OCR Tool v3
Extracts structured bookkeeping data from receipt images using:
1. Tesseract OCR for text extraction
2. Ollama LLM (text-only) for structuring data into JSON
"""

import argparse
import json
import os
import re
import sys
import io
import time
from datetime import datetime
from pathlib import Path

try:
    import requests
except ImportError:
    print("Error: 'requests' package not installed. Run: pip install requests")
    sys.exit(1)

try:
    from PIL import Image, ExifTags, ImageOps
except ImportError:
    print("Error: 'pillow' package not installed. Run: pip install pillow")
    sys.exit(1)

try:
    import pytesseract
except ImportError:
    print("Error: 'pytesseract' package not installed. Run: pip install pytesseract")
    sys.exit(1)

SUPPORTED_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.gif'}
DEFAULT_MODEL = 'llama3.2'  # Text-only model, no vision needed
OLLAMA_API_URL = 'http://localhost:11434/api/generate'

# =============================================================================
# CLAUDE API CONFIGURATION (for hybrid mode)
# =============================================================================
CLAUDE_API_URL = 'https://api.anthropic.com/v1/messages'
CLAUDE_MODEL = 'claude-sonnet-4-20250514'  # Good balance of cost/quality
DIFFICULTY_THRESHOLD = 0.6  # Receipts above this score use Claude

# Default bookkeeping folder for few-shot examples
DEFAULT_BOOKKEEPING_PATH = Path('/home/caile/Documents/intellimass/bookkeeping')


def get_claude_api_key() -> str | None:
    """Get Claude API key from environment or config file."""
    # Check environment variable first
    api_key = os.environ.get('ANTHROPIC_API_KEY')
    if api_key:
        return api_key

    # Check config file
    config_path = Path.home() / '.config' / 'receipt-ocr' / 'config.json'
    if config_path.exists():
        try:
            with open(config_path) as f:
                config = json.load(f)
                return config.get('anthropic_api_key')
        except:
            pass
    return None


def call_claude_api(prompt: str, api_key: str) -> str:
    """Call Claude API for extraction."""
    headers = {
        'Content-Type': 'application/json',
        'x-api-key': api_key,
        'anthropic-version': '2023-06-01'
    }

    payload = {
        'model': CLAUDE_MODEL,
        'max_tokens': 1500,
        'temperature': 0.1,
        'messages': [
            {'role': 'user', 'content': prompt}
        ]
    }

    response = requests.post(CLAUDE_API_URL, headers=headers, json=payload, timeout=60)
    response.raise_for_status()

    result = response.json()
    return result['content'][0]['text']


def score_receipt_difficulty(ocr_text: str, ocr_quality_score: float) -> float:
    """
    Score how 'difficult' a receipt is (0-1, higher = harder).
    Used to decide whether to use Claude API or local Ollama.
    """
    score = 0.0
    text_lower = ocr_text.lower()

    # Base difficulty from OCR quality (inverted - lower quality = higher difficulty)
    if ocr_quality_score < 100:
        score += 0.3
    if ocr_quality_score < 50:
        score += 0.2

    # Check for clear structure markers
    structure_markers = ['subtotal', 'total', 'tax', 'gst', 'pst', 'hst']
    found_markers = sum(1 for m in structure_markers if m in text_lower)
    if found_markers < 2:
        score += 0.25

    # Check for garbage characters (OCR noise)
    garbage_chars = len(re.findall(r'[^\w\s$.,\-/:@#]', ocr_text))
    garbage_ratio = garbage_chars / max(len(ocr_text), 1)
    if garbage_ratio > 0.1:
        score += 0.15

    # Check text length (very short or very long = harder)
    if len(ocr_text) < 200 or len(ocr_text) > 3000:
        score += 0.1

    return min(score, 1.0)


def select_llm_backend(ocr_text: str, ocr_quality_score: float,
                       claude_api_key: str | None,
                       force_claude: bool = False) -> str:
    """
    Select which LLM backend to use.
    Returns: 'ollama' or 'claude'
    """
    if force_claude and claude_api_key:
        return 'claude'

    if not claude_api_key:
        return 'ollama'

    difficulty = score_receipt_difficulty(ocr_text, ocr_quality_score)

    if difficulty > DIFFICULTY_THRESHOLD:
        return 'claude'

    return 'ollama'


# =============================================================================
# FEW-SHOT LEARNING: Learn from manually edited receipts
# =============================================================================

class FewShotExampleManager:
    """Manages few-shot examples from manually edited receipts."""

    def __init__(self, search_paths: list = None):
        self.examples = []
        self.search_paths = search_paths or [DEFAULT_BOOKKEEPING_PATH]
        self._load_examples()

    def _load_examples(self):
        """Load all manually edited receipts as potential examples."""
        for base_path in self.search_paths:
            if not base_path.exists():
                continue

            for json_path in base_path.rglob('*.json'):
                try:
                    with open(json_path) as f:
                        data = json.load(f)

                    validation = data.get('validation', {})
                    # Only use successfully edited examples (manually edited + math_ok)
                    if validation.get('manually_edited') or validation.get('manually_approved'):
                        math_check = validation.get('math_check', {})
                        if math_check.get('math_ok', False):
                            self.examples.append({
                                'path': str(json_path),
                                'ocr_text': data.get('ocr_text', ''),
                                'data': data.get('data', {}),
                                'vendor': data.get('data', {}).get('vendor', ''),
                                'receipt_type': data.get('data', {}).get('receipt_type', '')
                            })
                except (json.JSONDecodeError, IOError):
                    continue

    def find_similar_examples(self, ocr_text: str, n: int = 2) -> list:
        """Find n most similar examples based on OCR text keyword overlap."""
        if not self.examples:
            return []

        # Extract keywords (4+ char words)
        target_keywords = set(re.findall(r'\b[a-zA-Z]{4,}\b', ocr_text.lower()))

        if not target_keywords:
            return []

        scored = []
        for ex in self.examples:
            ex_keywords = set(re.findall(r'\b[a-zA-Z]{4,}\b', ex['ocr_text'].lower()))
            if not ex_keywords:
                continue

            # Jaccard similarity
            overlap = len(target_keywords & ex_keywords) / len(target_keywords | ex_keywords)
            scored.append((overlap, ex))

        scored.sort(reverse=True, key=lambda x: x[0])
        return [ex for _, ex in scored[:n]]

    def format_example(self, example: dict) -> str:
        """Format a single example for inclusion in prompt."""
        data = example['data']
        ocr_preview = example['ocr_text'][:400].replace('\n', ' ')

        return f"""
OCR TEXT SNIPPET:
{ocr_preview}...

CORRECT EXTRACTION:
{{
  "date": "{data.get('date', 'null')}",
  "vendor": "{data.get('vendor', 'N/A')}",
  "description": "{data.get('description', 'N/A')[:50]}",
  "subtotal_before_tax": {data.get('amount', 'null')},
  "total_tax": {data.get('tax', 'null')},
  "final_total": {data.get('total_amount', 'null')}
}}"""

    def build_few_shot_section(self, ocr_text: str, n: int = 2) -> str:
        """Build the few-shot examples section for the prompt."""
        similar = self.find_similar_examples(ocr_text, n=n)

        if not similar:
            return ""

        section = "\n\n--- EXAMPLES FROM SIMILAR RECEIPTS (for reference) ---\n"
        for i, ex in enumerate(similar, 1):
            section += f"\nEXAMPLE {i}:"
            section += self.format_example(ex)
        section += "\n--- END EXAMPLES ---\n"

        return section


# Global instance (lazy loaded)
_few_shot_manager = None


def get_few_shot_manager() -> FewShotExampleManager:
    """Get or create the global FewShotExampleManager instance."""
    global _few_shot_manager
    if _few_shot_manager is None:
        _few_shot_manager = FewShotExampleManager()
    return _few_shot_manager


# =============================================================================
# SMART REPROCESSING: Preserve manual edits
# =============================================================================

def smart_merge_extraction(existing_data: dict, new_extraction: dict) -> dict:
    """
    Merge new extraction with existing data, preserving manually edited fields.

    Rules:
    - Preserve label fields (vendor, description, date) if they have real values
    - Preserve numeric fields if math was validated
    - Track which fields were preserved vs updated
    """
    existing_receipt = existing_data.get('data', {})
    new_receipt = new_extraction.get('data', {})
    existing_validation = existing_data.get('validation', {})

    # Fields to potentially preserve
    label_fields = ['vendor', 'description', 'date']
    numeric_fields = ['amount', 'tax', 'total_amount', 'discount']

    preserved = []
    updated = []

    # Check if existing was manually edited and math validated
    was_edited = existing_validation.get('manually_edited') or existing_validation.get('manually_approved')
    math_ok = existing_validation.get('math_check', {}).get('math_ok', False)

    if was_edited:
        # Preserve label fields that have real values
        for field in label_fields:
            old_val = existing_receipt.get(field)
            if old_val and old_val not in ['N/A', 'null', None, '']:
                new_receipt[field] = old_val
                preserved.append(field)
            else:
                updated.append(field)

        # For numeric fields, preserve if math was validated
        if math_ok:
            for field in numeric_fields:
                old_val = existing_receipt.get(field)
                if old_val and old_val not in ['N/A', 'null', 'None', None, '']:
                    new_receipt[field] = old_val
                    preserved.append(field)
                else:
                    updated.append(field)

    new_extraction['data'] = new_receipt
    new_extraction['validation']['fields_preserved'] = preserved
    new_extraction['validation']['fields_updated'] = updated
    new_extraction['validation']['merged_with_manual'] = len(preserved) > 0

    return new_extraction


# =============================================================================
# END HYBRID/FEW-SHOT/SMART REPROCESSING SECTION
# =============================================================================


# Prompt for structuring OCR text into JSON
EXTRACTION_PROMPT = """You are a receipt data extractor. Below is OCR text extracted from a receipt/invoice image.
The text may have OCR errors, line breaks in odd places, or jumbled formatting.

Your job is to carefully parse this text and extract the key bookkeeping fields.

OCR TEXT:
---
{ocr_text}
---

Extract into this EXACT JSON structure:

{{
  "date": "the transaction date (look for date patterns like MM/DD/YY, Month DD, YYYY, etc.)",
  "vendor": "store/company name - see VENDOR EXTRACTION RULES below",
  "description": "brief description of items purchased - see DESCRIPTION EXTRACTION RULES below",
  "subtotal_before_tax": "amount BEFORE tax is added - look for 'Subtotal', 'Sub-total', 'Total before tax'",
  "discount": "any coupon, discount, or savings amount (as positive number), or 0 if none",
  "tax_details": {{
    "pst": "Provincial Sales Tax amount - look for PST, RST, QST, or similar (may appear as 'Estimated PST' or 'PST/RST/QST')",
    "gst": "GST amount - look for GST, GST/HST, or 'Estimated GST'",
    "hst": "HST amount (if HST instead of GST+PST) or null",
    "other_tax": "any other tax amount or null",
    "other_tax_name": "name of other tax if present"
  }},
  "total_tax": "SUM of all individual taxes (pst + gst + hst + other_tax)",
  "final_total": "THE GRAND TOTAL / FINAL AMOUNT PAID - the LARGEST dollar amount, usually at the bottom",
  "order_number": "order/receipt/invoice number or null",
  "payment_method": "how it was paid or null",
  "currency": "CAD, USD, etc.",
  "receipt_type": "retail, online_order, restaurant, invoice, etc.",
  "confidence": {{
    "vendor": "high/low - high ONLY if you found a clear store/company name (not an address or random text)",
    "description": "high/low - high ONLY if you could clearly read item names from the receipt",
    "subtotal": "high/low - high ONLY if you found an explicit subtotal label with a number",
    "tax": "high/low - high ONLY if you found explicit tax labels (GST/PST/HST) with numbers",
    "total": "high/low - high ONLY if you found an explicit total/grand total with a number"
  }},
  "uncertain_fields": ["list any field names where you had to guess or aren't sure - empty array if all certain"]
}}

CRITICAL RULES - READ CAREFULLY:

1. ONLY extract values you can ACTUALLY SEE in the OCR text above
2. If a value is not clearly visible in the text, use null - DO NOT GUESS OR MAKE UP NUMBERS
3. total_tax = sum of individual taxes (pst + gst + hst). Calculate from what you see, don't invent.
4. final_total is the GRAND TOTAL - usually the largest dollar amount near the bottom
5. subtotal_before_tax is the pre-tax amount - look for "Subtotal", "Sub Total", etc.

ANTI-HALLUCINATION RULES:
- If you cannot find a clear subtotal in the text, use null - do NOT guess a round number
- If you cannot find tax amounts, use null or 0 - do NOT invent plausible-looking values
- Every number you output MUST appear somewhere in the OCR text above
- When in doubt, use null rather than guessing

ZERO-TAX HANDLING:
- If taxes show as $0.00, set those fields to 0
- If no tax information appears at all, use null (not 0)

VENDOR EXTRACTION RULES:
- Look at the TOP of the receipt for the store/company name
- Common vendors: Amazon, Walmart, Costco, Canadian Tire, Home Depot, Staples, restaurants, etc.
- The vendor is usually in LARGE TEXT or a LOGO at the very top
- DO NOT use: shipping addresses, "Ship to:", customer names, or website URLs as the vendor
- If the OCR shows garbled text at the top, look for recognizable brand names anywhere in the text
- For online orders (Amazon, etc.), the vendor is the platform name, not the seller
- If you cannot determine a clear vendor name, set confidence.vendor = "low"

DESCRIPTION EXTRACTION RULES:
- Read the ITEM LINES on the receipt - these are the products/services purchased
- Create a brief, clean summary like: "USB cables, phone charger" or "Lunch - burger and fries"
- DO NOT include: prices, quantities, SKU numbers, or random OCR characters
- DO NOT copy garbled OCR text - only include words you can clearly read
- If items are unreadable, describe by category: "office supplies", "groceries", "restaurant meal"
- If you cannot read any item names clearly, set confidence.description = "low"

VALIDATION: subtotal_before_tax - discount + total_tax should approximately equal final_total

OTHER RULES:
- Use null for fields you cannot find - NEVER invent data
- For dollar amounts, include ONLY the number (no $ symbol)
- For description, summarize items you can actually read - no OCR garbage

Return ONLY valid JSON, no other text."""


def score_ocr_quality(text: str) -> float:
    """Score OCR output quality by looking for recognizable receipt patterns."""
    score = 0
    text_lower = text.lower()

    # High-value receipt keywords (these are strong indicators of readable text)
    high_value_words = ['total', 'subtotal', 'tax', 'gst', 'pst', 'hst', 'order', 'amazon', 'invoice']
    for word in high_value_words:
        if word in text_lower:
            score += 50  # High weight - these words rarely appear in garbage

    # Medium-value receipt words
    medium_words = [
        'amount', 'paid', 'change', 'cash', 'credit', 'debit', 'visa', 'mastercard',
        'receipt', 'item', 'qty', 'price', 'shipping', 'delivery', 'payment',
        'thank', 'walmart', 'costco', 'store', 'shop', 'november', 'december',
        'january', 'february', 'sold', 'purchased'
    ]
    for word in medium_words:
        if word in text_lower:
            score += 20

    # Prices with exactly 2 decimal places (very specific pattern for currency)
    prices = re.findall(r'\$\d+\.\d{2}|\d+\.\d{2}(?!\d)', text)
    score += len(prices) * 15  # High weight for valid prices

    # Date patterns (various formats)
    date_patterns = [
        r'\d{1,2}/\d{1,2}/\d{2,4}',  # MM/DD/YYYY or DD/MM/YYYY
        r'\d{1,2}-\d{1,2}-\d{2,4}',  # MM-DD-YYYY
        r'(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}',  # Month DD
    ]
    for pattern in date_patterns:
        if re.search(pattern, text_lower):
            score += 30

    # Bonus for having multiple high-value indicators together
    high_value_count = sum(1 for w in high_value_words if w in text_lower)
    if high_value_count >= 3:
        score *= 1.5  # Strong bonus for multiple receipt indicators

    # Penalize if NO receipt keywords found but lots of text (likely garbage)
    if high_value_count == 0 and len(text) > 500:
        score *= 0.3

    return score


def fix_image_rotation(image_path: Path, debug: bool = False) -> Image.Image:
    """Load image and fix rotation - tries multiple methods to ensure text is upright."""
    img = Image.open(image_path)

    # First, apply EXIF transpose (handles all EXIF orientation cases)
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass

    # Convert to RGB if necessary
    if img.mode in ('RGBA', 'P'):
        img = img.convert('RGB')

    # Try all 4 rotations and pick the one with the most readable text
    import tempfile
    import os

    best_img = img
    best_score = -1
    best_rotation = 0
    rotation_scores = {}

    for rotation in [0, 90, 180, 270]:
        try:
            if rotation == 0:
                test_img = img
            else:
                test_img = img.rotate(rotation, expand=True)

            # Save to temp file
            with tempfile.NamedTemporaryFile(suffix='.jpg', delete=False) as tmp:
                test_img.save(tmp.name, format='JPEG', quality=95)
                tmp_path = tmp.name

            # Get OCR text and confidence
            try:
                # Get raw text for pattern matching
                custom_config = r'--oem 3 --psm 6'
                ocr_text = pytesseract.image_to_string(tmp_path, config=custom_config)

                # Get confidence data
                data = pytesseract.image_to_data(tmp_path, output_type=pytesseract.Output.DICT)
                confidences = [int(c) for c in data['conf'] if int(c) > 0]
                avg_conf = sum(confidences) / len(confidences) if confidences else 0

                # Score based on recognizable patterns (most important)
                pattern_score = score_ocr_quality(ocr_text)

                # Combine: pattern recognition is primary, confidence is secondary
                # Pattern score can range 0-200+, confidence 0-100
                combined_score = pattern_score * 2 + avg_conf

                rotation_scores[rotation] = {
                    'pattern': pattern_score,
                    'conf': avg_conf,
                    'combined': combined_score,
                    'text_preview': ocr_text[:100].replace('\n', ' ')
                }

                if combined_score > best_score:
                    best_score = combined_score
                    best_img = test_img
                    best_rotation = rotation

            except Exception as e:
                rotation_scores[rotation] = {'error': str(e)}

            os.unlink(tmp_path)

        except Exception:
            continue

    if debug:
        print(f"\n    Rotation scores for {image_path.name}:")
        for rot, scores in rotation_scores.items():
            if 'error' in scores:
                print(f"      {rot}°: ERROR - {scores['error']}")
            else:
                print(f"      {rot}°: pattern={scores['pattern']:.1f}, conf={scores['conf']:.1f}, combined={scores['combined']:.1f}")
                print(f"           text: {scores['text_preview'][:60]}...")
        print(f"    Selected: {best_rotation}°")

    return best_img


def extract_text_ocr(image_path: Path, debug: bool = False) -> str:
    """Extract text from image using Tesseract OCR."""
    img = fix_image_rotation(image_path, debug=debug)

    # Save to temp file for tesseract (some versions don't handle PIL objects well)
    import tempfile
    with tempfile.NamedTemporaryFile(suffix='.jpg', delete=False) as tmp:
        img.save(tmp.name, format='JPEG', quality=95)
        tmp_path = tmp.name

    try:
        # Use tesseract with optimized settings for receipts
        custom_config = r'--oem 3 --psm 6'
        text = pytesseract.image_to_string(tmp_path, config=custom_config)
    finally:
        import os
        os.unlink(tmp_path)

    return text.strip()


def parse_json_response(response_text: str) -> dict:
    """Extract JSON from model response that may contain extra text."""
    json_text = response_text.strip()

    # Look for JSON in code blocks first
    if '```' in json_text:
        match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', json_text, re.DOTALL)
        if match:
            json_text = match.group(1).strip()

    # If no code block, try to find JSON object directly
    if not json_text.startswith('{'):
        start = json_text.find('{')
        end = json_text.rfind('}')
        if start != -1 and end != -1:
            json_text = json_text[start:end+1]

    return json.loads(json_text)


def check_ollama_running() -> bool:
    """Check if Ollama server is running."""
    try:
        response = requests.get('http://localhost:11434/api/tags', timeout=5)
        return response.status_code == 200
    except requests.exceptions.ConnectionError:
        return False


def check_model_available(model: str) -> bool:
    """Check if the specified model is available."""
    try:
        response = requests.get('http://localhost:11434/api/tags', timeout=5)
        if response.status_code == 200:
            models = response.json().get('models', [])
            model_names = [m['name'] for m in models]
            # Check for exact match or partial match (e.g., 'llama3.2' matches 'llama3.2:latest')
            return any(model in name or name.startswith(model) for name in model_names)
        return False
    except:
        return False


def safe_float(value) -> float:
    """Safely convert a value to float, handling None, 'null', 'None', etc."""
    if value is None or value == 'null' or value == 'N/A' or value == '' or value == 'None':
        return 0.0
    try:
        if isinstance(value, str):
            value = value.replace('$', '').replace(',', '').strip()
        return float(value)
    except (ValueError, TypeError):
        return 0.0


# =============================================================================
# ANTI-HALLUCINATION: Verify extracted values exist in OCR text
# =============================================================================

def extract_ocr_numbers(ocr_text: str) -> set:
    """
    Extract all potential dollar amounts from OCR text.
    Returns set of normalized string representations for comparison.
    """
    numbers = set()

    # Pattern for dollar amounts with various formats
    # Matches: $123.45, 123.45, $1,234.56, 1234.56, etc.
    patterns = [
        r'\$?\s*([\d,]+\.\d{2})\b',      # Standard format with 2 decimals
        r'\$?\s*([\d,]+\.\d{1})\b',      # 1 decimal (sometimes OCR misses)
        r'\$?\s*([\d]+)\b',               # Integer amounts
    ]

    for pattern in patterns:
        for match in re.finditer(pattern, ocr_text):
            num_str = match.group(1).replace(',', '').replace(' ', '')
            try:
                num = float(num_str)
                # Store normalized forms for comparison
                numbers.add(f"{num:.2f}")           # 2 decimal places
                numbers.add(f"{num:.0f}")           # Integer form
                numbers.add(num_str)                # Original form
            except ValueError:
                continue

    return numbers


def verify_value_in_ocr(value, ocr_text: str, tolerance: float = 0.05) -> dict:
    """
    Check if a numeric value appears in the OCR text.
    Uses fuzzy matching to handle OCR artifacts and formatting variations.

    Returns:
        {
            'found': bool,
            'exact_match': bool,
            'close_match': bool,
            'matched_value': str or None,
            'confidence': 'verified' | 'likely' | 'not_found'
        }
    """
    if value is None or value in ['null', 'N/A', 'None', '', '0']:
        return {'found': True, 'exact_match': True, 'confidence': 'verified', 'matched_value': None}

    try:
        num = float(str(value).replace('$', '').replace(',', '').strip())
    except (ValueError, TypeError):
        return {'found': False, 'exact_match': False, 'confidence': 'not_found', 'matched_value': None}

    # Skip verification for zero values
    if num == 0:
        return {'found': True, 'exact_match': True, 'confidence': 'verified', 'matched_value': '0'}

    ocr_numbers = extract_ocr_numbers(ocr_text)
    num_str_2d = f"{num:.2f}"
    num_str_int = f"{num:.0f}"

    # Check for exact match
    if num_str_2d in ocr_numbers or num_str_int in ocr_numbers:
        return {
            'found': True,
            'exact_match': True,
            'close_match': False,
            'matched_value': num_str_2d,
            'confidence': 'verified'
        }

    # Check for close matches (within tolerance) - handles OCR digit confusion
    for ocr_num_str in ocr_numbers:
        try:
            ocr_num = float(ocr_num_str)
            if abs(ocr_num - num) <= tolerance:
                return {
                    'found': True,
                    'exact_match': False,
                    'close_match': True,
                    'matched_value': ocr_num_str,
                    'confidence': 'likely'
                }
        except ValueError:
            continue

    # Not found - potential hallucination
    return {
        'found': False,
        'exact_match': False,
        'close_match': False,
        'matched_value': None,
        'confidence': 'not_found'
    }


def validate_date(date_str: str, ocr_text: str) -> dict:
    """
    Validate LLM-extracted date and attempt regex extraction if invalid.

    Returns:
        {
            'date': str or None,
            'source': 'llm' | 'regex' | 'none',
            'valid': bool,
            'issues': list of str,
            'confidence': 'high' | 'medium' | 'low'
        }
    """
    issues = []

    if not date_str or date_str in ['null', 'N/A', 'None', '']:
        # Try regex extraction from OCR
        extracted = extract_date_from_ocr(ocr_text)
        if extracted:
            return {
                'date': extracted,
                'source': 'regex',
                'valid': True,
                'issues': ['LLM returned null, extracted via regex'],
                'confidence': 'medium'
            }
        return {
            'date': None,
            'source': 'none',
            'valid': False,
            'issues': ['No date found'],
            'confidence': 'low'
        }

    # Check for obviously wrong years
    year_match = re.search(r'(\d{4})', str(date_str))
    if year_match:
        year = int(year_match.group(1))
        if year < 2020 or year > 2026:
            issues.append(f'Unlikely year: {year}')
            # Try regex extraction
            extracted = extract_date_from_ocr(ocr_text)
            if extracted:
                return {
                    'date': extracted,
                    'source': 'regex',
                    'valid': True,
                    'issues': issues + ['Corrected via regex'],
                    'confidence': 'medium'
                }
            return {
                'date': date_str,
                'source': 'llm',
                'valid': False,
                'issues': issues,
                'confidence': 'low'
            }

    # Check for 2-digit year and validate
    year_2d_match = re.search(r'[/-](\d{2})$', str(date_str))
    if year_2d_match:
        year_2d = int(year_2d_match.group(1))
        if year_2d < 20 or year_2d > 26:
            if year_2d > 50:  # Likely 1900s
                issues.append(f'Unlikely 2-digit year: {year_2d}')

    return {
        'date': date_str,
        'source': 'llm',
        'valid': len(issues) == 0,
        'issues': issues,
        'confidence': 'high' if len(issues) == 0 else 'medium'
    }


def extract_date_from_ocr(ocr_text: str) -> str | None:
    """Extract date from OCR text using regex patterns."""
    patterns = [
        # MM/DD/YYYY or DD/MM/YYYY
        (r'(\d{1,2})[/-](\d{1,2})[/-](20\d{2})', lambda m: f"{m.group(1)}/{m.group(2)}/{m.group(3)}"),
        # MM/DD/YY or DD/MM/YY
        (r'(\d{1,2})[/-](\d{1,2})[/-](2[0-6])\b', lambda m: f"{m.group(1)}/{m.group(2)}/20{m.group(3)}"),
        # Month DD, YYYY
        (r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+(20\d{2})',
         lambda m: f"{m.group(1)} {m.group(2)}, {m.group(3)}"),
        # YYYY-MM-DD (ISO)
        (r'(20\d{2})[/-](\d{1,2})[/-](\d{1,2})', lambda m: f"{m.group(1)}-{m.group(2)}-{m.group(3)}"),
    ]

    for pattern, formatter in patterns:
        match = re.search(pattern, ocr_text, re.IGNORECASE)
        if match:
            return formatter(match)

    return None


def validate_amounts(data: dict, ocr_text: str) -> dict:
    """
    Validate extracted amounts for sanity.

    Returns:
        {
            'issues': list of str,
            'corrections': dict,
            'tax_rate_reasonable': bool,
            'amounts_reasonable': bool,
            'hallucination_flags': list of dict
        }
    """
    issues = []
    corrections = {}
    hallucination_flags = []

    subtotal = safe_float(data.get('subtotal_before_tax') or data.get('amount'))
    total_tax = safe_float(data.get('total_tax') or data.get('tax'))
    final_total = safe_float(data.get('final_total') or data.get('total_amount'))

    # Check for extreme values (likely decimal placement errors)
    MAX_REASONABLE_AMOUNT = 10000.0

    for field, value, label in [
        ('subtotal_before_tax', subtotal, 'Subtotal'),
        ('total_tax', total_tax, 'Tax'),
        ('final_total', final_total, 'Total')
    ]:
        if value > MAX_REASONABLE_AMOUNT:
            issues.append(f'{label} ${value:.2f} exceeds ${MAX_REASONABLE_AMOUNT} - likely decimal error')
            # Check if a corrected value exists in OCR
            corrected = value / 100  # Try moving decimal 2 places
            verify_result = verify_value_in_ocr(corrected, ocr_text)
            if verify_result['found']:
                corrections[field] = corrected
                issues.append(f'  Suggested correction: ${corrected:.2f}')

    # Check tax rate reasonableness (Canadian taxes typically 5-15%)
    tax_rate_reasonable = True
    if subtotal > 0 and total_tax > 0:
        tax_rate = (total_tax / subtotal) * 100
        if tax_rate < 0 or tax_rate > 20:
            tax_rate_reasonable = False
            issues.append(f'Tax rate {tax_rate:.1f}% is unusual (expected 5-15%)')

    # Check for impossible relationships
    amounts_reasonable = True
    if total_tax > subtotal and subtotal > 0:
        amounts_reasonable = False
        issues.append('Tax exceeds subtotal - impossible')

    if final_total > 0 and subtotal > final_total and total_tax >= 0:
        amounts_reasonable = False
        issues.append('Subtotal exceeds total with positive tax - impossible')

    # Verify each numeric field exists in OCR
    fields_to_verify = [
        ('subtotal_before_tax', data.get('subtotal_before_tax') or data.get('amount')),
        ('total_tax', data.get('total_tax') or data.get('tax')),
        ('final_total', data.get('final_total') or data.get('total_amount'))
    ]

    for field_name, field_value in fields_to_verify:
        verify_result = verify_value_in_ocr(field_value, ocr_text)
        if not verify_result['found'] and safe_float(field_value) > 0:
            hallucination_flags.append({
                'field': field_name,
                'value': field_value,
                'reason': 'Value not found in OCR text'
            })

    return {
        'issues': issues,
        'corrections': corrections,
        'tax_rate_reasonable': tax_rate_reasonable,
        'amounts_reasonable': amounts_reasonable,
        'hallucination_flags': hallucination_flags
    }


def comprehensive_validation(extracted_data: dict, ocr_text: str) -> dict:
    """
    Run all validation checks and produce unified confidence report.
    """
    # Get the data dict (handle both LLM output format and stored format)
    data = extracted_data.get('data', extracted_data)

    # 1. Verify numeric values exist in OCR
    ocr_verification = {}
    fields_to_check = [
        ('subtotal', data.get('subtotal_before_tax') or data.get('amount')),
        ('tax', data.get('total_tax') or data.get('tax')),
        ('total', data.get('final_total') or data.get('total_amount')),
        ('discount', data.get('discount'))
    ]

    for field_name, field_value in fields_to_check:
        ocr_verification[field_name] = verify_value_in_ocr(field_value, ocr_text)

    # 2. Validate date
    date_validation = validate_date(
        data.get('date'),
        ocr_text
    )

    # 3. Validate amounts
    amount_validation = validate_amounts(data, ocr_text)

    # 4. Calculate hallucination risk
    hallucination_count = sum(1 for v in ocr_verification.values() if not v['found'])
    hallucination_count += len(amount_validation['hallucination_flags'])

    if hallucination_count == 0:
        hallucination_risk = 'low'
    elif hallucination_count <= 1:
        hallucination_risk = 'medium'
    else:
        hallucination_risk = 'high'

    # 5. Calculate overall confidence
    confidence_score = 100
    review_reasons = []

    # Deduct for OCR verification failures
    for field, result in ocr_verification.items():
        if not result['found']:
            confidence_score -= 25
            review_reasons.append(f'{field} not found in OCR')

    # Deduct for date issues
    if not date_validation['valid']:
        confidence_score -= 20
        review_reasons.extend(date_validation['issues'])

    # Deduct for amount issues
    if not amount_validation['amounts_reasonable']:
        confidence_score -= 30
        review_reasons.append('Amount sanity check failed')

    if not amount_validation['tax_rate_reasonable']:
        confidence_score -= 15
        review_reasons.append('Tax rate unusual')

    # Map score to confidence level
    if confidence_score >= 80:
        overall_confidence = 'high'
    elif confidence_score >= 50:
        overall_confidence = 'medium'
    else:
        overall_confidence = 'low'

    needs_review = overall_confidence == 'low' or hallucination_risk == 'high'

    return {
        'overall_confidence': overall_confidence,
        'confidence_score': confidence_score,
        'hallucination_risk': hallucination_risk,
        'ocr_verification': ocr_verification,
        'date_validation': date_validation,
        'amount_validation': amount_validation,
        'needs_review': needs_review,
        'review_reasons': review_reasons
    }


# =============================================================================
# END ANTI-HALLUCINATION SECTION
# =============================================================================


def clean_description(text: str) -> str:
    """Clean up OCR artifacts from description text."""
    if not text or text == 'N/A':
        return text

    # Remove isolated single characters surrounded by spaces
    text = re.sub(r'\s+[a-zA-Z]\s+', ' ', text)
    # Remove excessive punctuation sequences
    text = re.sub(r'[^\w\s$.,/-]{2,}', ' ', text)
    # Remove common OCR garbage patterns
    text = re.sub(r'\s+[|;:]+\s+', ' ', text)
    # Normalize whitespace
    text = ' '.join(text.split())
    # Truncate to reasonable length
    if len(text) > 200:
        text = text[:197] + '...'

    return text.strip()


def reconcile_tax_values(data: dict) -> dict:
    """Cross-validate and fix tax values if LLM confused fields."""
    tax_details = data.get('tax_details', {})

    # Calculate sum of individual taxes
    individual_sum = (
        safe_float(tax_details.get('pst')) +
        safe_float(tax_details.get('gst')) +
        safe_float(tax_details.get('hst')) +
        safe_float(tax_details.get('other_tax'))
    )

    total_tax = safe_float(data.get('total_tax'))
    final_total = safe_float(data.get('final_total'))
    subtotal = safe_float(data.get('subtotal_before_tax'))
    discount = abs(safe_float(data.get('discount')))

    # Check for common LLM mistakes
    tax_was_fixed = False

    # If total_tax equals final_total, LLM definitely confused the fields
    if total_tax > 0 and abs(total_tax - final_total) < 0.01:
        if individual_sum > 0:
            data['total_tax'] = individual_sum
            tax_was_fixed = True

    # If total_tax is greater than final_total, it's wrong
    elif total_tax > final_total and final_total > 0:
        if individual_sum > 0:
            data['total_tax'] = individual_sum
            tax_was_fixed = True

    # If individual sum is available and differs significantly from total_tax, use individual sum
    elif individual_sum > 0 and abs(total_tax - individual_sum) > 1.0:
        data['total_tax'] = individual_sum
        tax_was_fixed = True

    # NEW: Calculate implied tax from totals and use if it's better
    if subtotal > 0 and final_total > 0:
        implied_tax = final_total - subtotal + discount
        current_tax = safe_float(data.get('total_tax'))

        # If implied tax is reasonable and differs significantly from current
        if implied_tax >= 0 and abs(implied_tax - current_tax) > 1.0:
            # Use implied tax if it's reasonable (< 20% of subtotal for typical Canadian tax)
            if implied_tax < subtotal * 0.20:
                data['total_tax'] = round(implied_tax, 2)
                tax_was_fixed = True

    # NEW: Zero-tax sanity check
    # If all individual taxes are 0/null but total_tax > 0, and implied tax is ~0
    current_tax = safe_float(data.get('total_tax'))
    if individual_sum == 0 and current_tax > 0:
        if subtotal > 0:
            implied_tax = final_total - subtotal + discount
            # If implied tax is essentially zero, LLM made up a tax amount
            if abs(implied_tax) < 0.10:
                data['total_tax'] = 0
                tax_was_fixed = True

    # Store whether we fixed the tax
    data['_tax_reconciled'] = tax_was_fixed

    return data


def validate_math(data: dict) -> dict:
    """Check if the extracted numbers make mathematical sense."""
    subtotal = safe_float(data.get('subtotal_before_tax'))
    total_tax = safe_float(data.get('total_tax'))
    final_total = safe_float(data.get('final_total'))
    discount = abs(safe_float(data.get('discount')))  # Always positive

    # Calculate expected total: subtotal - discount + tax = final_total
    expected_total = subtotal - discount + total_tax

    # Calculate difference
    difference = final_total - expected_total

    # Determine confidence level based on how close the math is
    # TIGHTER TOLERANCES: $0.05 = high, $0.10 = medium, $0.50 = needs_attention, >$0.50 = low
    if final_total == 0:
        confidence = 'low'
        math_ok = False
    elif abs(difference) < 0.05:
        confidence = 'high'
        math_ok = True
    elif abs(difference) < 0.10:
        confidence = 'medium'
        math_ok = True
    elif abs(difference) < 0.50:
        confidence = 'needs_attention'
        math_ok = True  # Still acceptable but flagged
    else:
        confidence = 'low'
        math_ok = False

    # Tax component validation
    tax_details = data.get('tax_details', {})
    individual_taxes = (
        safe_float(tax_details.get('pst')) +
        safe_float(tax_details.get('gst')) +
        safe_float(tax_details.get('hst')) +
        safe_float(tax_details.get('other_tax'))
    )

    # Tighter tax sum tolerance: $0.02 instead of $0.05
    tax_sum_ok = abs(individual_taxes - total_tax) < 0.02 if total_tax > 0 else True

    return {
        'subtotal': subtotal,
        'discount': discount,
        'total_tax': total_tax,
        'final_total': final_total,
        'expected_total': round(expected_total, 2),
        'math_ok': math_ok,
        'tax_sum_ok': tax_sum_ok,
        'difference': round(difference, 2),
        'confidence': confidence
    }


def extract_from_image(image_path: Path, model: str, quiet: bool = False, debug: bool = False,
                       use_claude: bool = False, hybrid: bool = False, few_shot: bool = False) -> dict:
    """
    Extract receipt data: OCR first, then LLM to structure.

    Args:
        image_path: Path to receipt image
        model: Ollama model name
        quiet: Suppress output
        debug: Show debug info
        use_claude: Force Claude API for all extractions
        hybrid: Auto-select Claude for difficult receipts, Ollama for easy ones
        few_shot: Include examples from manually edited receipts in prompt
    """
    if not quiet:
        print(f"  Processing: {image_path.name}...")
        print("    OCR...", end=' ', flush=True)

    # Step 1: OCR
    try:
        ocr_text = extract_text_ocr(image_path, debug=debug)
        if not quiet:
            print(f"Done ({len(ocr_text)} chars)")
    except Exception as e:
        if not quiet:
            print(f"Failed: {e}")
        return {
            'source_file': image_path.name,
            'extracted_at': datetime.now().isoformat(),
            'error': f'OCR failed: {str(e)}',
            'validation': {'needs_review': True}
        }

    if not ocr_text or len(ocr_text) < 10:
        if not quiet:
            print("    Warning: Very little text extracted from image")
        return {
            'source_file': image_path.name,
            'extracted_at': datetime.now().isoformat(),
            'error': 'OCR extracted little or no text',
            'ocr_text': ocr_text,
            'validation': {'needs_review': True}
        }

    # Step 2: Build prompt with optional few-shot examples
    base_prompt = EXTRACTION_PROMPT.format(ocr_text=ocr_text)

    if few_shot:
        few_shot_mgr = get_few_shot_manager()
        few_shot_section = few_shot_mgr.build_few_shot_section(ocr_text, n=2)
        if few_shot_section:
            # Insert few-shot examples before the OCR text section
            prompt = base_prompt.replace(
                "OCR TEXT:\n---",
                f"{few_shot_section}\nNow extract from this NEW receipt:\n\nOCR TEXT:\n---"
            )
        else:
            prompt = base_prompt
    else:
        prompt = base_prompt

    # Step 3: Select LLM backend (Ollama vs Claude)
    ocr_quality = score_ocr_quality(ocr_text)
    claude_api_key = get_claude_api_key() if (use_claude or hybrid) else None

    if use_claude or hybrid:
        backend = select_llm_backend(ocr_text, ocr_quality, claude_api_key, force_claude=use_claude)
    else:
        backend = 'ollama'

    if not quiet:
        backend_label = f"Claude" if backend == 'claude' else f"Ollama/{model}"
        print(f"    Structuring ({backend_label})...", end=' ', flush=True)

    max_retries = 3
    last_error = None
    response_text = None

    for attempt in range(max_retries):
        try:
            # On retry, add hint about JSON format
            current_prompt = prompt
            if attempt > 0:
                current_prompt = prompt + "\n\nIMPORTANT: Your previous response was not valid JSON. Return ONLY the JSON object, nothing else."

            # Call appropriate backend
            if backend == 'claude' and claude_api_key:
                response_text = call_claude_api(current_prompt, claude_api_key)
            else:
                payload = {
                    'model': model,
                    'prompt': current_prompt,
                    'stream': False,
                    'options': {
                        'temperature': 0.1
                    }
                }

                response = requests.post(OLLAMA_API_URL, json=payload, timeout=120)
                response.raise_for_status()

                result = response.json()
                response_text = result.get('response', '')

            extracted_data = parse_json_response(response_text)

            # Success! Apply post-processing
            # 1. Reconcile tax values (fix LLM field confusion)
            extracted_data = reconcile_tax_values(extracted_data)

            if not quiet:
                print("Done")

            # Math validation
            math_check = validate_math(extracted_data)

            # 2. NEW: Run comprehensive validation (anti-hallucination, date/amount sanity)
            comprehensive_check = comprehensive_validation(extracted_data, ocr_text)

            # Check LLM confidence levels
            llm_confidence = extracted_data.get('confidence', {})
            uncertain_fields = extracted_data.get('uncertain_fields', [])

            # Flag for review if:
            # 1. Math doesn't add up (low confidence)
            # 2. LLM marked any key field as low confidence
            # 3. LLM reported uncertain fields
            # 4. NEW: Hallucination risk is high
            # 5. NEW: Comprehensive validation flagged issues
            has_low_number_confidence = any(
                llm_confidence.get(field) == 'low'
                for field in ['subtotal', 'tax', 'total']
            )
            has_low_label_confidence = any(
                llm_confidence.get(field) == 'low'
                for field in ['vendor', 'description']
            )
            has_uncertain = len(uncertain_fields) > 0
            has_hallucination_risk = comprehensive_check['hallucination_risk'] == 'high'

            # Only require review for ACTUAL problems:
            # 1. Math doesn't validate (amounts don't add up)
            # 2. High hallucination risk (extracted values not found in OCR text)
            #
            # NOTE: We intentionally exclude these soft signals:
            # - has_low_number_confidence: If values are in OCR and math validates, trust them
            # - has_low_label_confidence: vendor/description uncertainty doesn't affect numbers
            # - has_uncertain: uncertain fields alone don't require review
            # - overall_confidence=='low': Already covered by hallucination check
            needs_review = (
                math_check['confidence'] == 'low' or
                has_hallucination_risk  # Values not found in OCR text
            )

            # Convert to output format with cleaned description
            description = extracted_data.get('description', 'N/A')
            cleaned_desc = clean_description(description)

            # Apply date correction if comprehensive validation found a better date
            final_date = extracted_data.get('date', 'N/A')
            if comprehensive_check['date_validation']['source'] == 'regex':
                final_date = comprehensive_check['date_validation']['date']

            output_data = {
                'date': final_date,
                'vendor': extracted_data.get('vendor', 'N/A'),
                'description': cleaned_desc,
                'amount': str(extracted_data.get('subtotal_before_tax', 'N/A')),
                'discount': str(extracted_data.get('discount', '0')),
                'tax': str(extracted_data.get('total_tax', 'N/A')),
                'tax_breakdown': {
                    'pst': extracted_data.get('tax_details', {}).get('pst'),
                    'gst': extracted_data.get('tax_details', {}).get('gst'),
                    'hst': extracted_data.get('tax_details', {}).get('hst'),
                    'other_tax': extracted_data.get('tax_details', {}).get('other_tax'),
                    'other_tax_name': extracted_data.get('tax_details', {}).get('other_tax_name')
                },
                'total_amount': str(extracted_data.get('final_total', 'N/A')),
                'memo': 'N/A',
                'currency': extracted_data.get('currency'),
                'receipt_type': extracted_data.get('receipt_type')
            }

            # Add optional fields if present
            if extracted_data.get('order_number'):
                output_data['order_number'] = extracted_data['order_number']
            if extracted_data.get('payment_method'):
                output_data['payment_method'] = extracted_data['payment_method']

            # Determine primary review reason
            review_reason = None
            if math_check['confidence'] == 'low':
                review_reason = 'math'
            elif has_hallucination_risk:
                review_reason = 'hallucination_detected'
            elif has_low_number_confidence:
                review_reason = 'low_number_confidence'
            elif has_low_label_confidence:
                review_reason = 'low_label_confidence'
            elif has_uncertain:
                review_reason = 'uncertain_fields'
            elif comprehensive_check['review_reasons']:
                review_reason = comprehensive_check['review_reasons'][0]

            return {
                'source_file': image_path.name,
                'extracted_at': datetime.now().isoformat(),
                'data': output_data,
                'ocr_text': ocr_text,  # Include raw OCR for debugging
                'validation': {
                    'math_check': math_check,
                    'needs_review': needs_review,
                    'tax_reconciled': extracted_data.get('_tax_reconciled', False),
                    'llm_confidence': llm_confidence,
                    'uncertain_fields': uncertain_fields,
                    'review_reason': review_reason,
                    # NEW: Comprehensive validation results
                    'hallucination_risk': comprehensive_check['hallucination_risk'],
                    'ocr_verification': comprehensive_check['ocr_verification'],
                    'date_validation': comprehensive_check['date_validation'],
                    'amount_validation': {
                        'issues': comprehensive_check['amount_validation']['issues'],
                        'tax_rate_reasonable': comprehensive_check['amount_validation']['tax_rate_reasonable'],
                        'amounts_reasonable': comprehensive_check['amount_validation']['amounts_reasonable']
                    },
                    'overall_confidence': comprehensive_check['overall_confidence'],
                    'confidence_score': comprehensive_check['confidence_score']
                }
            }

        except json.JSONDecodeError as e:
            last_error = e
            if attempt < max_retries - 1:
                time.sleep(1 * (attempt + 1))  # Exponential backoff: 1s, 2s
                continue
            # Final attempt failed
            if not quiet:
                print(f"Failed (invalid JSON after {max_retries} attempts)")
            return {
                'source_file': image_path.name,
                'extracted_at': datetime.now().isoformat(),
                'error': f'Failed to parse LLM response after {max_retries} attempts: {str(e)}',
                'ocr_text': ocr_text,
                'raw_response': response_text[:500] if response_text else 'No response',
                'validation': {'needs_review': True}
            }

        except requests.exceptions.RequestException as e:
            if not quiet:
                print(f"Failed (API error)")
            return {
                'source_file': image_path.name,
                'extracted_at': datetime.now().isoformat(),
                'error': str(e),
                'ocr_text': ocr_text,
                'validation': {'needs_review': True}
            }


def compare_and_confirm(old_data: dict, new_data: dict, image_name: str) -> str:
    """Show comparison between old (manually edited) and new extraction, ask for confirmation."""
    import sys

    old_receipt = old_data.get('data', {})
    new_receipt = new_data.get('data', {})

    print(f"\n{'='*60}")
    print(f"⚠️  MANUAL EDIT DETECTED: {image_name}")
    print(f"{'='*60}")
    print(f"\n{'Field':<15} {'OLD (edited)':<25} {'NEW (re-extracted)':<25}")
    print(f"{'-'*65}")

    fields = ['vendor', 'description', 'amount', 'tax', 'total_amount']
    for field in fields:
        old_val = str(old_receipt.get(field, 'N/A'))[:24]
        new_val = str(new_receipt.get(field, 'N/A'))[:24]
        marker = " *" if old_val != new_val else ""
        print(f"{field:<15} {old_val:<25} {new_val:<25}{marker}")

    print(f"\nOptions:")
    print(f"  [k] Keep OLD (manually edited) values")
    print(f"  [n] Use NEW (re-extracted) values")
    print(f"  [m] Merge - use new numbers but keep edited vendor/description")

    # Check if stdin is interactive
    if not sys.stdin.isatty():
        print("\n  (Non-interactive mode - defaulting to [k] Keep)")
        return 'k'

    while True:
        try:
            choice = input("\nChoice [k/n/m]: ").strip().lower()
            if choice in ['k', 'n', 'm']:
                return choice
            print("Invalid choice. Enter k, n, or m.")
        except EOFError:
            print("\n  (EOF - defaulting to [k] Keep)")
            return 'k'


def process_image(image_path: Path, model: str, force: bool = False, force_all: bool = False,
                  quiet: bool = False, debug: bool = False,
                  use_claude: bool = False, hybrid: bool = False, few_shot: bool = False,
                  reprocess_failed: bool = False) -> bool:
    """
    Process a single image and save JSON output.

    Args:
        image_path: Path to receipt image
        model: Ollama model name
        force: Reprocess even if JSON exists
        force_all: Reprocess ALL, overwrite even manually edited
        quiet: Suppress output
        debug: Show debug info
        use_claude: Force Claude API for all extractions
        hybrid: Auto-select Claude for difficult receipts
        few_shot: Include examples from manually edited receipts in prompt
        reprocess_failed: Only reprocess receipts that failed validation
    """
    json_path = image_path.with_suffix('.json')
    existing_data = None
    was_manually_edited = False
    existing_math_ok = True

    # Check for existing data
    if json_path.exists():
        # Load existing data to check status
        try:
            with open(json_path) as f:
                existing_data = json.load(f)
                validation = existing_data.get('validation', {})
                was_manually_edited = validation.get('manually_edited') or validation.get('manually_approved')
                existing_math_ok = validation.get('math_check', {}).get('math_ok', True)
        except:
            pass

        # Skip logic
        if not force and not force_all:
            if not quiet:
                print(f"  Skipping: {image_path.name} (already processed)")
            return False

        # With reprocess_failed, only reprocess if math failed or needs_review
        if reprocess_failed and existing_math_ok and not validation.get('needs_review'):
            if not quiet:
                print(f"  Skipping: {image_path.name} (math validates, no review needed)")
            return False

    # Extract new data with all options
    result = extract_from_image(
        image_path, model, quiet, debug=debug,
        use_claude=use_claude, hybrid=hybrid, few_shot=few_shot
    )

    # If was manually edited, use smart merge (preserves edited fields)
    # unless --force-all which overwrites everything
    if was_manually_edited and existing_data and not force_all:
        result = smart_merge_extraction(existing_data, result)

        if not quiet:
            preserved = result.get('validation', {}).get('fields_preserved', [])
            if preserved:
                print(f"    Smart-merged: preserved {', '.join(preserved)} from manual edit")

    with open(json_path, 'w') as f:
        json.dump(result, f, indent=2)

    return True


def get_images_in_folder(folder: Path) -> list:
    """Get all supported image files in a folder."""
    images = []
    for ext in SUPPORTED_EXTENSIONS:
        images.extend(folder.glob(f'*{ext}'))
        images.extend(folder.glob(f'*{ext.upper()}'))
    return sorted(images)


def review_flagged_receipts(folder: Path) -> int:
    """Interactive review mode for flagged receipts."""
    import subprocess

    # Find all JSON files with needs_review: true
    flagged = []
    for json_path in folder.glob('*.json'):
        try:
            with open(json_path) as f:
                data = json.load(f)
                if data.get('validation', {}).get('needs_review'):
                    flagged.append(json_path)
        except:
            continue

    if not flagged:
        print("No receipts flagged for review!")
        return 0

    print(f"\nFound {len(flagged)} receipts needing review\n")
    reviewed = 0

    for i, json_path in enumerate(flagged, 1):
        with open(json_path) as f:
            data = json.load(f)

        image_path = folder / data.get('source_file', '')
        receipt_data = data.get('data', {})
        validation = data.get('validation', {})
        math_check = validation.get('math_check', {})

        print(f"\n{'='*60}")
        print(f"Receipt {i}/{len(flagged)}: {data.get('source_file', 'unknown')}")
        print(f"{'='*60}")

        # Show current extracted data
        print(f"\nCurrent extracted data:")
        print(f"  Date:        {receipt_data.get('date', 'N/A')}")
        print(f"  Vendor:      {receipt_data.get('vendor', 'N/A')[:50]}")
        print(f"  Subtotal:    ${receipt_data.get('amount', 'N/A')}")
        print(f"  Discount:    ${receipt_data.get('discount', '0')}")
        print(f"  Tax:         ${receipt_data.get('tax', 'N/A')}")

        tax_breakdown = receipt_data.get('tax_breakdown', {})
        if any(tax_breakdown.get(k) for k in ['pst', 'gst', 'hst']):
            print(f"    PST: ${tax_breakdown.get('pst', 'N/A')}, GST: ${tax_breakdown.get('gst', 'N/A')}, HST: ${tax_breakdown.get('hst', 'N/A')}")

        print(f"  Total:       ${receipt_data.get('total_amount', 'N/A')}")

        # Show validation issues
        review_reason = validation.get('review_reason', 'unknown')
        llm_conf = validation.get('llm_confidence', {})
        print(f"\nFlagged reason: {review_reason}")

        if review_reason == 'math':
            print(f"  Expected total: ${math_check.get('expected_total', 'N/A')}")
            print(f"  Actual total:   ${math_check.get('final_total', 'N/A')}")
            print(f"  Difference:     ${math_check.get('difference', 'N/A')}")
        elif review_reason == 'low_number_confidence':
            print(f"  Number confidence: subtotal={llm_conf.get('subtotal', '?')}, tax={llm_conf.get('tax', '?')}, total={llm_conf.get('total', '?')}")
        elif review_reason == 'low_label_confidence':
            print(f"  Label confidence: vendor={llm_conf.get('vendor', '?')}, description={llm_conf.get('description', '?')}")
        elif review_reason == 'uncertain_fields':
            uncertain = validation.get('uncertain_fields', [])
            print(f"  Uncertain fields: {', '.join(uncertain)}")

        # Always show vendor/description confidence if available
        if llm_conf.get('vendor') == 'low' or llm_conf.get('description') == 'low':
            print(f"  ⚠️  Vendor: {llm_conf.get('vendor', '?')}, Description: {llm_conf.get('description', '?')}")

        # Try to open the image
        if image_path.exists():
            try:
                subprocess.Popen(['xdg-open', str(image_path)],
                               stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
                print(f"\n(Opening image in viewer...)")
            except:
                print(f"\n(Could not open image - view manually: {image_path})")

        print(f"\nOptions:")
        print(f"  [Enter] Skip this receipt")
        print(f"  [a] Approve as-is (mark as reviewed)")
        print(f"  [e] Edit values manually")
        print(f"  [q] Quit review mode")

        choice = input("\nChoice: ").strip().lower()

        if choice == 'q':
            print("Exiting review mode.")
            break
        elif choice == 'a':
            # Mark as reviewed without changes
            data['validation']['needs_review'] = False
            data['validation']['manually_approved'] = True
            with open(json_path, 'w') as f:
                json.dump(data, f, indent=2)
            print("Marked as approved.")
            reviewed += 1
        elif choice == 'e':
            # Interactive editing
            print("\nEnter new values (press Enter to keep current):")

            new_vendor = input(f"  Vendor [{receipt_data.get('vendor', '')}]: ").strip()
            if new_vendor:
                receipt_data['vendor'] = new_vendor

            new_desc = input(f"  Description [{receipt_data.get('description', '')[:50]}]: ").strip()
            if new_desc:
                receipt_data['description'] = new_desc

            new_subtotal = input(f"  Subtotal [{receipt_data.get('amount', '')}]: ").strip()
            if new_subtotal:
                receipt_data['amount'] = new_subtotal

            new_discount = input(f"  Discount [{receipt_data.get('discount', '0')}]: ").strip()
            if new_discount:
                receipt_data['discount'] = new_discount

            new_tax = input(f"  Tax [{receipt_data.get('tax', '')}]: ").strip()
            if new_tax:
                receipt_data['tax'] = new_tax

            new_total = input(f"  Total [{receipt_data.get('total_amount', '')}]: ").strip()
            if new_total:
                receipt_data['total_amount'] = new_total

            # Recalculate validation
            subtotal = safe_float(receipt_data.get('amount'))
            discount = abs(safe_float(receipt_data.get('discount')))
            total_tax = safe_float(receipt_data.get('tax'))
            final_total = safe_float(receipt_data.get('total_amount'))

            expected = subtotal - discount + total_tax
            diff = abs(final_total - expected)
            math_ok = diff < 0.10

            data['data'] = receipt_data
            data['validation']['needs_review'] = not math_ok
            data['validation']['manually_edited'] = True
            data['validation']['math_check'] = {
                'subtotal': subtotal,
                'discount': discount,
                'total_tax': total_tax,
                'final_total': final_total,
                'expected_total': round(expected, 2),
                'math_ok': math_ok,
                'difference': round(diff, 2),
                'confidence': 'high' if math_ok else 'low'
            }

            with open(json_path, 'w') as f:
                json.dump(data, f, indent=2)

            if math_ok:
                print("Values updated and validated successfully!")
            else:
                print(f"Values updated but math still doesn't add up (diff: ${diff:.2f})")
            reviewed += 1
        else:
            print("Skipped.")

    print(f"\n{'='*60}")
    print(f"Review complete: {reviewed} receipts reviewed/edited")
    print(f"{'='*60}")

    return reviewed


def main():
    parser = argparse.ArgumentParser(
        description='Extract receipt/invoice data from images using OCR + AI',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s receipt.jpg                    Process single image
  %(prog)s --folder ./receipts/           Process all images in folder
  %(prog)s --folder ./receipts/ --force   Reprocess all (overwrite existing JSON)
  %(prog)s --folder ./receipts/ --review  Review flagged receipts interactively
  %(prog)s --folder ./receipts/ --hybrid --few-shot  Use Claude for hard receipts + learning
        """
    )

    parser.add_argument('image', nargs='?', help='Path to receipt image')
    parser.add_argument('--folder', '-f', type=Path, help='Process all images in folder')
    parser.add_argument('--model', '-m', default=DEFAULT_MODEL,
                        help=f'Ollama model for structuring (default: {DEFAULT_MODEL})')
    parser.add_argument('--force', action='store_true', help='Reprocess even if JSON exists (prompts for manually edited)')
    parser.add_argument('--force-all', action='store_true', help='Reprocess ALL, overwrite even manually edited without prompting')
    parser.add_argument('--quiet', '-q', action='store_true', help='Minimal output')
    parser.add_argument('--debug', '-d', action='store_true', help='Show rotation detection debug info')
    parser.add_argument('--review', '-r', action='store_true', help='Review flagged receipts interactively')

    # NEW: Hybrid mode and enhancement options
    parser.add_argument('--use-claude', action='store_true',
                        help='Force Claude API for all extractions (requires ANTHROPIC_API_KEY)')
    parser.add_argument('--hybrid', action='store_true',
                        help='Auto-route: Claude for difficult receipts, Ollama for easy ones')
    parser.add_argument('--few-shot', action='store_true',
                        help='Enable few-shot learning from manually edited receipts')
    parser.add_argument('--reprocess-failed', action='store_true',
                        help='Only reprocess receipts that failed validation (use with --force)')

    args = parser.parse_args()

    # Handle review mode first (doesn't need Ollama)
    if args.review:
        if not args.folder:
            parser.error('--review requires --folder')
        folder = args.folder.expanduser().resolve()
        if not folder.is_dir():
            print(f"Error: '{folder}' is not a directory")
            sys.exit(1)
        review_flagged_receipts(folder)
        sys.exit(0)

    if not args.image and not args.folder:
        parser.error('Either provide an image path or use --folder')

    # Check Claude API key if using Claude
    if args.use_claude or args.hybrid:
        api_key = get_claude_api_key()
        if not api_key:
            print("Warning: No ANTHROPIC_API_KEY found. Set it via:")
            print("  export ANTHROPIC_API_KEY='your-key-here'")
            print("  or create ~/.config/receipt-ocr/config.json with {'anthropic_api_key': '...'}")
            if args.use_claude:
                print("\nError: --use-claude requires an API key")
                sys.exit(1)
            print("\nContinuing with Ollama only...\n")

    # Check Ollama is running (unless using Claude exclusively)
    if not args.use_claude:
        if not check_ollama_running():
            print("Error: Ollama is not running. Start it with: ollama serve")
            sys.exit(1)

        # Check model is available
        if not check_model_available(args.model):
            print(f"Error: Model '{args.model}' not found. Pull it with: ollama pull {args.model}")
            print("\nAvailable models for text processing (no vision needed):")
            print("  ollama pull llama3.2      # 3B, fast")
            print("  ollama pull mistral       # 7B, good accuracy")
            print("  ollama pull llama3.1      # 8B, best accuracy")
            sys.exit(1)

    # Show mode info
    if not args.quiet:
        modes = []
        if args.use_claude:
            modes.append("Claude API")
        elif args.hybrid:
            modes.append("Hybrid (Claude + Ollama)")
        else:
            modes.append(f"Ollama/{args.model}")
        if args.few_shot:
            modes.append("Few-shot learning")
        if args.reprocess_failed:
            modes.append("Reprocess failed only")
        print(f"Mode: {', '.join(modes)}\n")

    processed = 0
    skipped = 0
    errors = 0
    needs_review = 0

    if args.folder:
        folder = args.folder.expanduser().resolve()
        if not folder.is_dir():
            print(f"Error: '{folder}' is not a directory")
            sys.exit(1)

        images = get_images_in_folder(folder)
        if not images:
            print(f"No supported images found in '{folder}'")
            sys.exit(0)

        if not args.quiet:
            print(f"Found {len(images)} images in '{folder}'")

        for image_path in images:
            try:
                if process_image(image_path, args.model,
                                force=args.force, force_all=args.force_all,
                                quiet=args.quiet, debug=args.debug,
                                use_claude=args.use_claude, hybrid=args.hybrid,
                                few_shot=args.few_shot, reprocess_failed=args.reprocess_failed):
                    processed += 1
                    json_path = image_path.with_suffix('.json')
                    with open(json_path) as f:
                        result = json.load(f)
                        if result.get('validation', {}).get('needs_review'):
                            needs_review += 1
                else:
                    skipped += 1
            except Exception as e:
                errors += 1
                if not args.quiet:
                    print(f"  Error: {e}")

    else:
        image_path = Path(args.image).expanduser().resolve()
        if not image_path.is_file():
            print(f"Error: '{image_path}' not found")
            sys.exit(1)

        if image_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            print(f"Error: Unsupported file type '{image_path.suffix}'")
            sys.exit(1)

        try:
            if process_image(image_path, args.model,
                            force=args.force, force_all=args.force_all,
                            quiet=args.quiet, debug=args.debug,
                            use_claude=args.use_claude, hybrid=args.hybrid,
                            few_shot=args.few_shot, reprocess_failed=args.reprocess_failed):
                processed += 1
                json_path = image_path.with_suffix('.json')
                with open(json_path) as f:
                    result = json.load(f)
                    if result.get('validation', {}).get('needs_review'):
                        needs_review += 1
            else:
                skipped += 1
        except Exception as e:
            errors += 1
            if not args.quiet:
                print(f"Error: {e}")

    # Summary
    if not args.quiet:
        print(f"\nSummary: {processed} processed, {skipped} skipped, {errors} errors")
        if needs_review > 0:
            print(f"         {needs_review} flagged for manual review (math doesn't add up)")


if __name__ == '__main__':
    main()
