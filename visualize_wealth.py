import os
import pandas as pd
import gspread
import yfinance as yf
import matplotlib.pyplot as plt
import seaborn as sns
from oauth2client.service_account import ServiceAccountCredentials
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

SHEET_NAME = os.getenv("GOOGLE_SHEET_NAME")
CREDENTIALS_FILE = "credentials.json"
GOLD_PROXY_TICKER = "GOLDBEES.NS"


def get_data_from_sheet():
    """Reads the Monthly_Snapshot tab to get current holdings and summary."""
    print("Reading Google Sheet...")
    scope = [
        "https://spreadsheets.google.com/feeds",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = ServiceAccountCredentials.from_json_keyfile_name(CREDENTIALS_FILE, scope)
    client = gspread.authorize(creds)
    sheet = client.open(SHEET_NAME)
    ws = sheet.worksheet("Monthly_Snapshot")

    # 1. Get Summary Totals
    gold_val = float(ws.acell("B5").value.replace(",", "").replace("₹", ""))
    savings_val = float(ws.acell("B6").value.replace(",", "").replace("₹", ""))

    # 2. Get Portfolio Table
    all_values = ws.get_all_values()
    headers = all_values[9]
    data_rows = all_values[10:]

    df = pd.DataFrame(data_rows, columns=headers)
    df["Quantity"] = pd.to_numeric(df["Quantity"])
    df["Current Value"] = pd.to_numeric(df["Current Value"])

    return df, gold_val, savings_val


def fetch_trend_data(df, manual_gold_value, manual_savings_value):
    """
    Fetches 1-year historical data.
    Handles missing tickers by using a flat constant value.
    """
    print("Fetching historical market data for trend analysis...")

    stocks = df[df["Type"] == "Stock"].copy()
    mfs = df[df["Type"] == "Mutual Fund"].copy()

    # Calculate total constant value for MFs
    total_mf_value = mfs["Current Value"].sum()

    # Prepare Stock Ticker List
    tickers_list = []
    ticker_map = {}

    for _, row in stocks.iterrows():
        original_name = row["Asset"]
        yf_ticker = (
            f"{original_name}.NS"
            if not (original_name.endswith(".NS") or original_name.endswith(".BO"))
            else original_name
        )
        tickers_list.append(yf_ticker)
        ticker_map[yf_ticker] = {
            "qty": row["Quantity"],
            "current_val": row["Current Value"],
        }

    tickers_list.append(GOLD_PROXY_TICKER)

    # Fetch Data
    hist_data = yf.download(tickers_list, period="2y", group_by="ticker", threads=True)

    if not hist_data.empty:
        portfolio_history = pd.DataFrame(index=hist_data.index)
    else:
        portfolio_history = pd.DataFrame()

    portfolio_history["Stocks_Value"] = 0.0

    # --- 1. STOCK HISTORY ---
    for yf_ticker, info in ticker_map.items():
        qty = info["qty"]
        current_val_flat = info["current_val"]

        try:
            if yf_ticker in hist_data.columns:
                if isinstance(hist_data.columns, pd.MultiIndex):
                    price_series = hist_data[yf_ticker]["Close"]
                else:
                    price_series = hist_data["Close"]

                if price_series.isnull().all():
                    raise ValueError("No Data")

                # UPDATED SYNTAX: .ffill() instead of .fillna(method='ffill')
                portfolio_history["Stocks_Value"] += price_series.ffill().bfill() * qty
            else:
                raise ValueError("Ticker not in columns")
        except Exception:
            # Fallback: Add flat constant value for missing/delisted stocks
            portfolio_history["Stocks_Value"] += current_val_flat

    # --- 2. GOLD HISTORY ---
    try:
        if GOLD_PROXY_TICKER in hist_data.columns:
            if isinstance(hist_data.columns, pd.MultiIndex):
                gold_prices = hist_data[GOLD_PROXY_TICKER]["Close"]
            else:
                gold_prices = hist_data["Close"]

            current_gold_proxy_price = gold_prices.iloc[-1]
            implied_gold_units = manual_gold_value / current_gold_proxy_price

            # UPDATED SYNTAX
            portfolio_history["Gold_Value"] = gold_prices.ffill() * implied_gold_units
        else:
            portfolio_history["Gold_Value"] = manual_gold_value
    except Exception:
        portfolio_history["Gold_Value"] = manual_gold_value

    # --- 3. MUTUAL FUNDS & SAVINGS (FLAT) ---
    portfolio_history["MF_Value"] = total_mf_value
    portfolio_history["Savings_Value"] = manual_savings_value

    # --- 4. TOTAL WEALTH ---
    portfolio_history["Total_Wealth"] = (
        portfolio_history["Stocks_Value"]
        + portfolio_history["Gold_Value"]
        + portfolio_history["MF_Value"]
        + portfolio_history["Savings_Value"]
    )

    return portfolio_history.dropna()


def create_dashboard(df_portfolio, gold_val, savings_val, trend_df):
    """Generates the Light Theme charts."""

    plt.style.use("default")
    sns.set_theme(style="whitegrid")

    fig = plt.figure(figsize=(14, 9))
    fig.suptitle("Wealth Dashboard (1-Year Backtest)", fontsize=16, fontweight="bold")

    # --- A. NET WORTH BREAKDOWN (Donut Chart) ---
    ax1 = plt.subplot2grid((2, 2), (0, 0))

    stock_val = df_portfolio[df_portfolio["Type"] == "Stock"]["Current Value"].sum()
    mf_val = df_portfolio[df_portfolio["Type"] == "Mutual Fund"]["Current Value"].sum()

    labels = ["Stocks", "Mutual Funds", "Digital Gold", "Savings"]
    sizes = [stock_val, mf_val, gold_val, savings_val]
    colors = ["#3498db", "#2ecc71", "#f1c40f", "#95a5a6"]

    # Filter out zero values to avoid messy charts
    clean_labels = [l for l, s in zip(labels, sizes) if s > 0]
    clean_sizes = [s for s in sizes if s > 0]
    clean_colors = [c for l, c, s in zip(labels, colors, sizes) if s > 0]

    ax1.pie(
        clean_sizes,
        labels=clean_labels,
        colors=clean_colors,
        autopct="%1.1f%%",
        startangle=140,
        pctdistance=0.85,
        wedgeprops=dict(width=0.4),
    )
    ax1.set_title(f"Net Worth: ₹{sum(sizes)/100000:.2f} Lakhs")

    # --- B. TOP 5 HOLDINGS (Bar Chart) ---
    ax2 = plt.subplot2grid((2, 2), (0, 1))
    top_holdings = df_portfolio.sort_values(by="Current Value", ascending=False).head(5)

    sns.barplot(
        x="Current Value",
        y="Asset",
        data=top_holdings,
        ax=ax2,
        hue="Asset",
        palette="Blues_d",
        legend=False,
    )

    ax2.set_title("Top 5 Assets by Value")
    ax2.set_xlabel("Value (INR)")
    ax2.set_ylabel("")

    # --- C. TOTAL WEALTH TREND (Stacked Area Chart) ---
    ax3 = plt.subplot2grid((2, 2), (1, 0), colspan=2)

    x = trend_df.index
    y_savings = trend_df["Savings_Value"]
    y_mf = trend_df["MF_Value"]
    y_gold = trend_df["Gold_Value"]
    y_stocks = trend_df["Stocks_Value"]

    ax3.stackplot(
        x,
        y_savings,
        y_mf,
        y_gold,
        y_stocks,
        labels=["Savings", "Mutual Funds", "Gold", "Stocks"],
        colors=["#95a5a6", "#2ecc71", "#f1c40f", "#3498db"],
        alpha=0.8,
    )

    ax3.plot(
        x,
        trend_df["Total_Wealth"],
        color="black",
        linewidth=1.5,
        label="Total Net Worth",
    )

    ax3.set_title("Portfolio Growth Trend (Stacked)")
    ax3.set_ylabel("Total Value (INR)")
    ax3.legend(loc="upper left")

    plt.tight_layout(rect=[0, 0.03, 1, 0.95])
    plt.show()


if __name__ == "__main__":
    df_holdings, gold_val, sav_val = get_data_from_sheet()
    trend_data = fetch_trend_data(df_holdings, gold_val, sav_val)
    create_dashboard(df_holdings, gold_val, sav_val, trend_data)
