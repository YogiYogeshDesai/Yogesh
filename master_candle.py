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
# Upstox V2 Intraday API (1minute / 30minute સપોર્ટ કરે છે; 5m અને 15m માટે આપણે 1minute માંથી બનાવીશું!)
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
    # 1minute કેન્ડલમાંથી 5m કે 15m કેન્ડલ બનાવવી (કારણ કે Upstox V2 Intraday API માત્ર 1minute અને 30minute આપે છે!)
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
    
    # લેટેસ્ટ કેન્ડલ સૌથી ઉપર (index 0) રહે તે રીતે ઉલટાવો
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
            elif curr_close < mc_low:
                status = f"🔴 BREAKDOWN BELOW ({inside_count} Candles)"
            else:
                status = f"🟡 INSIDE RANGE ({inside_count} Candles)"
                
            return {
                "tf": tf_label,
                "mc_time": mc_time,
                "mc_high": mc_high,
                "mc_low": mc_low,
                "ltp": curr_close,
                "status": status
            }
    return None

def run_scanner():
    ist = pytz.timezone('Asia/Kolkata')
    now_str = dt.datetime.now(ist).strftime("%d-%m-%Y %H:%M:%S")
    
    stocks = get_fno_stocks()
    results = [["Stock Symbol", "Timeframe", "Master Candle Time", "MC High", "MC Low", "Current Price (LTP)", "Status", "Last Updated"]]
    
    api_success_count = 0
    for symbol, inst_key in stocks.items():
        encoded_key = inst_key.replace("|", "%7C")
        # Upstox V2 Intraday API માં સાચો URL '1minute' છે!
        url = f"{CANDLE_API}/{encoded_key}/1minute"
        
        try:
            res = requests.get(url, headers=headers, timeout=5).json()
            if res.get("status") == "success":
                api_success_count += 1
                raw_candles = res["data"]["candles"]
                
                # 15-Minute અને 5-Minute બંને ચેક કરો
                for tf in (15, 5):
                    tf_candles = resample_candles(raw_candles, tf)
                    mc_data = check_master_candle(tf_candles, f"{tf} Min")
                    if mc_data:
                        results.append([
                            symbol,
                            mc_data["tf"],
                            mc_data["mc_time"],
                            mc_data["mc_high"],
                            mc_data["mc_low"],
                            mc_data["ltp"],
                            mc_data["status"],
                            now_str
                        ])
            time.sleep(0.05)
        except Exception:
            continue

    new_sheet.clear()
    if len(results) > 1:
        new_sheet.update(values=results, range_name="A1")
    else:
        new_sheet.update(values=[[f"No Master Candle Stocks Found (Valid API: {api_success_count}/{len(stocks)})"], [f"Last Checked: {now_str}"]], range_name="A1")

if __name__ == "__main__":
    run_scanner()
