import os
import io
import gzip
import json
import time
import requests
import pandas as pd
import gspread
from oauth2client.service_account import ServiceAccountCredentials
import datetime as dt
import pytz

# ====== CONFIG ======
OLD_SHEET_NAME = "Upstox_Option_Chain"
OLD_TAB_NAME = "CurrentExp.Dec15"
TOKEN_CELL = "B1"

NEW_SHEET_NAME = "master candle 17.12.26"
NEW_TAB_NAME = "Scanner_Results"
# ====================

p1 = "https:" + "//spreadsheets." + "google." + "com/feeds"
p2 = "https:" + "//www." + "googleapis." + "com/auth/drive"
scope = [p1, p2]

creds_dict = json.loads(os.environ.get("GCP_CREDENTIALS"))
creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
client = gspread.authorize(creds)

old_sheet = client.open(OLD_SHEET_NAME).worksheet(OLD_TAB_NAME)
ACCESS_TOKEN = old_sheet.acell(TOKEN_CELL).value.strip()

new_spreadsheet = client.open(NEW_SHEET_NAME)
try:
    new_sheet = new_spreadsheet.worksheet(NEW_TAB_NAME)
except gspread.exceptions.WorksheetNotFound:
    new_sheet = new_spreadsheet.add_worksheet(title=NEW_TAB_NAME, rows="500", cols="15")

headers = {
    "Accept": "application/json",
    "Authorization": f"Bearer {ACCESS_TOKEN}",
    "User-Agent": "Mozilla/5.0"
}

COMPLETE_URL = "https:" + "//assets." + "upstox." + "com/market-quote/instruments/exchange/complete.json.gz"
CANDLE_API = "https:" + "//api." + "upstox." + "com/v2/historical-candle/intraday"

