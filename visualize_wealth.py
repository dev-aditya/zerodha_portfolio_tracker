import os
import re
import argparse
import webbrowser
from pathlib import Path

import pandas as pd
import gspread
import yfinance as yf
import plotly.express as px
import plotly.graph_objects as go
import plotly.io as pio
from oauth2client.service_account import ServiceAccountCredentials
from dotenv import load_dotenv

load_dotenv()

SHEET_NAME = os.getenv("GOOGLE_SHEET_NAME")
CREDENTIALS_FILE = "credentials.json"
GOLD_PROXY_TICKER = "GOLDBEES.NS"


def _parse_money(value) -> float:
    if value is None:
        return 0.0
    text = str(value).strip()
    if not text:
        return 0.0
    text = re.sub(r"[^0-9.\-]", "", text)
    return float(text) if text else 0.0


def _make_unique(name: str, used: set[str]) -> str:
    if name not in used:
        used.add(name)
        return name
    i = 2
    while f"{name} ({i})" in used:
        i += 1
    unique = f"{name} ({i})"
    used.add(unique)
    return unique


def _normalize_stock_ticker(asset: str) -> str:
    asset = (asset or "").strip()
    if ":" in asset:
        asset = asset.split(":")[-1]
    if asset.endswith(".NS") or asset.endswith(".BO"):
        return asset
    return f"{asset}.NS"


def _get_close_series(hist_data: pd.DataFrame, ticker: str):
    if hist_data is None or hist_data.empty:
        return None

    if isinstance(hist_data.columns, pd.MultiIndex):
        if ticker in hist_data.columns.get_level_values(0):
            series = hist_data[ticker].get("Close")
            return series
        return None

    return hist_data.get("Close")


