import os                                                    # <-- નવું
import json                                                  # <-- નવું
import requests
import pandas as pd
import gspread
from oauth2client.service_account import ServiceAccountCredentials
import datetime as dt

# ====== CONFIG ======
# SERVICE_ACCOUNT_JSON = "gifted-kit-464813-m4.json"         # <-- આ લાઇન કાઢી નાખો અથવા # મૂકી બંધ કરો
SHEET_NAME = "Upstox_Option_Chain"
TAB_NAME = "CurrentExp.Dec15"              # 1. વીકલી એક્સપાયરી ટેબ
MONTHLY_TAB_NAME = "Monthly_Expiry"        # 2. ચાલુ મન્થલી એક્સપાયરી ટેબ
NEXT_MONTHLY_TAB = "Next_2_Monthly"        # 3. Next & 2nd Next Monthly (ઉપર-નીચે એક જ ટેબમાં)
BACKUP_TAB_NAME = "Backup_History"
TOKEN_CELL = "B1"
INSTRUMENT_KEY = "NSE_INDEX|Nifty 50"
START_RANGE = "C7"
# ====================

p1 = "https:" + "//spreadsheets." + "google." + "com/feeds"
p2 = "https:" + "//www." + "googleapis." + "com/auth/drive"
scope = [p1, p2]

# જૂની લાઇન: creds = ServiceAccountCredentials.from_json_keyfile_name(SERVICE_ACCOUNT_JSON, scope)
# તેની જગ્યાએ આ ૨ નવી લાઇન મૂકો:
creds_dict = json.loads(os.environ.get("GCP_CREDENTIALS"))   # <-- નવું
creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope) # <-- નવું

client = gspread.authorize(creds)
spreadsheet = client.open(SHEET_NAME)
sheet = spreadsheet.worksheet(TAB_NAME)


p1 = "https:" + "//spreadsheets." + "google." + "com/feeds"
p2 = "https:" + "//www." + "googleapis." + "com/auth/drive"
scope = [p1, p2]

creds_dict = json.loads(os.environ.get("GCP_CREDENTIALS"))
creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
client = gspread.authorize(creds)
spreadsheet = client.open(SHEET_NAME)
sheet = spreadsheet.worksheet(TAB_NAME)

def get_or_create_tab(tab_title, rows="120", cols="26"):
    try:
        return spreadsheet.worksheet(tab_title)
    except gspread.exceptions.WorksheetNotFound:
        return spreadsheet.add_worksheet(title=tab_title, rows=rows, cols=cols)

monthly_sheet = get_or_create_tab(MONTHLY_TAB_NAME)
next_monthly_sheet = get_or_create_tab(NEXT_MONTHLY_TAB, rows="150", cols="26")
backup_sheet = get_or_create_tab(BACKUP_TAB_NAME, rows="5000", cols="15")

