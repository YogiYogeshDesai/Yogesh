import os
import json
import requests
import pandas as pd
import gspread
from oauth2client.service_account import ServiceAccountCredentials
import datetime as dt

# ====== CONFIG ======
SHEET_NAME = "Upstox_Option_Chain"
TAB_NAME = "current expiry (001)"
MONTHLY_TAB_NAME = "Monthly_Expiry"
NEXT_MONTHLY_TAB = "Next_2_Monthly"
BACKUP_TAB_NAME = "Backup_History"
PREV_DATA_TAB_NAME = "prevDay_Bacup"

TOKEN_SHEET_ID = "1kIKvEm7YGPdYwSH4aW6ozulQM0D1KwSjO9DNDz40jQY"
TOKEN_TAB_NAME = "Config"
TOKEN_CELL = "B1"

INSTRUMENT_KEY = "NSE_INDEX|Nifty 50"

BASE_UPSTOX = "https:" + "//api." + "upstox." + "com/v2"
URL_CONTRACT = BASE_UPSTOX + "/option/contract"
URL_CHAIN = BASE_UPSTOX + "/option/chain"
URL_QUOTE = BASE_UPSTOX + "/market-quote/quotes"

p1 = "https:" + "//spreadsheets." + "google." + "com/feeds"
p2 = "https:" + "//www." + "googleapis." + "com/auth/drive"
scope = [p1, p2]

creds_dict = json.loads(os.environ.get("GCP_CREDENTIALS"))
creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
client = gspread.authorize(creds)
spreadsheet = client.open(SHEET_NAME)

# ફક્ત બેકગ્રાઉન્ડમાં ટોકન લાવવો (શીટના B1 માં લખવાનું બંધ કર્યું છે)
token_spreadsheet = client.open_by_key(TOKEN_SHEET_ID)
token_tab = token_spreadsheet.worksheet(TOKEN_TAB_NAME)
ACCESS_TOKEN = token_tab.acell(TOKEN_CELL).value.strip()

def get_or_create_tab(tab_title, rows="120", cols="26"):
    try:
        return spreadsheet.worksheet(tab_title)
    except gspread.exceptions.WorksheetNotFound:
        return spreadsheet.add_worksheet(title=tab_title, rows=rows, cols=cols)

sheet = get_or_create_tab(TAB_NAME)
monthly_sheet = get_or_create_tab(MONTHLY_TAB_NAME)
next_monthly_sheet = get_or_create_tab(NEXT_MONTHLY_TAB, rows="150", cols="26")
backup_sheet = get_or_create_tab(BACKUP_TAB_NAME, rows="5000", cols="15")
prev_data_sheet = get_or_create_tab(PREV_DATA_TAB_NAME, rows="200", cols="25")

COLUMNS = [
    'call_delta', 'call_vol Today', 'call_vol P.day', 'call_oi_chg', 'call_oi',
    'call_p.low', 'call_low', 'call_p.high', 'call_high', 'call_ltp',
    'strike',
    'put_ltp', 'put_high', 'put_prevhigh', 'put_low', 'put_prevlow',
    'put_oi', 'put_oi_chg', 'put_vol P.day', 'put_delta'
]

PREV_HEADERS = [
    "date", "expiry", "strike",
    "c_prev_vol", "c_prev_high", "c_prev_low", "c_prev_close",
    "p_prev_vol", "p_prev_high", "p_prev_low", "p_prev_close",
    "c_today_vol", "c_today_high", "c_today_low", "c_today_last",
    "p_today_vol", "p_today_high", "p_today_low", "p_today_last"
]

def get_nifty_future_key(headers, ist_now):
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
            futs = [
                c for c in contracts
                if c.get("instrument_type") == "FUT" and c.get("expiry", "") >= today_str
            ]
            if futs:
                futs.sort(key=lambda x: x.get("expiry", ""))
                return futs[0].get("instrument_key")
    except Exception as e:
        print(f"Future key error: {e}")
    return None

