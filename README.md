# Zerodha Portfolio Tracker (Google Sheets)

This solution uses the Zerodha Kite Connect API to fetch your holdings and yfinance to fetch live market prices (bypassing data subscription costs). It consolidates everything into a Google Sheet.

## What it does
- Fetches equity holdings and MF holdings from Kite Connect.
- Uses yfinance to get LTP for NSE/BSE equities (e.g., RELIANCE.NS).
- Calculates invested value, current value, and unrealized P&L.
- Reads manual totals for digital gold and savings from a `Manual_Data` sheet.
- Writes a `Monthly_Snapshot` tab with sections for Stocks, Mutual Funds, and Aggregates.

## Prerequisites
### Zerodha Kite Connect App
1. Go to https://developers.kite.trade and create an app (select "Personal" for the free tier).
2. Note your API Key and API Secret.
3. Set the Redirect URL to `http://localhost`.

### Google Cloud Service Account
1. Create a project in Google Cloud Console.
2. Enable Google Sheets API and Google Drive API.
3. Create a Service Account and download the JSON key file.
4. Rename the downloaded file to `credentials.json` and place it in the project root.
5. Share your target Google Sheet with the `client_email` found inside `credentials.json`.

#### credentials.json setup (beginner friendly)
1. Go to Google Cloud Console: https://console.cloud.google.com
2. Click the project dropdown (top-left) and select "New Project".
3. Name it (any name is fine), then click "Create".
4. With the new project selected, open "APIs & Services" and click "Enable APIs and Services".
5. Enable:
   - Google Sheets API
   - Google Drive API
6. Go to "IAM & Admin" -> "Service Accounts".
7. Click "Create Service Account", give it a name, and click "Create and Continue".
8. Skip granting roles and click "Done".
9. Click the new service account, open the "Keys" tab, and click "Add Key" -> "Create new key".
10. Choose JSON and click "Create". A file will download to your computer.
11. Rename that file to `credentials.json` and move it into this project folder (`zerodha_gsheets_tracker`).

### Install dependencies
```
pip install -r requirements.txt
```

## Google Sheet structure
Create a Google Sheet and add:
- A tab named `Manual_Data`
- A tab named `Monthly_Snapshot` (optional; the script will create it if missing)

### Manual_Data layout (current script)
The script reads:
- Column B (Gold amounts)
- Column D (Savings amounts)

Row 1 is treated as headers and ignored. Example layout:
```
Name,Gold Amount,Account,Savings Amount
MMTC,125000,HDFC,45000
Augmont,50000,SBI,35000
```

## Environment setup
Create a `.env` file in the project root:
```
KITE_API_KEY=your_kite_api_key
KITE_API_SECRET=your_kite_api_secret
GOOGLE_SHEET_NAME=your_google_sheet_name
```

Notes:
- `credentials.json` must exist in the project root and have edit access to the sheet.
- `GOOGLE_SHEET_NAME` must match the Google Sheet name exactly.

## Authentication flow (daily login)
Since Zerodha tokens expire daily, the script will print a login URL.
1. Open the URL in your browser.
2. Log in to Zerodha.
3. When redirected to `http://localhost/?status=success&request_token=...`, copy the `request_token` value from the address bar.
4. Paste it into the terminal.

The script then generates an access token and proceeds.

## Running the script
```
python portfolio_tracker.py
```

## Scheduling (monthly)
- Windows Task Scheduler: set a monthly trigger and run `python` with the script path.
- Linux/macOS cron: use `0 9 1 * *` for a monthly run at 9 AM.

## Output
`Monthly_Snapshot` is cleared and rewritten each run. The layout:
- Snapshot timestamp
- Stocks section
- Mutual Funds section
- Aggregates section (includes Total Net Worth)

The script scrapes live prices from Yahoo Finance, combines them with your Kite portfolio, adds your manual gold/savings data, and updates the `Monthly_Snapshot` tab in your Google Sheet.

## Sharing the sheet with the service account (detailed)
1. Open your `credentials.json` file in any text editor.
2. Find the line that says `client_email`. It will look like:
   ```
   "client_email": "portfolio-script@my-project-123.iam.gserviceaccount.com"
   ```
3. Copy that email address (without the quotes).
4. Open your Google Sheet in the browser.
5. Click the "Share" button in the top right.
6. Paste the email address into "Add people and groups".
7. Set permission to "Editor" so the script can write data.
8. Uncheck "Notify people" and click "Share" or "Send".

Now your Python script has permission to read and edit that specific sheet.

## Security
Do not hardcode secrets. Keep `.env` and `credentials.json` local and exclude them from version control.
