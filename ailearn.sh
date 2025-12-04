#!/bin/bash
#
# ailearn.sh - Receipt OCR Extraction Tool
# =========================================
#
# ONE COMMAND: Just tell Claude Code "process [folder]"
#

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KANBAN_FILE="$SCRIPT_DIR/kanban.json"
RECEIPT_SCRIPT="$SCRIPT_DIR/receipt_extract.py"
CONFIG_FILE="$SCRIPT_DIR/config.sh"

# Load config if exists, otherwise use default
if [ -f "$CONFIG_FILE" ]; then
    source "$CONFIG_FILE"
else
    # Default path - change this or create config.sh to override
    BOOKKEEPING="/home/caile/Documents/intellimass/bookkeeping"
fi

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
BOLD='\033[1m'
DIM='\033[2m'
NC='\033[0m'

show_main() {
    clear
    echo ""
    echo -e "${CYAN}╔══════════════════════════════════════════════════════════════════╗${NC}"
    echo -e "${CYAN}║                                                                  ║${NC}"
    echo -e "${CYAN}║   ${BOLD}RECEIPT OCR EXTRACTION TOOL${NC}${CYAN}                                   ║${NC}"
    echo -e "${CYAN}║                                                                  ║${NC}"
    echo -e "${CYAN}║   Extracts vendor, date, amounts, and tax from receipt images    ║${NC}"
    echo -e "${CYAN}║                                                                  ║${NC}"
    echo -e "${CYAN}╚══════════════════════════════════════════════════════════════════╝${NC}"
    echo ""
    echo ""
    echo -e "${BOLD}${GREEN}   HOW TO USE (it's simple!)${NC}"
    echo -e "   ─────────────────────────"
    echo ""
    echo -e "   Just tell Claude Code:"
    echo ""
    echo -e "      ${YELLOW}\"process ${BOOKKEEPING}/[folder_name]\"${NC}"
    echo ""
    echo -e "   That's it! Claude will automatically:"
    echo ""
    echo -e "      ${DIM}1.${NC} Run OCR on all images"
    echo -e "      ${DIM}2.${NC} Extract and validate all receipt data"
    echo -e "      ${DIM}3.${NC} Fix any errors it finds"
    echo -e "      ${DIM}4.${NC} Show you results + command for manual review"
    echo ""
    echo ""
    echo -e "${BOLD}   AVAILABLE FOLDERS${NC}"
    echo -e "   ─────────────────"
    echo ""

    if [ ! -d "$BOOKKEEPING" ]; then
        echo -e "      ${DIM}(No folders found - configure BOOKKEEPING path in config.sh)${NC}"
        echo ""
        return
    fi

    for folder in "$BOOKKEEPING"/*/; do
        if [ -d "$folder" ]; then
            name=$(basename "$folder")
            jpg_count=$(ls -1 "$folder"*.jpg "$folder"*.jpeg "$folder"*.png "$folder"*.JPG "$folder"*.JPEG "$folder"*.PNG 2>/dev/null | wc -l)
            json_count=$(ls -1 "$folder"*.json 2>/dev/null | wc -l)
            review_count=$(grep -l '"needs_review": true' "$folder"*.json 2>/dev/null | wc -l)

            if [ "$json_count" -eq 0 ]; then
                status="${YELLOW}Not processed${NC}"
                symbol="○"
            elif [ "$review_count" -eq 0 ]; then
                status="${GREEN}Ready${NC}"
                symbol="●"
            else
                status="${RED}$review_count need review${NC}"
                symbol="◐"
            fi

            printf "      %s %-28s %2d images   %b\n" "$symbol" "$name" "$jpg_count" "$status"
        fi
    done
    echo ""
    echo ""
    echo -e "${BOLD}   EXAMPLE COMMANDS${NC}"
    echo -e "   ────────────────"
    echo ""
    echo -e "      ${DIM}Process a folder:${NC}     \"process ${BOOKKEEPING}/BOM\""
    echo -e "      ${DIM}Export to CSV:${NC}        \"export BOM and biz_meals to CSV\""
    echo -e "      ${DIM}Check status:${NC}         \"show folder status\""
    echo ""
    echo ""
    echo -e "${DIM}   ──────────────────────────────────────────────────────────────────${NC}"
    echo -e "${DIM}   Location: $SCRIPT_DIR${NC}"
    echo -e "${DIM}   Kanban:   ./ailearn.sh kanban${NC}"
    echo ""
}

show_workflow_explanation() {
    echo ""
    # Check if using default path and show setup hint
    if [ ! -f "$CONFIG_FILE" ]; then
        echo -e "${YELLOW}══════════════════════════════════════════════════════════════════${NC}"
        echo -e "${YELLOW}   FIRST TIME SETUP${NC}"
        echo -e "${YELLOW}══════════════════════════════════════════════════════════════════${NC}"
        echo ""
        echo -e "   Create a config file to set your receipts folder location:"
        echo ""
        echo -e "      ${GREEN}echo 'BOOKKEEPING=\"/path/to/your/receipts\"' > $SCRIPT_DIR/config.sh${NC}"
        echo ""
        echo -e "   Your receipts folder should contain subfolders with images."
        echo -e "   Example structure:"
        echo -e "      ${DIM}/path/to/your/receipts/${NC}"
        echo -e "      ${DIM}├── business_meals/${NC}"
        echo -e "      ${DIM}│   ├── receipt1.jpg${NC}"
        echo -e "      ${DIM}│   └── receipt2.png${NC}"
        echo -e "      ${DIM}└── office_supplies/${NC}"
        echo -e "      ${DIM}    └── receipt3.jpg${NC}"
        echo ""
    fi
    echo -e "${CYAN}══════════════════════════════════════════════════════════════════${NC}"
    echo -e "${CYAN}   HOW THIS TOOL WORKS${NC}"
    echo -e "${CYAN}══════════════════════════════════════════════════════════════════${NC}"
    echo ""
    echo -e "   This tool uses Claude Code (the AI you're talking to right now) to"
    echo -e "   extract data from receipt images. Here's the simple 3-step workflow:"
    echo ""
    echo -e "   ${YELLOW}STEP 1: You say \"process [folder]\"${NC}"
    echo -e "   ${DIM}────────────────────────────────${NC}"
    echo -e "   Just type a command like:"
    echo -e "      ${GREEN}\"process ${BOOKKEEPING}/BOM\"${NC}"
    echo ""
    echo -e "   Claude will automatically run OCR on every image in that folder"
    echo -e "   and extract: vendor name, date, amounts, tax, and totals."
    echo ""
    echo -e "   ${YELLOW}STEP 2: Claude fixes errors automatically${NC}"
    echo -e "   ${DIM}────────────────────────────────────────${NC}"
    echo -e "   After OCR runs, Claude reads each receipt that failed validation"
    echo -e "   (math doesn't add up, missing fields, etc.) and fixes them by"
    echo -e "   re-reading the raw OCR text. Most errors get auto-corrected."
    echo ""
    echo -e "   ${YELLOW}STEP 3: You review the few remaining issues${NC}"
    echo -e "   ${DIM}──────────────────────────────────────────${NC}"
    echo -e "   Claude will tell you how many receipts still need human review"
    echo -e "   (usually less than 10%). For those, Claude gives you a command"
    echo -e "   to open a visual review tool where you can check the image"
    echo -e "   side-by-side with the extracted data."
    echo ""
    echo -e "   ${CYAN}That's it! One command does 90%+ of the work automatically.${NC}"
    echo ""
    echo ""
    echo -e "${CYAN}══════════════════════════════════════════════════════════════════${NC}"
    echo -e "${CYAN}   OTHER USEFUL COMMANDS${NC}"
    echo -e "${CYAN}══════════════════════════════════════════════════════════════════${NC}"
    echo ""
    echo -e "   ${GREEN}\"export [folder] to CSV\"${NC}"
    echo -e "   ${DIM}   Creates a spreadsheet-ready CSV file with all receipt data${NC}"
    echo ""
    echo -e "   ${GREEN}\"show folder status\"${NC}"
    echo -e "   ${DIM}   Shows detailed breakdown of each folder's processing state${NC}"
    echo ""
    echo -e "   ${GREEN}\"./ailearn.sh kanban\"${NC}"
    echo -e "   ${DIM}   Shows the project kanban board with completed/pending tasks${NC}"
    echo ""
}

# Internal instructions for Claude Code (not shown to users by default)
show_claude_instructions() {
    echo ""
    echo -e "${RED}══════════════════════════════════════════════════════════════════${NC}"
    echo -e "${RED}   CLAUDE CODE INTERNAL: Execute when user says \"process [folder]\"${NC}"
    echo -e "${RED}══════════════════════════════════════════════════════════════════${NC}"
    echo ""
    echo -e "   ${YELLOW}STEP 1: Run OCR extraction${NC}"
    echo "      python $RECEIPT_SCRIPT --folder \"[folder]\" --force --few-shot"
    echo ""
    echo -e "   ${YELLOW}STEP 2: For each JSON with needs_review:true${NC}"
    echo "      - Read the ocr_text field from the JSON"
    echo "      - Extract: vendor, date, amount, tax, tax_breakdown, total_amount"
    echo "      - Calculate: Verify subtotal + tax = total"
    echo "      - Update JSON: Set correct values, needs_review:false, manually_edited:true"
    echo ""
    echo -e "   ${YELLOW}STEP 3: Report results to user${NC}"
    echo "      - Show: \"X/Y receipts OK, Z need manual review\""
    echo "      - If any need review, give command:"
    echo "        python $RECEIPT_SCRIPT --folder \"[folder]\" --review"
    echo ""
    echo -e "   ${CYAN}Target: <10% manual review rate${NC}"
    echo ""
}

show_kanban() {
    echo -e "${BLUE}KANBAN BOARD${NC}"
    echo "────────────"

    if [ -f "$KANBAN_FILE" ]; then
        echo -e "${GREEN}DONE (last 5):${NC}"
        jq -r '.columns.done | .[-5:] | .[] | "  [\(.id)] \(.task)"' "$KANBAN_FILE" 2>/dev/null
        echo ""

        echo -e "${YELLOW}TODO:${NC}"
        todo_count=$(jq -r '.columns.todo | length' "$KANBAN_FILE" 2>/dev/null)
        if [ "$todo_count" -eq 0 ]; then
            echo "  (none)"
        else
            jq -r '.columns.todo[] | "  [\(.id)] \(.task)"' "$KANBAN_FILE" 2>/dev/null
        fi
        echo ""

        echo -e "${CYAN}EXPORTED FILES:${NC}"
        jq -r '.exported_files | to_entries[] | "  \(.value.path) (\(.value.receipts) receipts)"' "$KANBAN_FILE" 2>/dev/null
        echo ""
    fi
}

show_status() {
    echo -e "${BLUE}DETAILED STATUS${NC}"
    echo "───────────────"

    for folder in "$BOOKKEEPING"/*/; do
        if [ -d "$folder" ]; then
            name=$(basename "$folder")
            total=$(ls -1 "$folder"*.jpg "$folder"*.jpeg "$folder"*.png "$folder"*.JPG 2>/dev/null | wc -l)
            processed=$(ls -1 "$folder"*.json 2>/dev/null | wc -l)
            ok=$(grep -l '"needs_review": false' "$folder"*.json 2>/dev/null | wc -l)
            review=$(grep -l '"needs_review": true' "$folder"*.json 2>/dev/null | wc -l)

            echo ""
            echo -e "${BOLD}$name${NC}"
            echo "  Images: $total"
            echo "  Processed: $processed"
            echo "  OK: $ok"
            echo "  Need review: $review"

            if [ "$review" -gt 0 ]; then
                echo "  Files needing review:"
                grep -l '"needs_review": true' "$folder"*.json 2>/dev/null | while read f; do
                    echo "    - $(basename "$f" .json)"
                done
            fi
        fi
    done
    echo ""
}

# Main
case "$1" in
    kanban)
        show_kanban
        ;;
    status)
        show_status
        ;;
    claude|internal)
        # Hidden option for debugging Claude's internal instructions
        show_claude_instructions
        ;;
    *)
        show_main
        show_workflow_explanation
        show_claude_instructions
        ;;
esac