def ensure_backup_top_layout():
    row4_val = backup_sheet.acell("A4").value or ""
    if row4_val != "Date":
        if (backup_sheet.acell("A1").value or "") == "Date":
            backup_sheet.insert_rows([[], [], []], row=1)

    backup_headers = [
        "Date", "Time", "Expiry", "Spot Price", "Net Change",
        "Call Writing (13:23)", "Put Writing (13:23)", "Sentiment",
        "PCR", "Total Call OI (8:28)", "Total Put OI (8:28)",
        "Today Call Chg", "Today Put Chg", "Today Trend"
    ]
    top_updates = [
        {"range": "E1", "values": [["5-Min Diff:"]]},
        {"range": "F1", "values": [["=F2-F3"]]},
        {"range": "G1", "values": [["=G2-G3"]]},
        {"range": "H1", "values": [['=IF(G1>F1, "PUT WRITING (BULLISH)", "CALL WRITING (BEARISH)")']]},
        {"range": "E2", "values": [["Latest (F5):"]]},
        {"range": "F2", "values": [["=F5"]]},
        {"range": "G2", "values": [["=G5"]]},
        {"range": "E3", "values": [["5m Ago (F10):"]]},
        {"range": "F3", "values": [["=F10"]]},
        {"range": "G3", "values": [["=G10"]]},
        {"range": "A4:N4", "values": [backup_headers]}
    ]
    backup_sheet.batch_update(top_updates, value_input_option="USER_ENTERED")
    backup_sheet.format("E1:E3", {"textFormat": {"bold": True}, "horizontalAlignment": "RIGHT"})
    backup_sheet.format("F1:G3", {"textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    backup_sheet.format("A4:N4", {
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

def get_all_expiries(headers, ist_now):
    """Weekly, Current Monthly, Next Monthly અને 2nd Next Monthly શોધે છે"""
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
            if not expiries:
                return None, []

            weekly_exp = expiries[0]
            # દરેક મહિના (YYYY-MM) ની છેલ્લી તારીખ (Monthly Expiry) અલગ તારવો
            month_map = {}
            for e in expiries:
                ym = e[:7]
                month_map[ym] = e  # sorted હોવાથી દરેક મહિનાની છેલ્લી તારીખ સેવ થશે

            monthly_list = [month_map[ym] for ym in sorted(month_map.keys())]
            return weekly_exp, monthly_list[:3]  # [Current Monthly, Next Monthly, 2nd Next Monthly]
    except Exception as e:
        print(f"Expiry fetch error: {e}")
    return None, []

def fetch_and_fill_block(target_sheet, headers, expiry_date, spot, net_change, ist_now, offset=0, title_label=""):
    """કોઈ પણ ટેબમાં offset મુજબ (ઉપર offset=0, નીચે offset=30) આખું Option Chain ડેશબોર્ડ ભરે છે"""
    resp = requests.get(URL_CHAIN, params={"instrument_key": INSTRUMENT_KEY, "expiry_date": expiry_date}, headers=headers, timeout=15)
    if resp.status_code != 200:
        print(f"❌ HTTP {resp.status_code} for {expiry_date}")
        return None

    oc = resp.json().get("data", []) or []
    if not oc:
        return None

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

    df = pd.DataFrame(rows, columns=COLUMNS).fillna(0).sort_values('strike').reset_index(drop=True)
    final_spot = spot if spot > 0 else oc_spot

    if final_spot > 0 and not df.empty:
        atm_idx = (df['strike'] - final_spot).abs().idxmin()
        df = df.iloc[max(0, atm_idx - 10):min(len(df), atm_idx + 11)].reset_index(drop=True)

    r1 = 1 + offset
    r2 = 2 + offset
    r3 = 3 + offset
    r4 = 4 + offset
    r5 = 5 + offset
    r6 = 6 + offset
    r7 = 7 + offset
    r8 = 8 + offset
    r13 = 13 + offset
    r23 = 23 + offset
    r28 = 28 + offset

    target_sheet.batch_clear([f"A{r7}:U{r28 + 2}"])
    target_sheet.format(f"A{r7}:U{r28 + 2}", {"backgroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0}, "textFormat": {"bold": False}})

    now_str = ist_now.strftime("%I:%M:%S %p")
    change_str = f"{net_change:+.2f}"

    near_df = df.iloc[5:16] if len(df) >= 16 else df
    near_call_oi = int(near_df['call_oi'].sum())
    near_put_oi = int(near_df['put_oi'].sum())
    total_call_oi = int(df['call_oi'].sum())
    total_put_oi = int(df['put_oi'].sum())

    today_call_chg = int((near_df['call_oi'] - near_df['call_prev_oi']).sum())
    today_put_chg = int((near_df['put_oi'] - near_df['put_prev_oi']).sum())

    is_bullish = near_put_oi > near_call_oi
    sentiment_text = "PUT WRITING (BULLISH)" if is_bullish else "CALL WRITING (BEARISH)"
    pcr_val = round(near_put_oi / near_call_oi, 2) if near_call_oi > 0 else 0

    is_today_bullish = today_put_chg > today_call_chg
    today_trend_text = "TODAY BULLISH (PUT ADD)" if is_today_bullish else "TODAY BEARISH (CALL ADD)"

    try:
        target_sheet.merge_cells(f"K{r4}:M{r4}")
    except:
        pass

    updates = [
        {"range": f"F{r1}", "values": [["Last Update:"]]},
        {"range": f"G{r1}", "values": [[now_str]]},
        {"range": f"C{r2}", "values": [[expiry_date]]},
        {"range": f"C{r3}", "values": [[f"{float(final_spot):.2f}"]]},
        {"range": f"C{r4}", "values": [[change_str]]},
        {"range": f"H{r4}", "values": [["Call Writing:"]]},
        {"range": f"J{r4}", "values": [[f"=SUM(J{r13}:J{r23})"]]},
        {"range": f"K{r4}", "values": [[f'=IF(N{r4}>J{r4}, "PUT WRITING (BULLISH)", "CALL WRITING (BEARISH)")']]},
        {"range": f"N{r4}", "values": [[f"=SUM(N{r13}:N{r23})"]]},
        {"range": f"O{r4}", "values": [["Put Writing:"]]},
        {"range": f"L{r5}", "values": [["PCR"]]},
        {"range": f"N{r5}", "values": [[f"=IFERROR(ROUND(N{r4}/J{r4}, 2), 0)"]]},
        {"range": f"P{r5}", "values": [["Today OI Chg:"]]},
        {"range": f"Q{r5}", "values": [[f"{today_call_chg:+}"]]},
        {"range": f"R{r5}", "values": [[f"{today_put_chg:+}"]]},
        {"range": f"S{r5}", "values": [[today_trend_text]]},
        {"range": f"C{r6}", "values": [[f"=SUM(C{r8}:C{r28})"]]},
        {"range": f"J{r6}", "values": [[f"=SUM(J{r8}:J{r28})"]]},
        {"range": f"L{r6}", "values": [["TOTAL OI"]]},
        {"range": f"N{r6}", "values": [[f"=SUM(N{r8}:N{r28})"]]},
        {"range": f"U{r6}", "values": [[f"=SUM(U{r8}:U{r28})"]]}
    ]
    if title_label:
        updates.append({"range": f"C{r1}", "values": [[title_label]]})

    target_sheet.batch_update(updates, value_input_option="USER_ENTERED")

    red_bg = {"red": 0.96, "green": 0.80, "blue": 0.80}
    green_bg = {"red": 0.72, "green": 0.88, "blue": 0.80}
    banner_bg = green_bg if is_bullish else red_bg
    today_bg = green_bg if is_today_bullish else red_bg

    if title_label:
        target_sheet.format(f"C{r1}", {"backgroundColor": {"red": 0.85, "green": 0.92, "blue": 1.0}, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    target_sheet.format(f"C{r3}", {"backgroundColor": red_bg, "textFormat": {"bold": True}})
    target_sheet.format(f"C{r4}", {"backgroundColor": green_bg if net_change >= 0 else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    target_sheet.format(f"J{r4}", {"backgroundColor": red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    target_sheet.format(f"N{r4}", {"backgroundColor": green_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    target_sheet.format(f"K{r4}:M{r4}", {"backgroundColor": banner_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    target_sheet.format(f"C{r6}", {"backgroundColor": red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    target_sheet.format(f"U{r6}", {"backgroundColor": green_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    target_sheet.format(f"P{r5}", {"textFormat": {"bold": True}})
    target_sheet.format(f"Q{r5}", {"backgroundColor": red_bg if today_call_chg >= 0 else green_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    target_sheet.format(f"R{r5}", {"backgroundColor": green_bg if today_put_chg >= 0 else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    target_sheet.format(f"S{r5}", {"backgroundColor": today_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    target_sheet.update(range_name=f"C{r7}", values=[COLUMNS] + df.values.tolist(), value_input_option="USER_ENTERED")
    target_sheet.format(f"C{r7}:U{r7}", {"backgroundColor": {"red": 0.92, "green": 0.92, "blue": 0.92}, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    if final_spot > 0 and not df.empty:
        df['strike'] = pd.to_numeric(df['strike'], errors='coerce')
        atm_row_num = r8 + int((df['strike'] - float(final_spot)).abs().idxmin())
        target_sheet.format(f"C{atm_row_num}:U{atm_row_num}", {"backgroundColor": {"red": 1.0, "green": 0.95, "blue": 0.4}, "textFormat": {"bold": True}})

    return {
        "final_spot": final_spot, "change_str": change_str,
        "near_call_oi": near_call_oi, "near_put_oi": near_put_oi,
        "sentiment_text": sentiment_text, "pcr_val": pcr_val,
        "total_call_oi": total_call_oi, "total_put_oi": total_put_oi,
        "today_call_chg": today_call_chg, "today_put_chg": today_put_chg,
        "today_trend_text": today_trend_text, "banner_bg": banner_bg, "today_bg": today_bg
    }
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

    weekly_exp, monthly_list = get_all_expiries(headers, ist_now)
    if not weekly_exp:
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

    # 1. Weekly Sheet Update
    w_res = fetch_and_fill_block(sheet, headers, weekly_exp, spot, net_change, ist_now, offset=0)
    if not w_res:
        return

    # 2. Current Monthly Sheet Update
    if len(monthly_list) >= 1:
        fetch_and_fill_block(monthly_sheet, headers, monthly_list[0], spot, net_change, ist_now, offset=0, title_label="CURRENT MONTHLY")

        # 3. Next Month (દા.ત. JAN EXPIRY) & 2nd Next Month (દા.ત. FEB EXPIRY) ઓટોમેટિક નામ સાથે
    if len(monthly_list) >= 2:
        m1_name = dt.datetime.strptime(monthly_list[1], "%Y-%m-%d").strftime("%b").upper() + " EXPIRY"
        fetch_and_fill_block(next_monthly_sheet, headers, monthly_list[1], spot, net_change, ist_now, offset=0, title_label=m1_name)
    if len(monthly_list) >= 3:
        m2_name = dt.datetime.strptime(monthly_list[2], "%Y-%m-%d").strftime("%b").upper() + " EXPIRY"
        fetch_and_fill_block(next_monthly_sheet, headers, monthly_list[2], spot, net_change, ist_now, offset=30, title_label=m2_name)

    # 4. Backup History Update (Weekly ના આધારે)
    date_str = ist_now.strftime("%Y-%m-%d")
    now_str = ist_now.strftime("%I:%M:%S %p")
    red_bg = {"red": 0.96, "green": 0.80, "blue": 0.80}
    green_bg = {"red": 0.72, "green": 0.88, "blue": 0.80}
    white_bg = {"red": 1.0, "green": 1.0, "blue": 1.0}

    ensure_backup_top_layout()
    backup_row = [
        date_str, now_str, weekly_exp, round(float(w_res["final_spot"]), 2), w_res["change_str"],
        w_res["near_call_oi"], w_res["near_put_oi"], w_res["sentiment_text"], w_res["pcr_val"],
        w_res["total_call_oi"], w_res["total_put_oi"],
        w_res["today_call_chg"], w_res["today_put_chg"], w_res["today_trend_text"]
    ]
    backup_sheet.insert_row(backup_row, index=5, value_input_option="USER_ENTERED")

    backup_sheet.format("A5:N5", {"backgroundColor": white_bg, "textFormat": {"bold": False}, "horizontalAlignment": "CENTER"})
    backup_sheet.format("E5", {"backgroundColor": green_bg if net_change >= 0 else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    backup_sheet.format("F5", {"backgroundColor": red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    backup_sheet.format("G5", {"backgroundColor": green_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    backup_sheet.format("H5", {"backgroundColor": w_res["banner_bg"], "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    backup_sheet.format("L5", {"backgroundColor": red_bg if w_res["today_call_chg"] >= 0 else green_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    backup_sheet.format("M5", {"backgroundColor": green_bg if w_res["today_put_chg"] >= 0 else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    backup_sheet.format("N5", {"backgroundColor": w_res["today_bg"], "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})

    backup_sheet.batch_update([
        {"range": "F1", "values": [["=F2-F3"]]},
        {"range": "G1", "values": [["=G2-G3"]]},
        {"range": "H1", "values": [['=IF(G1>F1, "PUT WRITING (BULLISH)", "CALL WRITING (BEARISH)")']]},
        {"range": "F2", "values": [["=F5"]]},
        {"range": "G2", "values": [["=G5"]]},
        {"range": "F3", "values": [["=F10"]]},
        {"range": "G3", "values": [["=G10"]]}
    ], value_input_option="USER_ENTERED")

    try:
        top_vals = backup_sheet.get("F1:H1")
        f1_val = float(str(top_vals[0][0]).replace(",", "").strip()) if top_vals and len(top_vals[0]) > 0 else 0
        g1_val = float(str(top_vals[0][1]).replace(",", "").strip()) if top_vals and len(top_vals[0]) > 1 else 0
        h1_val = str(top_vals[0][2]) if top_vals and len(top_vals[0]) > 2 else ""

        backup_sheet.format("F1", {"backgroundColor": red_bg if f1_val >= 0 else green_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
        backup_sheet.format("G1", {"backgroundColor": green_bg if g1_val >= 0 else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
        backup_sheet.format("H1", {"backgroundColor": green_bg if "BULLISH" in h1_val else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"})
    except Exception as e:
        print(f"Color format note: {e}")

    print(f"✅ All 4 Expiries Updated @ {now_str} | Weekly={weekly_exp} | Monthlies={monthly_list}")

if __name__ == "__main__":
    run_once()
