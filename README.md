# Smeta — Telegram bot for construction estimates

Send the bot a message like `Wall plastering 250 40` and it adds the line to a Google Sheet,
then immediately replies with the full list of items, the total, and a link to the sheet.

## Project structure

- `bot.py` — the bot itself (Python, python-telegram-bot).
- `code.gs` — Google Apps Script backend the bot calls over HTTP to read/write the sheet.
- `requirements.txt` — Python dependencies.

## Setup (~10 minutes)

### 1. Google Sheet

`code.gs` expects a sheet with this structure:

- a sheet (tab) named `Смета`;
- headers in row 5;
- 60 data rows with formulas (rows 6–65);
- the TOTAL row in row 66;
- columns: A № · B Work item · C Unit price · D Quantity · E Total (formula) · F Summary · G Sum (formula).

### 2. Apps Script (bot backend)

1. In the sheet: **Extensions → Apps Script**.
2. Replace the contents of `Code.gs` with the code from `code.gs`.
3. **Deploy → New deployment**.
4. Type: **Web app**.
5. Execute as: **Me**. Who has access: **Anyone**.
6. Deploy and grant access (Google will warn that the script is unverified — that's expected for your own script).
7. Copy the web app URL — this is `SHEET_API_URL`.
8. Copy the regular sheet link — this is `SHEET_VIEW_URL`. To let anyone with the link open it, set sharing to **Anyone with the link → Viewer**.

### 3. Telegram bot

1. In Telegram, open **@BotFather**, send `/newbot` and follow the steps.
2. Copy the token — this is `BOT_TOKEN`.

### 4. Run

```bash
pip install -r requirements.txt

export BOT_TOKEN="your_botfather_token"
export SHEET_API_URL="your_apps_script_web_app_url"
export SHEET_VIEW_URL="your_sheet_link"

python bot.py
```

On Windows (PowerShell) use `$env:BOT_TOKEN="..."` instead of `export`.

The bot has to keep running to respond — on your own machine or on a free host
(Railway, Render, PythonAnywhere, etc.).

## Bot commands

- Plain text `Item 250 40` — add an item (name, unit price, quantity).
- `/list` — show all items and the total.
- `/table` — send the sheet link.

## Limitations

- Price and quantity must be numbers (comma or dot as the decimal separator).
- An item name must not end with a number, or the bot will read it as the price/quantity.
- Simultaneous writes from several users are processed one by one without conflicts —
  Google Sheets handles this.
- The sheet has 60 slots. When they're full, the bot says so and suggests adding rows
  manually in the sheet (above the TOTAL row) — the formulas will pick them up automatically.