def get_data_from_sheet():
    """Reads the Monthly_Snapshot tab to get current holdings and summary."""
    if not SHEET_NAME:
        raise RuntimeError("Missing GOOGLE_SHEET_NAME in environment")

    print("Reading Google Sheet...")
    scope = [
        "https://spreadsheets.google.com/feeds",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = ServiceAccountCredentials.from_json_keyfile_name(CREDENTIALS_FILE, scope)
    client = gspread.authorize(creds)
    sheet = client.open(SHEET_NAME)
    ws = sheet.worksheet("Monthly_Snapshot")

    gold_val = _parse_money(ws.acell("B5").value)
    savings_val = _parse_money(ws.acell("B6").value)

    all_values = ws.get_all_values()
    header_row_idx = None
    for i, row in enumerate(all_values):
        if "Asset" in row and "Type" in row and "Current Value" in row:
            header_row_idx = i
            break

    if header_row_idx is None:
        raise RuntimeError("Could not find holdings table headers in Monthly_Snapshot")

    headers = all_values[header_row_idx]
    data_rows = all_values[header_row_idx + 1 :]

    df = pd.DataFrame(data_rows, columns=headers)
    df = df.replace("", pd.NA)
    df = df.dropna(subset=["Asset", "Type"], how="all")

    for col in ["Quantity", "Current Value", "Invested Value"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)

    return df, float(gold_val), float(savings_val)


def fetch_trend_data(
    df, manual_gold_value: float, manual_savings_value: float, period: str
):
    """Fetches historical data and builds category + per-stock value series."""
    print("Fetching historical market data for trend analysis...")

    stocks = df[df.get("Type") == "Stock"].copy()
    mfs = df[df.get("Type") == "Mutual Fund"].copy()

    total_mf_value = float(mfs.get("Current Value", pd.Series(dtype=float)).sum())

    stock_defs = []
    for _, row in stocks.iterrows():
        asset = str(row.get("Asset", "")).strip()
        if not asset:
            continue
        stock_defs.append(
            {
                "asset": asset,
                "ticker": _normalize_stock_ticker(asset),
                "qty": float(row.get("Quantity", 0) or 0),
                "current_val": float(row.get("Current Value", 0) or 0),
            }
        )

    tickers = sorted({d["ticker"] for d in stock_defs})
    tickers.append(GOLD_PROXY_TICKER)

    hist_data = yf.download(
        tickers,
        period=period,
        group_by="ticker",
        threads=True,
        auto_adjust=False,
        progress=False,
    )

    if hist_data is None or hist_data.empty:
        index = pd.DatetimeIndex([pd.Timestamp.today().normalize()])
    else:
        index = hist_data.index

    portfolio_history = pd.DataFrame(index=index)

    used_cols: set[str] = set()
    stock_cols: dict[str, str] = {}

    portfolio_history["Stocks_Value"] = 0.0

    for d in stock_defs:
        col = _make_unique(f"Stock: {d['asset']}", used_cols)
        close = _get_close_series(hist_data, d["ticker"])

        if close is None or close.isnull().all():
            series = pd.Series(d["current_val"], index=index, dtype=float)
        else:
            series = close.reindex(index).ffill().bfill().astype(float) * float(
                d["qty"]
            )

        portfolio_history[col] = series
        portfolio_history["Stocks_Value"] += series
        stock_cols[d["asset"]] = col

    gold_close = _get_close_series(hist_data, GOLD_PROXY_TICKER)
    if gold_close is None or gold_close.isnull().all():
        portfolio_history["Gold_Value"] = float(manual_gold_value)
    else:
        gold_close = gold_close.reindex(index).ffill().bfill().astype(float)
        last_price = float(gold_close.iloc[-1]) if len(gold_close) else 0.0
        implied_units = float(manual_gold_value) / last_price if last_price > 0 else 0.0
        portfolio_history["Gold_Value"] = gold_close * implied_units

    portfolio_history["MF_Value"] = float(total_mf_value)
    portfolio_history["Savings_Value"] = float(manual_savings_value)

    portfolio_history["Total_Wealth"] = (
        portfolio_history["Stocks_Value"]
        + portfolio_history["Gold_Value"]
        + portfolio_history["MF_Value"]
        + portfolio_history["Savings_Value"]
    )

    return portfolio_history.dropna(how="all"), stock_cols


def _fig_net_worth_breakdown(
    df_portfolio, gold_val: float, savings_val: float
) -> go.Figure:
    stock_val = float(
        df_portfolio[df_portfolio.get("Type") == "Stock"]
        .get("Current Value", pd.Series(dtype=float))
        .sum()
    )
    mf_val = float(
        df_portfolio[df_portfolio.get("Type") == "Mutual Fund"]
        .get("Current Value", pd.Series(dtype=float))
        .sum()
    )

    labels = ["Stocks", "Mutual Funds", "Digital Gold", "Savings"]
    values = [stock_val, mf_val, float(gold_val), float(savings_val)]
    colors = ["#3498db", "#2ecc71", "#f1c40f", "#95a5a6"]

    clean = [(l, v, c) for (l, v, c) in zip(labels, values, colors) if v and v > 0]
    if clean:
        labels, values, colors = map(list, zip(*clean))

    total = sum(values) if values else 0.0

    fig = go.Figure(
        data=[
            go.Pie(
                labels=labels,
                values=values,
                hole=0.55,
                marker=dict(colors=colors),
                textinfo="percent+label",
            )
        ]
    )
    fig.update_layout(
        title=f"Net Worth Breakdown (Total: ₹{total:,.0f})",
        margin=dict(l=20, r=20, t=60, b=20),
        legend=dict(orientation="h"),
    )
    return fig


def _fig_top_holdings(df_portfolio, top_n: int) -> go.Figure:
    df2 = df_portfolio.copy()
    if "Current Value" not in df2.columns:
        df2["Current Value"] = 0

    top = df2.sort_values(by="Current Value", ascending=False).head(max(1, int(top_n)))
    fig = px.bar(
        top,
        x="Current Value",
        y="Asset",
        orientation="h",
        title=f"Top {len(top)} Holdings by Value",
    )
    fig.update_layout(
        margin=dict(l=40, r=20, t=60, b=20), yaxis=dict(autorange="reversed")
    )
    fig.update_xaxes(tickformat=",")
    return fig


def _fig_trend_categories(trend_df: pd.DataFrame) -> go.Figure:
    x = trend_df.index
    fig = go.Figure()

    stacks = [
        ("Savings", "Savings_Value", "#95a5a6"),
        ("Mutual Funds", "MF_Value", "#2ecc71"),
        ("Gold", "Gold_Value", "#f1c40f"),
        ("Stocks", "Stocks_Value", "#3498db"),
    ]

    for name, col, color in stacks:
        if col in trend_df.columns:
            fig.add_trace(
                go.Scatter(
                    x=x,
                    y=trend_df[col],
                    name=name,
                    mode="lines",
                    stackgroup="one",
                    line=dict(width=0.5, color=color),
                )
            )

    fig.add_trace(
        go.Scatter(
            x=x,
            y=trend_df.get("Total_Wealth"),
            name="Total Net Worth",
            mode="lines",
            line=dict(color="black", width=2),
        )
    )

    fig.update_layout(
        title="Portfolio Growth Trend (Stacked)",
        margin=dict(l=40, r=20, t=60, b=20),
        yaxis_title="Value (INR)",
        hovermode="x unified",
    )
    fig.update_yaxes(tickformat=",")
    return fig


def _fig_trend_all_assets(trend_df: pd.DataFrame) -> go.Figure:
    x = trend_df.index
    fig = go.Figure()

    lines = [
        ("Stocks", "Stocks_Value", "#3498db"),
        ("Mutual Funds", "MF_Value", "#2ecc71"),
        ("Gold", "Gold_Value", "#f1c40f"),
        ("Savings", "Savings_Value", "#95a5a6"),
        ("Total Net Worth", "Total_Wealth", "black"),
    ]

    for name, col, color in lines:
        if col in trend_df.columns:
            fig.add_trace(
                go.Scatter(
                    x=x,
                    y=trend_df[col],
                    name=name,
                    mode="lines",
                    line=dict(color=color, width=2),
                )
            )

    fig.update_layout(
        title="Portfolio Trend (Lines)",
        margin=dict(l=40, r=20, t=60, b=20),
        yaxis_title="Value (INR)",
        hovermode="x unified",
    )
    fig.update_yaxes(tickformat=",")
    return fig


def _fig_trend_stocks_only(trend_df: pd.DataFrame) -> go.Figure:
    x = trend_df.index
    fig = go.Figure()

    fig.add_trace(
        go.Scatter(
            x=x,
            y=trend_df.get("Stocks_Value"),
            name="Stocks (Total)",
            mode="lines",
            line=dict(width=2),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=x,
            y=trend_df.get("Total_Wealth"),
            name="Total Net Worth",
            mode="lines",
            line=dict(color="black", width=2),
            opacity=0.6,
        )
    )

    fig.update_layout(
        title="Stocks Trend",
        margin=dict(l=40, r=20, t=60, b=20),
        yaxis_title="Value (INR)",
        hovermode="x unified",
    )
    fig.update_yaxes(tickformat=",")
    return fig


def _fig_trend_mf_only(trend_df: pd.DataFrame) -> go.Figure:
    x = trend_df.index
    fig = go.Figure()

    fig.add_trace(
        go.Scatter(
            x=x,
            y=trend_df.get("MF_Value"),
            name="Mutual Funds (Total)",
            mode="lines",
            line=dict(width=2),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=x,
            y=trend_df.get("Total_Wealth"),
            name="Total Net Worth",
            mode="lines",
            line=dict(color="black", width=2),
            opacity=0.6,
        )
    )

    fig.update_layout(
        title="Mutual Funds Trend",
        margin=dict(l=40, r=20, t=60, b=20),
        yaxis_title="Value (INR)",
        hovermode="x unified",
    )
    fig.update_yaxes(tickformat=",")
    return fig


def _fig_trend_individual_stocks(
    df_portfolio: pd.DataFrame,
    trend_df: pd.DataFrame,
    stock_cols: dict[str, str],
    top_n: int,
):
    stocks = df_portfolio[df_portfolio.get("Type") == "Stock"].copy()
    if stocks.empty:
        fig = go.Figure()
        fig.update_layout(title="Individual Stocks (no stock holdings found)")
        return fig

    stocks = stocks.sort_values(by="Current Value", ascending=False)
    stocks = stocks.head(max(1, int(top_n)))

    fig = go.Figure()
    x = trend_df.index

    for _, row in stocks.iterrows():
        asset = str(row.get("Asset", "")).strip()
        col = stock_cols.get(asset)
        if not col or col not in trend_df.columns:
            continue
        fig.add_trace(go.Scatter(x=x, y=trend_df[col], name=asset, mode="lines"))

    fig.add_trace(
        go.Scatter(
            x=x,
            y=trend_df.get("Stocks_Value"),
            name="Stocks (Total)",
            mode="lines",
            line=dict(color="black", width=2),
        )
    )

    fig.update_layout(
        title=f"Individual Stocks Trend (Top {len(stocks)})",
        margin=dict(l=40, r=20, t=60, b=20),
        yaxis_title="Value (INR)",
        hovermode="x unified",
    )
    fig.update_yaxes(tickformat=",")
    return fig


def _render_html(figs: list[tuple[str, go.Figure]], output_path: Path, auto_open: bool):
    output_path.parent.mkdir(parents=True, exist_ok=True)

    parts = [
        "<!doctype html>",
        "<html>",
        "<head>",
        "<meta charset='utf-8'/>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'/>",
        "<title>Wealth Dashboard</title>",
        "<style>body{font-family:system-ui,Segoe UI,Arial;margin:20px;} .card{margin:16px 0;padding:12px;border:1px solid #eee;border-radius:10px;} h2{margin:0 0 10px 0;}</style>",
        "</head>",
        "<body>",
        "<h1>Wealth Dashboard</h1>",
    ]

    include_js = True
    for title, fig in figs:
        parts.append("<div class='card'>")
        parts.append(f"<h2>{title}</h2>")
        parts.append(pio.to_html(fig, include_plotlyjs=include_js, full_html=False))
        parts.append("</div>")
        include_js = False

    parts.append("</body></html>")

    output_path.write_text("\n".join(parts), encoding="utf-8")
    print(f"Wrote dashboard: {output_path}")

    if auto_open:
        webbrowser.open(output_path.resolve().as_uri())


def main():
    parser = argparse.ArgumentParser(
        description="Visualize portfolio wealth from Monthly_Snapshot in a browser."
    )
    parser.add_argument(
        "--view",
        default="consolidated",
        choices=[
            "consolidated",
            "individual",
            "all-assets",
            "stocks",
            "mutual-funds",
            "all",
        ],
        help="Which trend chart(s) to render.",
    )
    parser.add_argument(
        "--top-n", type=int, default=10, help="Top N holdings/stocks for charts."
    )
    parser.add_argument(
        "--period", default="2y", help="yfinance period, e.g. 1y, 2y, 5y"
    )
    parser.add_argument(
        "--output", default="wealth_dashboard.html", help="Output HTML file path"
    )

    open_group = parser.add_mutually_exclusive_group()
    open_group.add_argument(
        "--open", dest="open", action="store_true", help="Open output in browser"
    )
    open_group.add_argument(
        "--no-open", dest="open", action="store_false", help="Do not open browser"
    )
    parser.set_defaults(open=True)

    args = parser.parse_args()

    df_holdings, gold_val, sav_val = get_data_from_sheet()
    trend_data, stock_cols = fetch_trend_data(
        df_holdings, gold_val, sav_val, args.period
    )

    figs: list[tuple[str, go.Figure]] = []
    figs.append(
        (
            "Net Worth Breakdown",
            _fig_net_worth_breakdown(df_holdings, gold_val, sav_val),
        )
    )
    figs.append(("Top Holdings", _fig_top_holdings(df_holdings, args.top_n)))

    if args.view in ("consolidated", "all"):
        figs.append(("Consolidated (Stacked)", _fig_trend_categories(trend_data)))

    if args.view in ("all-assets", "all"):
        figs.append(("All Assets (Lines)", _fig_trend_all_assets(trend_data)))

    if args.view in ("stocks", "all"):
        figs.append(("Stocks (Total)", _fig_trend_stocks_only(trend_data)))

    if args.view in ("mutual-funds", "all"):
        figs.append(("Mutual Funds (Total)", _fig_trend_mf_only(trend_data)))

    if args.view in ("individual", "all"):
        figs.append(
            (
                "Individual Stocks",
                _fig_trend_individual_stocks(
                    df_holdings, trend_data, stock_cols, args.top_n
                ),
            )
        )

    _render_html(figs, Path(args.output), args.open)


if __name__ == "__main__":
    main()