def update_top_indices_ticker(target_sheet, headers, ist_now):
    fut_key = get_nifty_future_key(headers, ist_now)
    items = [
        ("NIFTY", "NSE_INDEX|Nifty 50", "A1:B1", "A2:B2", True),
        ("Nifty Future", fut_key, "C1:D1", "C2:D2", True),
        ("Nifty IT", "NSE_INDEX|Nifty IT", "E1:F1", "E2:F2", True),
        ("Nifty Realty", "NSE_INDEX|Nifty Realty", "G1:H1", "G2:H2", True),
        ("Nifty Bank", "NSE_INDEX|Nifty Bank", "I1:J1", "I2:J2", True),
        ("Nifty Infra", "NSE_INDEX|Nifty Infra", "K1", "K2", False),
        ("Nifty Energy", "NSE_INDEX|Nifty Energy", "L1", "L2", False),
        ("Nifty Fin Service", "NSE_INDEX|Nifty Fin Service", "M1", "M2", False),
        ("Nifty PSU Bank", "NSE_INDEX|Nifty PSU Bank", "N1", "N2", False),
        ("Nifty PSE", "NSE_INDEX|Nifty PSE", "O1", "O2", False),
        ("Nifty FMCG", "NSE_INDEX|Nifty FMCG", "P1", "P2", False),
        ("Nifty Auto", "NSE_INDEX|Nifty Auto", "Q1", "Q2", False),
        ("Nifty Pharma", "NSE_INDEX|Nifty Pharma", "R1", "R2", False),
        ("Nifty Metal", "NSE_INDEX|Nifty Metal", "S1", "S2", False),
        ("Nifty Media", "NSE_INDEX|Nifty Media", "T1", "T2", False),
    ]
    valid_keys = [k for _, k, _, _, _ in items if k]
    quote_data = {}
    if valid_keys:
        try:
            r = requests.get(
                URL_QUOTE,
                params={"instrument_key": ",".join(valid_keys)},
                headers=headers,
                timeout=12
            )
            if r.status_code == 200:
                quote_data = r.json().get("data", {}) or {}
        except Exception as e:
            print(f"Ticker quote error: {e}")

    header_bg = {"red": 0.89, "green": 0.93, "blue": 0.98}
    green_txt = {"red": 0.05, "green": 0.55, "blue": 0.15}
    red_txt = {"red": 0.80, "green": 0.08, "blue": 0.08}

    updates = []
    formats = [
        {"range": "A1:T1", "format": {"backgroundColor": header_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE"}},
        {"range": "A2:T2", "format": {"backgroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0}, "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE", "wrapStrategy": "WRAP"}}
    ]

    for label, ikey, h_rng, v_rng, is_merged in items:
        if is_merged:
            try:
                target_sheet.merge_cells(h_rng)
                target_sheet.merge_cells(v_rng)
            except Exception:
                pass
        top_left_h = h_rng.split(":")[0]
        top_left_v = v_rng.split(":")[0]
        updates.append({"range": top_left_h, "values": [[label]]})

        info = None
        if ikey:
            colon_key = ikey.replace("|", ":")
            info = quote_data.get(colon_key) or quote_data.get(ikey)
            if not info:
                for v in quote_data.values():
                    if v.get("instrument_token") == ikey:
                        info = v
                        break

        ltp, chg, pct = 0.0, 0.0, 0.0
        if info:
            ltp = float(info.get("last_price", 0) or 0)
            prev = float((info.get("ohlc", {}) or {}).get("close", 0) or info.get("close_price", 0) or 0)
            chg = float(info.get("net_change", 0) or 0)
            if chg == 0 and ltp > 0 and prev > 0:
                chg = ltp - prev
            if prev > 0:
                pct = (chg / prev) * 100.0

        cell_text = f"{ltp:.2f}\n{chg:.2f} ({pct:.2f}%)"
        updates.append({"range": top_left_v, "values": [[cell_text]]})
        txt_color = green_txt if chg >= 0 else red_txt
        formats.append({"range": v_rng, "format": {"textFormat": {"bold": True, "foregroundColor": txt_color}}})

    target_sheet.batch_update(updates, value_input_option="USER_ENTERED")
    target_sheet.batch_format(formats)
def load_prev_store():
    vals = prev_data_sheet.get_all_values()
    store = {}
    if len(vals) <= 6:
        return store

    header_c7 = (vals[6][2] if len(vals[6]) > 2 else "").strip()

    if header_c7 == "date":
        for r in vals[7:]:
            if len(r) >= 21 and r[3] and r[4]:
                try:
                    key = f"{r[3]}_{float(r[4])}"
                    store[key] = {
                        "date": r[2],
                        "c_prev_vol": float(r[5] or 0), "c_prev_high": float(r[6] or 0),
                        "c_prev_low": float(r[7] or 0), "c_prev_close": float(r[8] or 0),
                        "p_prev_vol": float(r[9] or 0), "p_prev_high": float(r[10] or 0),
                        "p_prev_low": float(r[11] or 0), "p_prev_close": float(r[12] or 0),
                        "c_today_vol": float(r[13] or 0), "c_today_high": float(r[14] or 0),
                        "c_today_low": float(r[15] or 0), "c_today_last": float(r[16] or 0),
                        "p_today_vol": float(r[17] or 0), "p_today_high": float(r[18] or 0),
                        "p_today_low": float(r[19] or 0), "p_today_last": float(r[20] or 0),
                    }
                except ValueError:
                    continue
        return store
    return store

def save_prev_store(store):
    rows = [PREV_HEADERS]
    for key in sorted(store.keys()):
        exp, stk = key.split("_")
        d = store[key]
        rows.append([
            d["date"], exp, float(stk),
            d["c_prev_vol"], d["c_prev_high"], d["c_prev_low"], d["c_prev_close"],
            d["p_prev_vol"], d["p_prev_high"], d["p_prev_low"], d["p_prev_close"],
            d["c_today_vol"], d["c_today_high"], d["c_today_low"], d["c_today_last"],
            d["p_today_vol"], d["p_today_high"], d["p_today_low"], d["p_today_last"]
        ])
    prev_data_sheet.clear()
    prev_data_sheet.update(range_name="C7", values=rows, value_input_option="USER_ENTERED")
    prev_data_sheet.batch_format([
        {"range": "C7:U7", "format": {"backgroundColor": {"red": 0.92, "green": 0.92, "blue": 0.92}, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}}
    ])

def calculate_max_pain(df):
    if df.empty:
        return 0
    strikes = df['strike'].tolist()
    min_pain = float('inf')
    mp_strike = strikes[0]
    for test_s in strikes:
        call_pain = sum(max(0.0, test_s - s) * oi for s, oi in zip(df['strike'], df['call_oi']))
        put_pain = sum(max(0.0, s - test_s) * oi for s, oi in zip(df['strike'], df['put_oi']))
        total_pain = call_pain + put_pain
        if total_pain < min_pain:
            min_pain = total_pain
            mp_strike = test_s
    return int(mp_strike) if float(mp_strike).is_integer() else mp_strike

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
    backup_sheet.batch_format([
        {"range": "E1:E3", "format": {"textFormat": {"bold": True}, "horizontalAlignment": "RIGHT"}},
        {"range": "F1:G3", "format": {"textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": "A4:N4", "format": {"backgroundColor": {"red": 0.9, "green": 0.9, "blue": 0.9}, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}}
    ])

    total_rows = len(backup_sheet.col_values(1))
    if total_rows > 2700:
        backup_sheet.delete_rows(2701, total_rows)

def get_all_expiries(headers, ist_now):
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
                if c.get("expiry") and c.get("expiry") >= today_str and c.get("instrument_type") in ("CE", "PE")
            )))
            if not expiries:
                return None, []

            weekly_exp = expiries[0]
            month_map = {}
            for e in expiries:
                ym = e[:7]
                month_map[ym] = e

            monthly_list = [month_map[ym] for ym in sorted(month_map.keys())]
            return weekly_exp, monthly_list[:3]
    except Exception as e:
        print(f"Expiry fetch error: {e}")
    return None, []
def fetch_and_fill_block(target_sheet, headers, expiry_date, spot, net_change, ist_now, prev_store, offset=0, title_label="", freeze_rows=0):
    resp = requests.get(URL_CHAIN, params={"instrument_key": INSTRUMENT_KEY, "expiry_date": expiry_date}, headers=headers, timeout=15)
    if resp.status_code != 200:
        print(f"❌ HTTP {resp.status_code} for {expiry_date}")
        return None

    oc = resp.json().get("data", []) or []
    if not oc:
        return None

    oc_spot = 0
    for item in oc:
        if item.get('underlying_spot_price', 0):
            oc_spot = float(item.get('underlying_spot_price', 0))
            break
    final_spot = spot if spot > 0 else oc_spot

    oc_sorted = sorted(oc, key=lambda x: float(x.get('strike_price', 0)))
    if final_spot > 0 and oc_sorted:
        atm_idx = min(range(len(oc_sorted)), key=lambda i: abs(float(oc_sorted[i].get('strike_price', 0)) - final_spot))
        oc_filtered = oc_sorted[max(0, atm_idx - 10):min(len(oc_sorted), atm_idx + 11)]
    else:
        oc_filtered = oc_sorted

    today_str = ist_now.strftime("%Y-%m-%d")
    rows = []

    for item in oc_filtered:
        strike = float(item.get('strike_price', 0))
        cm = item.get('call_options', {}).get('market_data', {}) or {}
        cg = item.get('call_options', {}).get('option_greeks', {}) or {}
        pm = item.get('put_options', {}).get('market_data', {}) or {}
        pg = item.get('put_options', {}).get('option_greeks', {}) or {}

        c_vol = float(cm.get('volume', 0) or 0)
        c_oi = int(cm.get('oi', 0) or 0)
        c_prev_oi = int(cm.get('prev_oi', 0) or 0)
        c_oi_chg = c_oi - c_prev_oi
        c_ltp = float(cm.get('ltp', 0) or 0)
        c_api_close = float(cm.get('close_price', 0) or 0)

        p_vol = float(pm.get('volume', 0) or 0)
        p_oi = int(pm.get('oi', 0) or 0)
        p_prev_oi = int(pm.get('prev_oi', 0) or 0)
        p_oi_chg = p_oi - p_prev_oi
        p_ltp = float(pm.get('ltp', 0) or 0)
        p_api_close = float(pm.get('close_price', 0) or 0)

        key = f"{expiry_date}_{strike}"
        rec = prev_store.get(key)

        if not rec:
            rec = {
                "date": today_str,
                "c_prev_vol": 0, "c_prev_high": 0, "c_prev_low": 0, "c_prev_close": c_api_close,
                "p_prev_vol": 0, "p_prev_high": 0, "p_prev_low": 0, "p_prev_close": p_api_close,
                "c_today_vol": c_vol, "c_today_high": c_ltp, "c_today_low": c_ltp, "c_today_last": c_ltp,
                "p_today_vol": p_vol, "p_today_high": p_ltp, "p_today_low": p_ltp, "p_today_last": p_ltp,
            }
        else:
            if rec["date"] != today_str:
                rec["c_prev_vol"] = rec["c_today_vol"]
                rec["c_prev_high"] = rec["c_today_high"]
                rec["c_prev_low"] = rec["c_today_low"]
                rec["c_prev_close"] = c_api_close if c_api_close > 0 else rec["c_today_last"]

                rec["p_prev_vol"] = rec["p_today_vol"]
                rec["p_prev_high"] = rec["p_today_high"]
                rec["p_prev_low"] = rec["p_today_low"]
                rec["p_prev_close"] = p_api_close if p_api_close > 0 else rec["p_today_last"]

                rec["date"] = today_str
                rec["c_today_vol"] = c_vol
                rec["c_today_high"] = c_ltp
                rec["c_today_low"] = c_ltp
                rec["c_today_last"] = c_ltp

                rec["p_today_vol"] = p_vol
                rec["p_today_high"] = p_ltp
                rec["p_today_low"] = p_ltp
                rec["p_today_last"] = p_ltp
            else:
                rec["c_today_vol"] = max(rec["c_today_vol"], c_vol)
                if c_ltp > 0:
                    rec["c_today_high"] = max(rec["c_today_high"], c_ltp)
                    rec["c_today_low"] = c_ltp if rec["c_today_low"] == 0 else min(rec["c_today_low"], c_ltp)
                rec["c_today_last"] = c_ltp
                if c_api_close > 0 and rec["c_prev_close"] == 0:
                    rec["c_prev_close"] = c_api_close

                rec["p_today_vol"] = max(rec["p_today_vol"], p_vol)
                if p_ltp > 0:
                    rec["p_today_high"] = max(rec["p_today_high"], p_ltp)
                    rec["p_today_low"] = p_ltp if rec["p_today_low"] == 0 else min(rec["p_today_low"], p_ltp)
                rec["p_today_last"] = p_ltp
                if p_api_close > 0 and rec["p_prev_close"] == 0:
                    rec["p_prev_close"] = p_api_close

        prev_store[key] = rec

        rows.append([
            cg.get('delta', 0), c_vol, rec["c_prev_vol"], c_oi_chg, c_oi,
            rec["c_prev_low"], rec["c_today_low"], rec["c_prev_high"], rec["c_today_high"], c_ltp,
            strike,
            p_ltp, rec["p_today_high"], rec["p_prev_high"], rec["p_today_low"], rec["p_prev_low"],
            p_oi, p_oi_chg, rec["p_prev_vol"], pg.get('delta', 0)
        ])
    df = pd.DataFrame(rows, columns=COLUMNS).fillna(0).sort_values('strike').reset_index(drop=True)
    max_pain_val = calculate_max_pain(df)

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

    target_sheet.batch_clear([f"A{r1}:W{r28 + 3}"])

    now_str = ist_now.strftime("%I:%M:%S %p")
    change_str = f"{net_change:+.2f}"

    near_df = df.iloc[5:16] if len(df) >= 16 else df
    near_call_oi = int(near_df['call_oi'].sum())
    near_put_oi = int(near_df['put_oi'].sum())
    total_call_oi = int(df['call_oi'].sum())
    total_put_oi = int(df['put_oi'].sum())

    today_call_chg = int(near_df['call_oi_chg'].sum())
    today_put_chg = int(near_df['put_oi_chg'].sum())

    is_bullish = near_put_oi > near_call_oi
    sentiment_text = "PUT WRITING (BULLISH)" if is_bullish else "CALL WRITING (BEARISH)"
    pcr_val = round(near_put_oi / near_call_oi, 2) if near_call_oi > 0 else 0

    is_today_bullish = today_put_chg > today_call_chg
    today_trend_text = "TODAY BULLISH (PUT ADD)" if is_today_bullish else "TODAY BEARISH (CALL ADD)"

    try:
        target_sheet.merge_cells(f"L{r4}:N{r4}")
    except Exception:
        pass

    updates = [
        {"range": f"F{r1}", "values": [["Last Update:"]]},
        {"range": f"G{r1}", "values": [[now_str]]},
        {"range": f"C{r2}", "values": [[expiry_date]]},
        {"range": f"E{r2}", "values": [["Max Pain:"]]},
        {"range": f"F{r2}", "values": [[max_pain_val]]},
        {"range": f"C{r3}", "values": [[f"{float(final_spot):.2f}"]]},
        {"range": f"C{r4}", "values": [[change_str]]},
        {"range": f"F{r4}", "values": [["Call Writing:"]]},
        {"range": f"G{r4}", "values": [[f"=SUM(G{r13}:G{r23})"]]},
        {"range": f"L{r4}", "values": [[f'=IF(S{r4}>G{r4}, "PUT WRITING (BULLISH)", "CALL WRITING (BEARISH)")']]},
        {"range": f"S{r4}", "values": [[f"=SUM(S{r13}:S{r23})"]]},
        {"range": f"T{r4}", "values": [["Put Writing:"]]},
        {"range": f"M{r5}", "values": [["PCR"]]},
        {"range": f"O{r5}", "values": [[f"=IFERROR(ROUND(S{r4}/G{r4}, 2), 0)"]]},
        {"range": f"Q{r5}", "values": [["Today OI Chg:"]]},
        {"range": f"R{r5}", "values": [[f"{today_call_chg:+}"]]},
        {"range": f"S{r5}", "values": [[f"{today_put_chg:+}"]]},
        {"range": f"T{r5}", "values": [[today_trend_text]]},
        {"range": f"D{r6}", "values": [[f"=SUM(D{r8}:D{r28})"]]},
        {"range": f"G{r6}", "values": [[f"=SUM(G{r8}:G{r28})"]]},
        {"range": f"M{r6}", "values": [["TOTAL OI"]]},
        {"range": f"S{r6}", "values": [[f"=SUM(S{r8}:S{r28})"]]},
        {"range": f"C{r7}", "values": [COLUMNS] + df.values.tolist()}
    ]
    if title_label:
        updates.append({"range": f"C{r1}", "values": [[title_label]]})

    target_sheet.batch_update(updates, value_input_option="USER_ENTERED")

    red_bg = {"red": 0.96, "green": 0.80, "blue": 0.80}
    green_bg = {"red": 0.72, "green": 0.88, "blue": 0.80}
    dark_red_bg = {"red": 0.90, "green": 0.45, "blue": 0.45}
    dark_green_bg = {"red": 0.40, "green": 0.80, "blue": 0.55}
    bright_green_bg = {"red": 0.55, "green": 0.95, "blue": 0.65}
    mp_bg = {"red": 1.0, "green": 0.88, "blue": 0.65}

    banner_bg = green_bg if is_bullish else red_bg
    today_bg = green_bg if is_today_bullish else red_bg

    formats = [
        {"range": f"A{r1}:V{r28 + 3}", "format": {"backgroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0}, "textFormat": {"bold": False}}},
        {"range": f"E{r2}", "format": {"textFormat": {"bold": True}, "horizontalAlignment": "RIGHT"}},
        {"range": f"F{r2}", "format": {"backgroundColor": mp_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": f"C{r3}", "format": {"backgroundColor": red_bg, "textFormat": {"bold": True}}},
        {"range": f"C{r4}", "format": {"backgroundColor": green_bg if net_change >= 0 else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": f"G{r4}", "format": {"backgroundColor": red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": f"S{r4}", "format": {"backgroundColor": green_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": f"L{r4}:N{r4}", "format": {"backgroundColor": banner_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": f"D{r6}", "format": {"backgroundColor": red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": f"Q{r5}", "format": {"textFormat": {"bold": True}}},
        {"range": f"R{r5}", "format": {"backgroundColor": red_bg if today_call_chg >= 0 else green_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": f"S{r5}", "format": {"backgroundColor": green_bg if today_put_chg >= 0 else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": f"T{r5}", "format": {"backgroundColor": today_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": f"C{r7}:V{r7}", "format": {"backgroundColor": {"red": 0.92, "green": 0.92, "blue": 0.92}, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}}
    ]
    if title_label:
        formats.append({"range": f"C{r1}", "format": {"backgroundColor": {"red": 0.85, "green": 0.92, "blue": 1.0}, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}})

    if final_spot > 0 and not df.empty:
        df['strike'] = pd.to_numeric(df['strike'], errors='coerce')
        atm_row_num = r8 + int((df['strike'] - float(final_spot)).abs().idxmin())
        formats.append({"range": f"C{atm_row_num}:V{atm_row_num}", "format": {"backgroundColor": {"red": 1.0, "green": 0.95, "blue": 0.4}, "textFormat": {"bold": True}}})

    if not df.empty:
        max_c_idx = int(df['call_oi'].idxmax())
        max_p_idx = int(df['put_oi'].idxmax())
        formats.append({"range": f"G{r8 + max_c_idx}", "format": {"backgroundColor": dark_red_bg, "textFormat": {"bold": True}}})
        formats.append({"range": f"S{r8 + max_p_idx}", "format": {"backgroundColor": dark_green_bg, "textFormat": {"bold": True}}})

        for idx, row in df.iterrows():
            curr_r = r8 + idx
            if row['call_oi_chg'] < 0:
                formats.append({"range": f"F{curr_r}", "format": {"backgroundColor": green_bg, "textFormat": {"bold": True}}})
            elif row['call_oi_chg'] > 0:
                formats.append({"range": f"F{curr_r}", "format": {"backgroundColor": red_bg}})

            if row['put_oi_chg'] > 0:
                formats.append({"range": f"T{curr_r}", "format": {"backgroundColor": green_bg, "textFormat": {"bold": True}}})
            elif row['put_oi_chg'] < 0:
                formats.append({"range": f"T{curr_r}", "format": {"backgroundColor": red_bg}})

            if row['call_p.high'] > 0 and row['call_ltp'] > row['call_p.high']:
                formats.append({"range": f"L{curr_r}", "format": {"backgroundColor": bright_green_bg, "textFormat": {"bold": True}}})

            if row['call_vol P.day'] > 0 and row['call_vol Today'] > row['call_vol P.day']:
                formats.append({"range": f"D{curr_r}", "format": {"backgroundColor": bright_green_bg, "textFormat": {"bold": True}}})

            if row['put_prevhigh'] > 0 and row['put_ltp'] > row['put_prevhigh']:
                formats.append({"range": f"N{curr_r}", "format": {"backgroundColor": bright_green_bg, "textFormat": {"bold": True}}})

    target_sheet.batch_format(formats)

    if freeze_rows > 0:
        try:
            target_sheet.freeze(rows=freeze_rows)
        except Exception as e:
            print(f"Freeze note: {e}")

    return {
        "final_spot": final_spot, "change_str": change_str,
        "near_call_oi": near_call_oi, "near_put_oi": near_put_oi,
        "sentiment_text": sentiment_text, "pcr_val": pcr_val,
        "total_call_oi": total_call_oi, "total_put_oi": total_put_oi,
        "today_call_chg": today_call_chg, "today_put_chg": today_put_chg,
        "today_trend_text": today_trend_text, "banner_bg": banner_bg, "today_bg": today_bg
    }
def run_once():
    print("🚀 Script started...")
    force_run = os.environ.get("FORCE_RUN", "false").lower() == "true" or os.environ.get("INPUT_FORCE_RUN", "false").lower() == "true"
    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    mins = ist_now.hour * 60 + ist_now.minute
    if not force_run and (ist_now.weekday() >= 5 or mins < 540 or mins > 950):
        print("⏸️ Market closed. Skipping update.")
        return

    token = ACCESS_TOKEN
    if not token:
        print("❌ Config B1 માં access_token નથી.")
        return

    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}

    weekly_exp, monthly_list = get_all_expiries(headers, ist_now)
    if not weekly_exp:
        print("❌ Expiry date મળી નથી (નવો Access Token Config B1 માં નાખો).")
        return

    # 1. ઉપરની 2 રોમાં બધા Indices / Sector Ticker અપડેટ કરો
    update_top_indices_ticker(sheet, headers, ist_now)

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

    prev_store = load_prev_store()

    # 2. Weekly Sheet Update (Row 4 થી શરૂ થશે: offset=3, freeze_rows=10)
    w_res = fetch_and_fill_block(sheet, headers, weekly_exp, spot, net_change, ist_now, prev_store, offset=3, freeze_rows=10)
    if not w_res:
        return

    # 3. Current Monthly Sheet Update
    if len(monthly_list) >= 1:
        fetch_and_fill_block(monthly_sheet, headers, monthly_list[0], spot, net_change, ist_now, prev_store, offset=0, title_label="CURRENT MONTHLY", freeze_rows=7)

    # 4. Next Month & 2nd Next Month
    if len(monthly_list) >= 2:
        m1_name = dt.datetime.strptime(monthly_list[1], "%Y-%m-%d").strftime("%b").upper() + " EXPIRY"
        fetch_and_fill_block(next_monthly_sheet, headers, monthly_list[1], spot, net_change, ist_now, prev_store, offset=0, title_label=m1_name, freeze_rows=0)
    if len(monthly_list) >= 3:
        m2_name = dt.datetime.strptime(monthly_list[2], "%Y-%m-%d").strftime("%b").upper() + " EXPIRY"
        fetch_and_fill_block(next_monthly_sheet, headers, monthly_list[2], spot, net_change, ist_now, prev_store, offset=30, title_label=m2_name, freeze_rows=0)

    save_prev_store(prev_store)
    # 5. Backup History Update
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

    backup_sheet.batch_format([
        {"range": "A5:N5", "format": {"backgroundColor": white_bg, "textFormat": {"bold": False}, "horizontalAlignment": "CENTER"}},
        {"range": "E5", "format": {"backgroundColor": green_bg if net_change >= 0 else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": "F5", "format": {"backgroundColor": red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": "G5", "format": {"backgroundColor": green_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": "H5", "format": {"backgroundColor": w_res["banner_bg"], "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": "L5", "format": {"backgroundColor": red_bg if w_res["today_call_chg"] >= 0 else green_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": "M5", "format": {"backgroundColor": green_bg if w_res["today_put_chg"] >= 0 else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
        {"range": "N5", "format": {"backgroundColor": w_res["today_bg"], "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}}
    ])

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

        backup_sheet.batch_format([
            {"range": "F1", "format": {"backgroundColor": red_bg if f1_val >= 0 else green_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
            {"range": "G1", "format": {"backgroundColor": green_bg if g1_val >= 0 else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
            {"range": "H1", "format": {"backgroundColor": green_bg if "BULLISH" in h1_val else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}}
        ])
    except Exception as e:
        print(f"Color format note: {e}")

    print(f"✅ All 4 Expiries & Top Ticker Updated @ {now_str} | Weekly={weekly_exp} | Monthlies={monthly_list}")

if __name__ == "__main__":
    run_once()
