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

# નવી શીટ ઓપન કરો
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
    # complete.json.gz માંથી બધા F&O સ્ટોક્સ મેળવવા (આ URL 100% કામ કરે છે)
    resp = requests.get(COMPLETE_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    resp.raise_for_status()
    with gzip.GzipFile(fileobj=io.BytesIO(resp.content)) as f:
        df = pd.read_json(f)
    
    # NSE_FO માં FUT સ્ટોક્સ શોધવા
    fno_symbols = df[(df['segment'] == 'NSE_FO') & (df['instrument_type'] == 'FUT')]['underlying_symbol'].dropna().unique().tolist()
    
    # NSE_EQ માંથી તેમના instrument_key લેવા
    eq_df = df[(df['segment'] == 'NSE_EQ') & (df['trading_symbol'].isin(fno_symbols))]
    return dict(zip(eq_df['trading_symbol'], eq_df['instrument_key']))

def check_master_candle(candles):
    # આજના દિવસની બધી પૂરી થયેલી કેન્ડલ્સમાં Master Candle શોધશે (ઓછામાં ઓછી 3 Inside Candles)
    if len(candles) < 5:
        return None
    
    curr_close = candles[0][4]
    
    # index 4 થી લઈને આજના દિવસની જૂની કેન્ડલ્સ સુધી ચેક કરો (ઓછામાં ઓછી 3 કેન્ડલ અંદર હોવી જોઈએ)
    for mc_idx in range(4, min(len(candles), 20)):
        mc = candles[mc_idx]
        mc_time, mc_open, mc_high, mc_low, mc_close = mc[0], mc[1], mc[2], mc[3], mc[4]
        
        # mc_idx પછીની અને index 1 (છેલ્લી બંધ થયેલી કેન્ડલ) સુધીની બધી કેન્ડલ અંદર હોવી જોઈએ
        inside_count = 0
        all_inside = True
        for i in range(1, mc_idx):
            c_high, c_low = candles[i][2], candles[i][3]
            if c_high <= mc_high and c_low >= mc_low:
                inside_count += 1
            else:
                all_inside = False
                break
        
        # જો ઓછામાં ઓછી 3 કેન્ડલ અંદર હોય (તમે 3 ને બદલે 4 પણ રાખી શકો છો)
        if all_inside and inside_count >= 3:
            if curr_close > mc_high:
                status = f"🟢 BREAKOUT ABOVE ({inside_count} Candles)"
            elif curr_close < mc_low:
                status = f"🔴 BREAKDOWN BELOW ({inside_count} Candles)"
            else:
                status = f"🟡 INSIDE RANGE ({inside_count} Candles)"
                
            return {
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
    print(f"Total F&O Stocks Found: {len(stocks)}")
    
    results = [["Stock Symbol", "Master Candle Time", "MC High", "MC Low", "Current Price (LTP)", "Status", "Last Updated"]]
    
    for symbol, inst_key in stocks.items():
        encoded_key = inst_key.replace("|", "%7C")
        url = f"{CANDLE_API}/{encoded_key}/15minute"
        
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
        new_sheet.update(values=[[f"No Master Candle Stocks Found (Scanned {len(stocks)} F&O Stocks)"], [f"Last Checked: {now_str}"]], range_name="A1")

if __name__ == "__main__":
    run_scanner()
