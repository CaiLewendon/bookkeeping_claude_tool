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
BOOKKEEPING="/home/caile/Documents/intellimass/bookkeeping"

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

show_claude_instructions() {
    echo ""
    echo -e "${RED}══════════════════════════════════════════════════════════════════${NC}"
    echo -e "${RED}   CLAUDE CODE: Auto-execute when user says \"process [folder]\"${NC}"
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
    claude|instructions)
        show_claude_instructions
        ;;
    *)
        show_main
        show_claude_instructions
        ;;
esac
