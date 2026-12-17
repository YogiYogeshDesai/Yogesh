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

# ====== CONFIG (જૂની શીટને અડ્યા વગર માત્ર B1 ટોકન વાંચશે) ======
OLD_SHEET_NAME = "Upstox_Option_Chain"
OLD_TAB_NAME = "CurrentExp.Dec15"
TOKEN_CELL = "B1"

NEW_SHEET_NAME = "master candle 17.12.26"
NEW_TAB_NAME = "Scanner_Results"
# ============================================================

p1 = "https:" + "//spreadsheets." + "google." + "com/feeds"
p2 = "https:" + "//www." + "googleapis." + "com/auth/drive"
scope = [p1, p2]

creds_dict = json.loads(os.environ.get("GCP_CREDENTIALS"))
creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
client = gspread.authorize(creds)

# જૂની શીટમાંથી માત્ર Access Token વાંચવો (Read-Only)
old_sheet = client.open(OLD_SHEET_NAME).worksheet(OLD_TAB_NAME)
ACCESS_TOKEN = old_sheet.acell(TOKEN_CELL).value.strip()

# નવી શીટ ઓપન કરો (જો Scanner_Results ટેબ ન હોય તો ઓટોમેટિક બની જશે)
new_spreadsheet = client.open(NEW_SHEET_NAME)
try:
    new_sheet = new_spreadsheet.worksheet(NEW_TAB_NAME)
except gspread.exceptions.WorksheetNotFound:
    new_sheet = new_spreadsheet.add_worksheet(title=NEW_TAB_NAME, rows="500", cols="15")

headers = {
    "Accept": "application/json",
    "Authorization": f"Bearer {ACCESS_TOKEN}",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

ASSETS_BASE = "https:" + "//assets." + "upstox." + "com/market-quote/instruments/exchange"
API_BASE = "https:" + "//api." + "upstox." + "com/v2/historical-candle/intraday"

def fetch_gzip_json(url):
    resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
    resp.raise_for_status()
    with gzip.GzipFile(fileobj=io.BytesIO(resp.content)) as f:
        return pd.read_json(f)

def get_fno_stocks():
    df = fetch_gzip_json(f"{ASSETS_BASE}/NSE.json.gz")
    nfo_df = fetch_gzip_json(f"{ASSETS_BASE}/NFO.json.gz")
    fno_symbols = nfo_df[nfo_df['instrument_type'] == 'FUT']['underlying_symbol'].unique().tolist()
    
    eq_df = df[(df['segment'] == 'NSE_EQ') & (df['trading_symbol'].isin(fno_symbols))]
    return dict(zip(eq_df['trading_symbol'], eq_df['instrument_key']))

def check_master_candle(candles):
    if len(candles) < 6:
        return None
    
    mc = candles[5]
    mc_time, mc_open, mc_high, mc_low, mc_close = mc[0], mc[1], mc[2], mc[3], mc[4]
    inside_candles = [candles[4], candles[3], candles[2], candles[1]]
    
    for c in inside_candles:
        c_high, c_low = c[2], c[3]
        if c_high > mc_high or c_low < mc_low:
            return None
            
    curr_close = candles[0][4]
    if curr_close > mc_high:
        status = "🟢 BREAKOUT ABOVE"
    elif curr_close < mc_low:
        status = "🔴 BREAKDOWN BELOW"
    else:
        status = "🟡 INSIDE RANGE"
        
    return {
        "mc_time": mc_time,
        "mc_high": mc_high,
        "mc_low": mc_low,
        "ltp": curr_close,
        "status": status
    }

def run_scanner():
    ist = pytz.timezone('Asia/Kolkata')
    now_str = dt.datetime.now(ist).strftime("%d-%m-%Y %H:%M:%S")
    
    stocks = get_fno_stocks()
    results = [["Stock Symbol", "Master Candle Time", "MC High", "MC Low", "Current Price (LTP)", "Status", "Last Updated"]]
    
    for symbol, inst_key in stocks.items():
        encoded_key = inst_key.replace("|", "%7C")
        url = f"{API_BASE}/{encoded_key}/15minute"
        
        try:
            res = requests.get(url, headers=headers, timeout=5).json()
            if res.get("status") == "success":
                candles = res["data"]["candles"]
                mc_data = check_master_candle(candles)
                if mc_data:
                    results.append([
                        symbol,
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
        new_sheet.update(values=[["No Master Candle Stocks Found"], [f"Last Checked: {now_str}"]], range_name="A1")

if __name__ == "__main__":
    run_scanner()
