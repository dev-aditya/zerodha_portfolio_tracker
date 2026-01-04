import os
import datetime
import pandas as pd
import gspread
import yfinance as yf
from kiteconnect import KiteConnect
from oauth2client.service_account import ServiceAccountCredentials
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# --- CONFIGURATION ---
API_KEY = os.getenv("KITE_API_KEY")
API_SECRET = os.getenv("KITE_API_SECRET")
SHEET_NAME = os.getenv("GOOGLE_SHEET_NAME")
CREDENTIALS_FILE = "credentials.json"


def get_kite_session():
    """Authenticates with Zerodha Kite (Daily Login Flow)."""
    kite = KiteConnect(api_key=API_KEY)

    print(f"1. Login to this URL: {kite.login_url()}")
    print("2. After login, you will be redirected to localhost.")
    request_token = input(
        "3. Copy the 'request_token' from the browser URL and paste it here: "
    ).strip()

    try:
        data = kite.generate_session(request_token, api_secret=API_SECRET)
        kite.set_access_token(data["access_token"])
        print("✅ Kite Session Active!")
        return kite
    except Exception as e:
        print(f"❌ Login Failed: {e}")
        exit()


def fetch_kite_holdings(kite):
    """Fetches both Equity and Mutual Fund holdings."""
    print("Fetching Equity holdings...")
    equity_holdings = kite.holdings()

    print("Fetching Mutual Fund holdings...")
    # NOTE: If this fails, your API app might not have 'mf' permissions or
    # you might need to enable it in the developer console.
    try:
        mf_holdings = kite.mf_holdings()
    except Exception as e:
        print(f"⚠️ Could not fetch MF holdings: {e}")
        mf_holdings = []

    data = []

    # --- PROCESS EQUITIES ---
    for h in equity_holdings:
        symbol = h["tradingsymbol"]
        qty = h["quantity"]
        # Skip if quantity is 0
        if qty == 0:
            continue

        avg_price = h["average_price"]
        exchange = h["exchange"]

        # Determine price (same logic as before)
        current_price = h["last_price"]
        source = "Kite (Cached)"

        if exchange == "NSE":
            try:
                yf_ticker = f"{symbol}.NS"
                ticker_data = yf.Ticker(yf_ticker)
                fast_info = ticker_data.fast_info
                live_price = (
                    fast_info.last_price
                    if fast_info.last_price
                    else fast_info.previous_close
                )
                if live_price:
                    current_price = live_price
                    source = "Yahoo Finance"
            except:
                pass

        current_val = qty * current_price
        invested_val = qty * avg_price
        pnl = current_val - invested_val
        pnl_pct = (pnl / invested_val * 100) if invested_val > 0 else 0

        data.append(
            {
                "Asset": symbol,
                "Type": "Stock",
                "Quantity": qty,
                "Avg Cost": avg_price,
                "Current Price": current_price,
                "Invested Value": invested_val,
                "Current Value": current_val,
                "P&L": pnl,
                "P&L %": pnl_pct,
                "Source": source,
            }
        )

    # --- PROCESS MUTUAL FUNDS ---
    for mf in mf_holdings:
        # MF objects usually have fields: 'tradingsymbol', 'quantity', 'average_price', 'last_price', 'pnl'
        symbol = mf.get("tradingsymbol", mf.get("fund_name", "Unknown MF"))
        qty = mf["quantity"]
        if qty == 0:
            continue

        avg_price = mf["average_price"]
        current_price = mf["last_price"]
        invested_val = qty * avg_price
        current_val = qty * current_price
        pnl = current_val - invested_val
        pnl_pct = (pnl / invested_val * 100) if invested_val > 0 else 0

        data.append(
            {
                "Asset": symbol,
                "Type": "Mutual Fund",
                "Quantity": qty,
                "Avg Cost": avg_price,
                "Current Price": current_price,
                "Invested Value": invested_val,
                "Current Value": current_val,
                "P&L": pnl,
                "P&L %": pnl_pct,
                "Source": "Kite MF API",
            }
        )

    return pd.DataFrame(data)


def update_google_sheet(df):
    """Updates the Google Sheet with consolidated data and sums multiple manual entries."""
    print("Connecting to Google Sheets...")
    scope = [
        "https://spreadsheets.google.com/feeds",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = ServiceAccountCredentials.from_json_keyfile_name(CREDENTIALS_FILE, scope)
    client = gspread.authorize(creds)

    try:
        sheet = client.open(SHEET_NAME)
    except gspread.SpreadsheetNotFound:
        print(f"❌ Spreadsheet '{SHEET_NAME}' not found.")
        return

    # --- 1. READ & SUM MANUAL DATA ---
    try:
        manual_ws = sheet.worksheet("Manual_Data")

        # Get all values from Column B (Gold Amounts) and Column D (Savings Amounts)
        # We assume Row 1 is headers, so we slice [1:] to skip it.
        raw_gold_vals = manual_ws.col_values(2)[1:]
        raw_sav_vals = manual_ws.col_values(4)[1:]

        # Helper to clean and sum data (removes commas, handles empty cells)
        def clean_sum(values):
            total = 0.0
            for v in values:
                # Remove currency symbols or commas if present (e.g., "1,00,000" -> "100000")
                clean_v = str(v).replace(",", "").replace("₹", "").strip()
                if clean_v and clean_v.replace(".", "", 1).isdigit():
                    total += float(clean_v)
            return total

        gold_total = clean_sum(raw_gold_vals)
        savings_total = clean_sum(raw_sav_vals)

        print(
            f"✅ Calculated Manual Data: Gold Total={gold_total}, Savings Total={savings_total}"
        )

    except Exception as e:
        print(f"⚠️ Could not read 'Manual_Data' tab. Using 0. Error: {e}")
        gold_total = 0
        savings_total = 0

    # --- 2. PREPARE DATAFRAME ---
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    total_equity_value = df["Current Value"].sum()
    total_net_worth = total_equity_value + gold_total + savings_total

    summary_data = [
        ["UPDATED AT", timestamp],
        ["TOTAL NET WORTH", total_net_worth],
        ["", ""],
        ["Equity + MF (Automated)", total_equity_value],
        ["Digital Gold (Manual)", gold_total],
        ["Savings Accounts (Manual)", savings_total],
        ["", ""],
        ["Total Unrealized P&L", df["P&L"].sum()],
    ]

    # --- 3. WRITE TO SHEET ---
    try:
        target_ws = sheet.worksheet("Monthly_Snapshot")
        target_ws.clear()
    except gspread.WorksheetNotFound:
        target_ws = sheet.add_worksheet(title="Monthly_Snapshot", rows=100, cols=20)

    target_ws.update(range_name="A1", values=summary_data)
    target_ws.update(
        range_name="A10", values=[df.columns.values.tolist()] + df.values.tolist()
    )

    print("✅ Google Sheet Updated Successfully!")


if __name__ == "__main__":
    # 1. Login
    kite_sess = get_kite_session()

    # 2. Fetch & Process Data
    df_portfolio = fetch_kite_holdings(kite_sess)

    if not df_portfolio.empty:
        # 3. Push to Sheets
        update_google_sheet(df_portfolio)
    else:
        print("No holdings found.")
