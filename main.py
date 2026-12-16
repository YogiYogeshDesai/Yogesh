import requests
import pandas as pd
import gspread
from oauth2client.service_account import ServiceAccountCredentials
import datetime as dt

# ====== CONFIG ======
SERVICE_ACCOUNT_JSON = "gifted-kit-464813-m4.json"
SHEET_NAME = "Upstox_Option_Chain"
TAB_NAME = "CurrentExp.Dec15"
BACKUP_TAB_NAME = "Backup_History"
TOKEN_CELL = "B1"
INSTRUMENT_KEY = "NSE_INDEX|Nifty 50"
START_RANGE = "C7"
# ====================

p1 = "https:" + "//spreadsheets." + "google." + "com/feeds"
p2 = "https:" + "//www." + "googleapis." + "com/auth/drive"
scope = [p1, p2]

creds = ServiceAccountCredentials.from_json_keyfile_name(SERVICE_ACCOUNT_JSON, scope)
client = gspread.authorize(creds)
spreadsheet = client.open(SHEET_NAME)
sheet = spreadsheet.worksheet(TAB_NAME)

try:
    backup_sheet = spreadsheet.worksheet(BACKUP_TAB_NAME)
except gspread.exceptions.WorksheetNotFound:
    backup_sheet = spreadsheet.add_worksheet(title=BACKUP_TAB_NAME, rows="5000", cols="12")