def get_fno_stocks():
    resp = requests.get(COMPLETE_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    resp.raise_for_status()
    with gzip.GzipFile(fileobj=io.BytesIO(resp.content)) as f:
        df = pd.read_json(f)
    
    fno_symbols = df[(df['segment'] == 'NSE_FO') & (df['instrument_type'] == 'FUT')]['underlying_symbol'].dropna().unique().tolist()
    eq_df = df[(df['segment'] == 'NSE_EQ') & (df['trading_symbol'].isin(fno_symbols))]
    return dict(zip(eq_df['trading_symbol'], eq_df['instrument_key']))

def resample_candles(raw_candles, timeframe_min):
    if not raw_candles:
        return []
    df = pd.DataFrame(raw_candles, columns=["time", "open", "high", "low", "close", "vol", "oi"])
    df["dt"] = pd.to_datetime(df["time"])
    df = df.sort_values("dt").set_index("dt")
    
    ohlc = df.resample(f"{timeframe_min}min", origin="start_day", offset="15min").agg({
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last"
    }).dropna().reset_index()
    
    ohlc = ohlc.iloc[::-1].reset_index(drop=True)
    result = []
    for _, r in ohlc.iterrows():
        result.append([r["dt"].strftime("%H:%M"), r["open"], r["high"], r["low"], r["close"]])
    return result

def check_master_candle(candles, tf_label):
    if len(candles) < 5:
        return None
    
    curr_close = candles[0][4]
    
    for mc_idx in range(4, min(len(candles), 25)):
        mc = candles[mc_idx]
        mc_time, mc_open, mc_high, mc_low, mc_close = mc[0], mc[1], mc[2], mc[3], mc[4]
        
        inside_count = 0
        all_inside = True
        for i in range(1, mc_idx):
            c_high, c_low = candles[i][2], candles[i][3]
            if c_high <= mc_high and c_low >= mc_low:
                inside_count += 1
            else:
                all_inside = False
                break
        
        if all_inside and inside_count >= 4:
            if curr_close > mc_high:
                status = f"🟢 BREAKOUT ABOVE ({inside_count} Candles)"
                priority = 1
            elif curr_close < mc_low:
                status = f"🔴 BREAKDOWN BELOW ({inside_count} Candles)"
                priority = 2
            else:
                status = f"🟡 INSIDE RANGE ({inside_count} Candles)"
                priority = 3
                
            return {
                "priority": priority,
                "inside_count": inside_count,
                "tf": tf_label,
                "mc_time": mc_time,
                "mc_high": round(float(mc_high), 2),
                "mc_low": round(float(mc_low), 2),
                "ltp": round(float(curr_close), 2),
                "status": status
            }
    return None

def run_scanner():
    ist = pytz.timezone('Asia/Kolkata')
    ist_now = dt.datetime.now(ist)
    mins = ist_now.hour * 60 + ist_now.minute

    # GitHub Actions માંથી આવતો Force Run ઇનપુટ ચેક કરો
    force_run = os.environ.get("FORCE_RUN", "").lower() == "true" or \
                os.environ.get("INPUT_FORCE_RUN", "").lower() == "true"
    
    # માર્કેટ બંધ હોય ત્યારે (9:00 AM પહેલાં, 3:45 PM પછી, અને શનિ-રવિ) સ્કિપ કરશે (જો Force Run અનચેક હોય તો)
    if not force_run and (ist_now.weekday() >= 5 or mins < 540 or mins > 945):
        print("⏸️ Market closed. Skipping update. (Force Run is unchecked)")
        return

    if force_run:
        print("⚡ Force Run enabled! Running even if market is closed...")

    now_str = ist_now.strftime("%d-%m-%Y %H:%M:%S")
    stocks = get_fno_stocks()
    raw_results = []
    api_success_count = 0

    for symbol, inst_key in stocks.items():
        encoded_key = inst_key.replace("|", "%7C")
        url = f"{CANDLE_API}/{encoded_key}/1minute"
        
        try:
            res = requests.get(url, headers=headers, timeout=5).json()
            if res.get("status") == "success":
                api_success_count += 1
                raw_candles = res["data"]["candles"]
                
                for tf in (15, 5):
                    tf_candles = resample_candles(raw_candles, tf)
                    mc_data = check_master_candle(tf_candles, f"{tf} Min")
                    if mc_data:
                        raw_results.append({
                            "priority": mc_data["priority"],
                            "inside_count": mc_data["inside_count"],
                            "row": [
                                symbol,
                                mc_data["tf"],
                                mc_data["mc_time"],
                                mc_data["mc_high"],
                                mc_data["mc_low"],
                                mc_data["ltp"],
                                mc_data["status"],
                                now_str
                            ]
                        })
            time.sleep(0.05)
        except Exception:
            continue

    raw_results.sort(key=lambda x: (x["priority"], -x["inside_count"]))

    header_row = ["Stock Symbol", "Timeframe", "Master Candle Time", "MC High", "MC Low", "Current Price (LTP)", "Status", "Last Updated"]
    final_rows = [header_row] + [item["row"] for item in raw_results]

    new_sheet.clear()
    if len(final_rows) > 1:
        new_sheet.update(values=final_rows, range_name="A1", value_input_option="USER_ENTERED")
        
        total_rows = len(final_rows)
        border_style = {"style": "SOLID", "color": {"red": 0.7, "green": 0.7, "blue": 0.7}}
        borders = {"top": border_style, "bottom": border_style, "left": border_style, "right": border_style}
        
        formats = [
            # Header Row Styling
            {
                "range": "A1:H1",
                "format": {
                    "backgroundColor": {"red": 0.15, "green": 0.30, "blue": 0.55},
                    "textFormat": {"foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0}, "bold": True},
                    "horizontalAlignment": "CENTER",
                    "borders": borders
                }
            },
            # સામાન્ય કોલમ (A, B, C, G, H) સેન્ટર એલાઇનમેન્ટ અને બોર્ડર
            {
                "range": f"A2:H{total_rows}",
                "format": {
                    "backgroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                    "textFormat": {"bold": False},
                    "horizontalAlignment": "CENTER",
                    "borders": borders
                }
            },
            # MC High (D), MC Low (E), અને LTP (F) માં 2 Decimal (0.00) અને Right Alignment
            {
                "range": f"D2:F{total_rows}",
                "format": {
                    "numberFormat": {"type": "NUMBER", "pattern": "0.00"},
                    "horizontalAlignment": "RIGHT"
                }
            },
            # Stock Symbol કોલમ બોલ્ડ
            {
                "range": f"A2:A{total_rows}",
                "format": {"textFormat": {"bold": True}}
            }
        ]
        
        green_bg = {"red": 0.72, "green": 0.90, "blue": 0.78}
        red_bg = {"red": 0.96, "green": 0.78, "blue": 0.78}
        yellow_bg = {"red": 1.0, "green": 0.96, "blue": 0.80}
        
        for idx, item in enumerate(raw_results, start=2):
            if item["priority"] == 1:
                row_bg = green_bg
            elif item["priority"] == 2:
                row_bg = red_bg
            else:
                row_bg = yellow_bg
                
            formats.append({
                "range": f"G{idx}",
                "format": {"backgroundColor": row_bg, "textFormat": {"bold": True}}
            })
            if item["priority"] in (1, 2):
                formats.append({
                    "range": f"A{idx}:H{idx}",
                    "format": {"backgroundColor": row_bg, "textFormat": {"bold": True}}
                })
                
        new_sheet.batch_format(formats)
    else:
        new_sheet.update(values=[[f"No Master Candle Stocks Found (Valid API: {api_success_count}/{len(stocks)})"], [f"Last Checked: {now_str}"]], range_name="A1")

if __name__ == "__main__":
    run_scanner()