def ensure_backup_top_layout():
    """ફોટા મુજબ Row 1-3 માં Summary + Difference અને Row 4 માં Header સેટ કરે છે"""
    row4_val = backup_sheet.acell("A4").value or ""
    if row4_val != "Date":
        if (backup_sheet.acell("A1").value or "") == "Date":
            backup_sheet.insert_rows([[], [], []], row=1)

        backup_headers = [
            "Date", "Time", "Expiry", "Spot Price", "Net Change",
            "Call Writing (13:23)", "Put Writing (13:23)", "Sentiment",
            "PCR", "Total Call OI (8:28)", "Total Put OI (8:28)"
        ]
        top_updates = [
            {"range": "E1", "values": [["5-Min Diff:"]]},
            {"range": "F1", "values": [["=F2-F3"]]},
            {"range": "G1", "values": [["=G2-G3"]]},
            {"range": "H1", "values": [['=IF(G1>F1, "PUT WRITING (BULLISH)", "CALL WRITING (BEARISH)")']]},
            {"range": "E2", "values": [["Last 5 Min:"]]},
            {"range": "F2", "values": [["=SUM(F5:F9)"]]},
            {"range": "G2", "values": [["=SUM(G5:G9)"]]},
            {"range": "E3", "values": [["Prev 5 Min:"]]},
            {"range": "F3", "values": [["=SUM(F6:F10)"]]},
            {"range": "G3", "values": [["=SUM(G6:G10)"]]},
            {"range": "A4:K4", "values": [backup_headers]}
        ]
        backup_sheet.batch_update(top_updates, value_input_option="USER_ENTERED")
        backup_sheet.format("E1:E3", {"textFormat": {"bold": True}, "horizontalAlignment": "RIGHT"})
        backup_sheet.format("F1:G3", {"textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
        backup_sheet.format("A4:K4", {
            "backgroundColor": {"red": 0.9, "green": 0.9, "blue": 0.9},
            "textFormat": {"bold": True},
            "horizontalAlignment": "CENTER"
        })
COLUMNS = [
    'call_vol','call_iv','call_vega','call_gamma','call_theta','call_delta',
    'call_prev_oi','call_oi','call_ltp','strike',
    'put_ltp','put_oi','put_prev_oi','put_delta','put_theta',
    'put_gamma','put_vega','put_iv','put_vol'
]

BASE_UPSTOX = "https:" + "//api." + "upstox." + "com/v2"
URL_CONTRACT = BASE_UPSTOX + "/option/contract"
URL_CHAIN = BASE_UPSTOX + "/option/chain"
URL_QUOTE = BASE_UPSTOX + "/market-quote/quotes"

def get_nearest_expiry(headers, ist_now):
    try:
        resp = requests.get(
            URL_CONTRACT,
            params={"instrument_key": INSTRUMENT_KEY},
            headers=headers,
            timeout=10
        )
        if resp.status_code == 200:
            contracts = resp.json().get("data", []) or []
            today_str = ist_now.strftime("%Y-%m-%d")
            expiries = sorted(list(set(
                c.get("expiry") for c in contracts
                if c.get("expiry") and c.get("expiry") >= today_str
            )))
            if expiries:
                return expiries[0]
    except Exception as e:
        print(f"Expiry fetch error: {e}")
    return None

def run_once():
    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    mins = ist_now.hour * 60 + ist_now.minute
    if ist_now.weekday() >= 5 or mins < 540 or mins > 945:
        print("⏸️ Market closed. Skipping update.")
        return

    token = (sheet.acell(TOKEN_CELL).value or "").strip()
    if not token:
        print("❌ B1 માં access_token નથી.")
        return

    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}

    expiry_date = get_nearest_expiry(headers, ist_now)
    if not expiry_date:
        print("❌ Expiry date મળી નથી.")
        return

    spot, net_change = 0.0, 0.0
    try:
        q_resp = requests.get(URL_QUOTE, params={"instrument_key": INSTRUMENT_KEY}, headers=headers, timeout=10)
        if q_resp.status_code == 200:
            item = q_resp.json().get("data", {}).get("NSE_INDEX:Nifty 50", {})
            spot = float(item.get("last_price", 0) or 0)
            prev = float((item.get("ohlc", {}) or {}).get("close", 0) or item.get("close_price", 0) or 0)
            net_change = float(item.get("net_change", 0) or 0)
            if net_change == 0 and spot > 0 and prev > 0:
                net_change = spot - prev
    except Exception as e:
        print(f"Quote error: {e}")

    resp = requests.get(URL_CHAIN, params={"instrument_key": INSTRUMENT_KEY, "expiry_date": expiry_date}, headers=headers, timeout=15)
    if resp.status_code != 200:
        print(f"❌ HTTP {resp.status_code}: {resp.text}")
        return

    oc = resp.json().get("data", []) or []
    if not oc:
        return

    rows = []
    oc_spot = 0
    for item in oc:
        if oc_spot == 0:
            oc_spot = item.get('underlying_spot_price', 0)
        cm = item.get('call_options', {}).get('market_data', {}) or {}
        cg = item.get('call_options', {}).get('option_greeks', {}) or {}
        pm = item.get('put_options', {}).get('market_data', {}) or {}
        pg = item.get('put_options', {}).get('option_greeks', {}) or {}

        rows.append([
            cm.get('volume', 0), cg.get('iv', 0), cg.get('vega', 0), cg.get('gamma', 0), cg.get('theta', 0), cg.get('delta', 0),
            cm.get('prev_oi', 0), cm.get('oi', 0), cm.get('ltp', 0), item.get('strike_price', 0),
            pm.get('ltp', 0), pm.get('oi', 0), pm.get('prev_oi', 0), pg.get('delta', 0), pg.get('theta', 0),
            pg.get('gamma', 0), pg.get('vega', 0), pg.get('iv', 0), pm.get('volume', 0)
        ])

    df = pd.DataFrame(rows, columns=COLUMNS).sort_values('strike').reset_index(drop=True)
    final_spot = spot if spot > 0 else oc_spot

    if final_spot > 0 and not df.empty:
        atm_idx = (df['strike'] - final_spot).abs().idxmin()
        df = df.iloc[max(0, atm_idx - 10):min(len(df), atm_idx + 11)].reset_index(drop=True)
    sheet.batch_clear(["A7:U45"])
    sheet.format("A7:U40", {"backgroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0}, "textFormat": {"bold": False}})

    date_str = ist_now.strftime("%Y-%m-%d")
    now_str = ist_now.strftime("%I:%M:%S %p")
    change_str = f"{net_change:+.2f}"

    sheet.batch_update([
        {"range": "G1", "values": [[now_str]]},
        {"range": "C2", "values": [[expiry_date]]},
        {"range": "C3", "values": [[f"{float(final_spot):.2f}"]]},
        {"range": "C4", "values": [[change_str]]},
        {"range": "J4", "values": [["=SUM(J13:J23)"]]},
        {"range": "J6", "values": [["=SUM(J8:J28)"]]},
        {"range": "N4", "values": [["=SUM(N13:N23)"]]},
        {"range": "N6", "values": [["=SUM(N8:N28)"]]}
    ], value_input_option="USER_ENTERED")

    red_bg = {"red": 0.96, "green": 0.80, "blue": 0.80}
    green_bg = {"red": 0.72, "green": 0.88, "blue": 0.80}
    sheet.format("C4", {"backgroundColor": green_bg if net_change >= 0 else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    near_df = df.iloc[5:16]
    near_call_oi = int(near_df['call_oi'].sum())
    near_put_oi = int(near_df['put_oi'].sum())
    total_call_oi = int(df['call_oi'].sum())
    total_put_oi = int(df['put_oi'].sum())

    is_bullish = near_put_oi > near_call_oi
    sentiment_text = "PUT WRITING (BULLISH)" if is_bullish else "CALL WRITING (BEARISH)"
    pcr_val = round(near_put_oi / near_call_oi, 2) if near_call_oi > 0 else 0

    banner_bg = green_bg if is_bullish else red_bg
    sheet.format("K4:M4", {"backgroundColor": banner_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    sheet.update(range_name=START_RANGE, values=[COLUMNS] + df.values.tolist(), value_input_option="USER_ENTERED")
    sheet.format("C7:U7", {"backgroundColor": {"red": 0.92, "green": 0.92, "blue": 0.92}, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    if final_spot > 0 and not df.empty:
        df['strike'] = pd.to_numeric(df['strike'], errors='coerce')
        atm_row_num = 8 + int((df['strike'] - float(final_spot)).abs().idxmin())
        sheet.format(f"C{atm_row_num}:U{atm_row_num}", {"backgroundColor": {"red": 1.0, "green": 0.95, "blue": 0.4}, "textFormat": {"bold": True}})

    ensure_backup_top_layout()
    backup_row = [
        date_str, now_str, expiry_date, round(float(final_spot), 2), change_str,
        near_call_oi, near_put_oi, sentiment_text, pcr_val, total_call_oi, total_put_oi
    ]
    backup_sheet.insert_row(backup_row, index=5, value_input_option="USER_ENTERED")

    white_bg = {"red": 1.0, "green": 1.0, "blue": 1.0}
    backup_sheet.format("A5:D5", {"backgroundColor": white_bg, "textFormat": {"bold": False}, "horizontalAlignment": "CENTER"})
    backup_sheet.format("I5:K5", {"backgroundColor": white_bg, "textFormat": {"bold": False}, "horizontalAlignment": "CENTER"})
    backup_sheet.format("E5", {"backgroundColor": green_bg if net_change >= 0 else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    backup_sheet.format("F5", {"backgroundColor": red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    backup_sheet.format("G5", {"backgroundColor": green_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    backup_sheet.format("H5", {"backgroundColor": banner_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    # દરેક અપડેટ વખતે F2:G3 ના ફોર્મ્યુલા સ્થિર રાખવા માટે (જેથી ખસી ન જાય)
    backup_sheet.batch_update([
        {"range": "F2", "values": [["=SUM(F5:F9)"]]},
        {"range": "G2", "values": [["=SUM(G5:G9)"]]},
        {"range": "F3", "values": [["=SUM(F6:F10)"]]},
        {"range": "G3", "values": [["=SUM(G6:G10)"]]}
    ], value_input_option="USER_ENTERED")

    diff_h1_val = str(backup_sheet.acell("H1").value or "")
    h1_bg = green_bg if "BULLISH" in diff_h1_val else red_bg
        backup_sheet.format("H5", {"backgroundColor": banner_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    # F2:G3 ના ફોર્મ્યુલા ક્યારેય ખસે નહીં તે માટે ફરીથી સેટ કરો
    backup_sheet.batch_update([
        {"range": "F2", "values": [["=SUM(F5:F9)"]]},
        {"range": "G2", "values": [["=SUM(G5:G9)"]]},
        {"range": "F3", "values": [["=SUM(F6:F10)"]]},
        {"range": "G3", "values": [["=SUM(G6:G10)"]]}
    ], value_input_option="USER_ENTERED")

    # F1, G1 અને H1 ની વેલ્યુ વાંચીને તે મુજબ લાલ/લીલો કલર આપો
    top_vals = backup_sheet.get("F1:H1")
    f1_val = float(top_vals[0][0]) if top_vals and len(top_vals[0]) > 0 and top_vals[0][0] != "" else 0
    g1_val = float(top_vals[0][1]) if top_vals and len(top_vals[0]) > 1 and top_vals[0][1] != "" else 0
    h1_val = str(top_vals[0][2]) if top_vals and len(top_vals[0]) > 2 else ""

    # F1 (Call Writing): પ્લસ હોય તો લાલ, માઈનસ હોય તો લીલો
    f1_bg = red_bg if f1_val >= 0 else green_bg
    backup_sheet.format("F1", {"backgroundColor": f1_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    # G1 (Put Writing): પ્લસ હોય તો લીલો, માઈનસ હોય તો લાલ
    g1_bg = green_bg if g1_val >= 0 else red_bg
    backup_sheet.format("G1", {"backgroundColor": g1_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    # H1 (Sentiment): BULLISH હોય તો લીલો, BEARISH હોય તો લાલ
    h1_bg = green_bg if "BULLISH" in h1_val else red_bg
        backup_sheet.format("H5", {"backgroundColor": banner_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    # F2:G3 ના ફોર્મ્યુલા ક્યારેય ખસે નહીં તે માટે ફરીથી સેટ કરો
    backup_sheet.batch_update([
        {"range": "F2", "values": [["=SUM(F5:F9)"]]},
        {"range": "G2", "values": [["=SUM(G5:G9)"]]},
        {"range": "F3", "values": [["=SUM(F6:F10)"]]},
        {"range": "G3", "values": [["=SUM(G6:G10)"]]}
    ], value_input_option="USER_ENTERED")

    # F1, G1 અને H1 ની વેલ્યુ વાંચીને તે મુજબ લાલ/લીલો કલર આપો
    top_vals = backup_sheet.get("F1:H1")
    f1_val = float(top_vals[0][0]) if top_vals and len(top_vals[0]) > 0 and top_vals[0][0] != "" else 0
    g1_val = float(top_vals[0][1]) if top_vals and len(top_vals[0]) > 1 and top_vals[0][1] != "" else 0
    h1_val = str(top_vals[0][2]) if top_vals and len(top_vals[0]) > 2 else ""

    # F1 (Call Writing): પ્લસ હોય તો લાલ, માઈનસ હોય તો લીલો
    f1_bg = red_bg if f1_val >= 0 else green_bg
    backup_sheet.format("F1", {"backgroundColor": f1_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    # G1 (Put Writing): પ્લસ હોય તો લીલો, માઈનસ હોય તો લાલ
    g1_bg = green_bg if g1_val >= 0 else red_bg
    backup_sheet.format("G1", {"backgroundColor": g1_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    # H1 (Sentiment): BULLISH હોય તો લીલો, BEARISH હોય તો લાલ
    h1_bg = green_bg if "BULLISH" in h1_val else red_bg
    backup_sheet.format("H1", {"backgroundColor": h1_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    print(f"✅ Updated & Backed up @ {now_str} | Spot={final_spot} | {sentiment_text}")

if __name__ == "__main__":
    run_once()

