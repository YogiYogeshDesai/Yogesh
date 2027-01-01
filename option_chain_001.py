import os
import time
import json
import gzip
import requests
import pandas as pd
import gspread
from oauth2client.service_account import ServiceAccountCredentials
import datetime as dt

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

token_spreadsheet = client.open_by_key(TOKEN_SHEET_ID)
token_tab = token_spreadsheet.worksheet(TOKEN_TAB_NAME)
ACCESS_TOKEN = token_tab.acell(TOKEN_CELL).value.strip()

def get_or_create_tab(tab_title, rows="60", cols="22"):
    try:
        return spreadsheet.worksheet(tab_title)
    except gspread.exceptions.WorksheetNotFound:
        return spreadsheet.add_worksheet(title=tab_title, rows=rows, cols=cols)

sheet = get_or_create_tab(TAB_NAME, rows="60", cols="22")
monthly_sheet = get_or_create_tab(MONTHLY_TAB_NAME, rows="60", cols="22")
next_monthly_sheet = get_or_create_tab(NEXT_MONTHLY_TAB, rows="100", cols="22")
backup_sheet = get_or_create_tab(BACKUP_TAB_NAME, rows="5000", cols="15")
prev_data_sheet = get_or_create_tab(PREV_DATA_TAB_NAME, rows="200", cols="25")

COLUMNS = [
    'Call Delta', 'Call Vol', 'Prev Vol', 'Call OI Chg', 'Call OI',
    'Call P.Low', 'Call Low', 'Call P.High', 'Call High', 'Call LTP',
    'STRIKE',
    'Put LTP', 'Put High', 'Put P.High', 'Put Low', 'Put P.Low',
    'Put OI', 'Put OI Chg', 'Put Prev Vol', 'Put Delta'
]

PREV_HEADERS = [
    "date", "expiry", "strike",
    "c_prev_vol", "c_prev_high", "c_prev_low", "c_prev_close",
    "p_prev_vol", "p_prev_high", "p_prev_low", "p_prev_close",
    "c_today_vol", "c_today_high", "c_today_low", "c_today_last",
    "p_today_vol", "p_today_high", "p_today_low", "p_today_last"
]

CACHED_NIFTY_FUT_KEY = None

def get_nifty_future_key(headers, ist_now):
    global CACHED_NIFTY_FUT_KEY
    if CACHED_NIFTY_FUT_KEY:
        return CACHED_NIFTY_FUT_KEY
    try:
        u1 = "https:" + "//assets." + "upstox." + "com"
        inst_url = u1 + "/market-quote/instruments/exchange/NSE.json.gz"
        r = requests.get(inst_url, timeout=15)
        if r.status_code == 200:
            raw_json = gzip.decompress(r.content).decode("utf-8")
            data = json.loads(raw_json)
            t0 = ist_now.replace(hour=0, minute=0, second=0, microsecond=0)
            today_ms = int(t0.timestamp() * 1000)
            futs = [
                d for d in data
                if d.get("segment") == "NSE_FO"
                and d.get("instrument_type") == "FUT"
                and d.get("name") == "NIFTY"
                and int(d.get("expiry", 0) or 0) >= today_ms
            ]
            if futs:
                futs.sort(key=lambda x: int(x.get("expiry", 0)))
                CACHED_NIFTY_FUT_KEY = futs[0].get("instrument_key")
                return CACHED_NIFTY_FUT_KEY
    except Exception as e:
        print(f"Future key note: {e}")
    return None

def get_nifty_future_atp(headers, ist_now):
    fut_key = get_nifty_future_key(headers, ist_now)
    if not fut_key:
        return 0.0, 0.0
    try:
        r = requests.get(
            URL_QUOTE,
            params={"instrument_key": fut_key},
            headers=headers,
            timeout=10
        )
        if r.status_code == 200:
            q_data = r.json().get("data", {}) or {}
            c_key = fut_key.replace("|", ":")
            info = q_data.get(c_key) or q_data.get(fut_key)
            if not info and q_data:
                info = next(iter(q_data.values()))
            if info:
                fut_ltp = float(info.get("last_price", 0) or 0)
                fut_atp = float(info.get("average_price", 0) or 0)
                if fut_atp == 0:
                    ohlc = info.get("ohlc", {}) or {}
                    fut_atp = float(ohlc.get("close", 0) or fut_ltp)
                return fut_ltp, fut_atp
    except Exception as e:
        print(f"Future ATP note: {e}")
    return 0.0, 0.0

def fetch_prev_day_ohlcv(instrument_key, headers, ist_now):
    if not instrument_key:
        return 0, 0.0, 0.0, 0.0
    try:
        to_date = (ist_now - dt.timedelta(days=1)).strftime("%Y-%m-%d")
        from_date = (ist_now - dt.timedelta(days=10)).strftime("%Y-%m-%d")
        enc_key = requests.utils.quote(instrument_key, safe="")
        url = f"{BASE_UPSTOX}/historical-candle/{enc_key}/day/{to_date}/{from_date}"
        resp = requests.get(url, headers=headers, timeout=8)
        if resp.status_code == 200:
            candles = resp.json().get("data", {}).get("candles", []) or []
            if candles:
                last_c = candles[0]
                p_high = float(last_c[2] or 0)
                p_low = float(last_c[3] or 0)
                p_close = float(last_c[4] or 0)
                p_vol = int(last_c[5] or 0)
                return p_vol, p_high, p_low, p_close
    except Exception:
        pass
    return 0, 0.0, 0.0, 0.0


def update_top_indices_ticker(target_sheet, headers, ist_now):
    fut_key = get_nifty_future_key(headers, ist_now)

    fixed_items = [
        ("NIFTY", "NSE_INDEX|Nifty 50"),
        ("NIFTY FUT", fut_key),
        ("NIFTY BANK", "NSE_INDEX|Nifty Bank"),
    ]

    sector_items = [
        ("NIFTY IT", "NSE_INDEX|Nifty IT"),
        ("REALTY", "NSE_INDEX|Nifty Realty"),
        ("INFRA", "NSE_INDEX|Nifty Infra"),
        ("ENERGY", "NSE_INDEX|Nifty Energy"),
        ("FIN SERV", "NSE_INDEX|Nifty Fin Service"),
        ("PSU BANK", "NSE_INDEX|Nifty PSU Bank"),
        ("PSE", "NSE_INDEX|Nifty PSE"),
        ("FMCG", "NSE_INDEX|Nifty FMCG"),
        ("AUTO", "NSE_INDEX|Nifty Auto"),
        ("PHARMA", "NSE_INDEX|Nifty Pharma"),
        ("METAL", "NSE_INDEX|Nifty Metal"),
        ("MEDIA", "NSE_INDEX|Nifty Media"),
    ]

    all_items = fixed_items + sector_items
    valid_keys = [k for _, k in all_items if k]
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

    def parse_quote(label, ikey):
        info = None
        if ikey:
            c_key = ikey.replace("|", ":")
            info = quote_data.get(c_key) or quote_data.get(ikey)
            if not info:
                for v in quote_data.values():
                    if v.get("instrument_token") == ikey:
                        info = v
                        break
        ltp, chg, pct = 0.0, 0.0, 0.0
        if info:
            ltp = float(info.get("last_price", 0) or 0)
            ohlc = info.get("ohlc", {}) or {}
            prev = float(ohlc.get("close", 0) or info.get("close_price", 0) or 0)
            chg = float(info.get("net_change", 0) or 0)
            if chg == 0 and ltp > 0 and prev > 0:
                chg = ltp - prev
            if prev > 0:
                pct = (chg / prev) * 100.0
        return {"label": label, "ltp": ltp, "chg": chg, "pct": pct}

    fixed_parsed = [parse_quote(lbl, ik) for lbl, ik in fixed_items]
    sector_parsed = [parse_quote(lbl, ik) for lbl, ik in sector_items]
    sector_parsed.sort(key=lambda x: x["pct"], reverse=True)

    final_list = fixed_parsed + sector_parsed

    slots = [
        ("A1:B1", "A2:B2"),
        ("C1:D1", "C2:D2"),
        ("E1:F1", "E2:F2"),
        ("G1:H1", "G2:H2"),
        ("I1:J1", "I2:J2"),
        ("K1", "K2"),
        ("L1", "L2"),
        ("M1", "M2"),
        ("N1", "N2"),
        ("O1", "O2"),
        ("P1", "P2"),
        ("Q1", "Q2"),
        ("R1", "R2"),
        ("S1", "S2"),
        ("T1", "T2"),
    ]

    green_txt = {"red": 0.04, "green": 0.52, "blue": 0.16}
    red_txt = {"red": 0.80, "green": 0.08, "blue": 0.08}
    updates = []
    formats = [
        {"range": "A1:T2", "format": {"textFormat": {"fontSize": 8}}}
    ]

    for idx, (h_rng, v_rng) in enumerate(slots):
        item = final_list[idx]
        top_left_h = h_rng.split(":")[0]
        top_left_v = v_rng.split(":")[0]
        updates.append({"range": top_left_h, "values": [[item["label"]]]})

        cell_text = f"{item['ltp']:,.2f}\n{item['chg']:+.2f} ({item['pct']:+.2f}%)"
        updates.append({"range": top_left_v, "values": [[cell_text]]})
        txt_color = green_txt if item["chg"] >= 0 else red_txt
        formats.append({
            "range": v_rng,
            "format": {"textFormat": {"bold": True, "fontSize": 8, "foregroundColor": txt_color}}
        })

    target_sheet.batch_update(updates, value_input_option="USER_ENTERED")
    target_sheet.batch_format(formats)


def apply_pc_screen_layout(target_sheet, has_top_ticker=True):
    return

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
                        "c_prev_vol": float(r[5] or 0),
                        "c_prev_high": float(r[6] or 0),
                        "c_prev_low": float(r[7] or 0),
                        "c_prev_close": float(r[8] or 0),
                        "p_prev_vol": float(r[9] or 0),
                        "p_prev_high": float(r[10] or 0),
                        "p_prev_low": float(r[11] or 0),
                        "p_prev_close": float(r[12] or 0),
                        "c_today_vol": float(r[13] or 0),
                        "c_today_high": float(r[14] or 0),
                        "c_today_low": float(r[15] or 0),
                        "c_today_last": float(r[16] or 0),
                        "p_today_vol": float(r[17] or 0),
                        "p_today_high": float(r[18] or 0),
                        "p_today_low": float(r[19] or 0),
                        "p_today_last": float(r[20] or 0),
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
        {
            "range": "C7:U7",
            "format": {
                "backgroundColor": {"red": 0.92, "green": 0.92, "blue": 0.92},
                "textFormat": {"bold": True},
                "horizontalAlignment": "CENTER"
            }
        }
    ])

def calculate_max_pain(df):
    if df.empty:
        return 0
    strikes = df['STRIKE'].tolist()
    min_pain = float('inf')
    mp_strike = strikes[0]
    for test_s in strikes:
        c_pain = sum(max(0.0, test_s - s) * oi for s, oi in zip(df['STRIKE'], df['Call OI']))
        p_pain = sum(max(0.0, s - test_s) * oi for s, oi in zip(df['STRIKE'], df['Put OI']))
        total_pain = c_pain + p_pain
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
def get_5m_oi_change():
    try:
        vals = backup_sheet.get("F5:G10")
        if len(vals) >= 6 and len(vals[0]) >= 2 and len(vals[5]) >= 2:
            c_now = int(float(str(vals[0][0]).replace(",", "").strip() or 0))
            p_now = int(float(str(vals[0][1]).replace(",", "").strip() or 0))
            c_5m = int(float(str(vals[5][0]).replace(",", "").strip() or 0))
            p_5m = int(float(str(vals[5][1]).replace(",", "").strip() or 0))
            return (c_now - c_5m), (p_now - p_5m)
    except Exception:
        pass
    return 0, 0
def update_nifty_d_w_m_levels(target_sheet, headers, ist_now):
    try:
        to_date = (ist_now - dt.timedelta(days=1)).strftime("%Y-%m-%d")
        from_date = (ist_now - dt.timedelta(days=75)).strftime("%Y-%m-%d")
        enc_key = requests.utils.quote(INSTRUMENT_KEY, safe="")
        url = f"{BASE_UPSTOX}/historical-candle/{enc_key}/day/{to_date}/{from_date}"
        resp = requests.get(url, headers=headers, timeout=10)
        if resp.status_code != 200:
            return

        candles = resp.json().get("data", {}).get("candles", []) or []
        if not candles:
            return

        # 1. Previous Trading Day High & Low
        prev_day_high = round(float(candles[0][2] or 0), 2)
        prev_day_low = round(float(candles[0][3] or 0), 2)

        # 2. Previous Calendar Week High & Low
        curr_monday = (ist_now - dt.timedelta(days=ist_now.weekday())).date()
        prev_monday = curr_monday - dt.timedelta(days=7)
        prev_sunday = curr_monday - dt.timedelta(days=1)

        w_highs, w_lows = [], []
        # 3. Previous Calendar Month High & Low
        first_of_curr_month = ist_now.date().replace(day=1)
        last_of_prev_month = first_of_curr_month - dt.timedelta(days=1)
        prev_ym = last_of_prev_month.strftime("%Y-%m")

        m_highs, m_lows = [], []

        for c in candles:
            c_date_str = str(c[0])[:10]
            c_date = dt.datetime.strptime(c_date_str, "%Y-%m-%d").date()
            h_val = float(c[2] or 0)
            l_val = float(c[3] or 0)

            if prev_monday <= c_date <= prev_sunday:
                if h_val > 0:
                    w_highs.append(h_val)
                if l_val > 0:
                    w_lows.append(l_val)

            if c_date_str.startswith(prev_ym):
                if h_val > 0:
                    m_highs.append(h_val)
                if l_val > 0:
                    m_lows.append(l_val)

        prev_week_high = round(max(w_highs), 2) if w_highs else 0.0
        prev_week_low = round(min(w_lows), 2) if w_lows else 0.0
        prev_month_high = round(max(m_highs), 2) if m_highs else 0.0
        prev_month_low = round(min(m_lows), 2) if m_lows else 0.0

        level_headers = [
            "prevDay_High", "prevDay_Low",
            "prevWeek_High", "prevWeek_Low",
            "prevMonth_High", "prevMonth_Low"
        ]
        level_vals = [
            prev_day_high, prev_day_low,
            prev_week_high, prev_week_low,
            prev_month_high, prev_month_low
        ]

        target_sheet.batch_update([
            {"range": "A33:F33", "values": [level_headers]},
            {"range": "A34:F34", "values": [level_vals]}
        ], value_input_option="USER_ENTERED")

        target_sheet.batch_format([
            {
                "range": "A33:F33",
                "format": {
                    "backgroundColor": {"red": 0.12, "green": 0.16, "blue": 0.23},
                    "textFormat": {"bold": True, "fontSize": 8, "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0}},
                    "horizontalAlignment": "CENTER"
                }
            },
            {
                "range": "A34:F34",
                "format": {
                    "backgroundColor": {"red": 0.96, "green": 0.98, "blue": 1.0},
                    "textFormat": {"bold": True, "fontSize": 9},
                    "horizontalAlignment": "CENTER",
                    "numberFormat": {"type": "NUMBER", "pattern": "#,##0.00"}
                }
            }
        ])
    except Exception as e:
        print(f"D/W/M levels note: {e}")
def get_nifty_prev_levels(access_token):
    inst_key = "NSE_INDEX%7CNifty%2050"
    to_date = dt.datetime.now().strftime("%Y-%m-%d")
    from_date = (dt.datetime.now() - dt.timedelta(days=160)).strftime("%Y-%m-%d")
    
    url = "https:" + "//api." + "upstox." + f"com/v2/historical-candle/{inst_key}/day/{to_date}/{from_date}"
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}"
    }
    
    resp = requests.get(url, headers=headers).json()
    candles = resp.get("data", {}).get("candles", [])
    if not candles:
        return []

    today_str = dt.datetime.now().strftime("%Y-%m-%d")
    past_candles = [c for c in candles if not c[0].startswith(today_str)]
    if not past_candles:
        return []

    # 1. છેલ્લા 4 ટ્રેડિંગ દિવસ (Day Name, High, Low)
    days_list = []
    for c in past_candles[:4]:
        c_dt = dt.datetime.strptime(c[0][:10], "%Y-%m-%d")
        day_name = c_dt.strftime("%a")
        days_list.append((day_name, c[2], c[3]))
    while len(days_list) < 4:
        days_list.append(("", "", ""))

    # 2. છેલ્લા 4 અઠવાડિયા (High, Low) - ચાલુ અઠવાડિયું છોડીને
    curr_dt = dt.datetime.now()
    curr_yw = curr_dt.isocalendar()[:2]
    weeks_map = {}
    for c in past_candles:
        c_dt = dt.datetime.strptime(c[0][:10], "%Y-%m-%d")
        yw = c_dt.isocalendar()[:2]
        if yw != curr_yw:
            if yw not in weeks_map:
                weeks_map[yw] = {"high": c[2], "low": c[3]}
            else:
                weeks_map[yw]["high"] = max(weeks_map[yw]["high"], c[2])
                weeks_map[yw]["low"] = min(weeks_map[yw]["low"], c[3])

    sorted_weeks = sorted(weeks_map.keys(), reverse=True)[:4]
    weeks_list = [(weeks_map[yw]["high"], weeks_map[yw]["low"]) for yw in sorted_weeks]
    while len(weeks_list) < 4:
        weeks_list.append(("", ""))

    # 3. છેલ્લા 4 મહિના (High, Low) - ચાલુ મહિનો છોડીને
    curr_ym = (curr_dt.year, curr_dt.month)
    months_map = {}
    for c in past_candles:
        c_dt = dt.datetime.strptime(c[0][:10], "%Y-%m-%d")
        ym = (c_dt.year, c_dt.month)
        if ym != curr_ym:
            if ym not in months_map:
                months_map[ym] = {"high": c[2], "low": c[3]}
            else:
                months_map[ym]["high"] = max(months_map[ym]["high"], c[2])
                months_map[ym]["low"] = min(months_map[ym]["low"], c[3])

    sorted_months = sorted(months_map.keys(), reverse=True)[:4]
    months_list = [(months_map[ym]["high"], months_map[ym]["low"]) for ym in sorted_months]
    while len(months_list) < 4:
        months_list.append(("", ""))

    # 4. A33:G37 માટેનું ટેબલ તૈયાર કરવું
    rows = [
        ["", "prevAllDay_High", "prevAllDay_Low", "pWeek_High", "p.Week_Low", "p.Month_High", "p.Month_Low"]
    ]
    for i in range(4):
        rows.append([
            days_list[i][0],
            days_list[i][1],
            days_list[i][2],
            weeks_list[i][0],
            weeks_list[i][1],
            months_list[i][0],
            months_list[i][1]
        ])
    return rows


def fetch_and_fill_block(
    target_sheet, headers, expiry_date, spot, net_change,
    ist_now, prev_store, offset=0, title_label="",
    freeze_rows=0, spot_high=0.0, spot_low=0.0, prev_levels=None
):

    resp = requests.get(
        URL_CHAIN,
        params={"instrument_key": INSTRUMENT_KEY, "expiry_date": expiry_date},
        headers=headers,
        timeout=15
    )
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
        atm_idx = min(
            range(len(oc_sorted)),
            key=lambda i: abs(float(oc_sorted[i].get('strike_price', 0)) - final_spot)
        )
        oc_filtered = oc_sorted[max(0, atm_idx - 10):min(len(oc_sorted), atm_idx + 11)]
    else:
        oc_filtered = oc_sorted

    today_str = ist_now.strftime("%Y-%m-%d")

    inst_keys = []
    for item in oc_filtered:
        ck = item.get('call_options', {}).get('instrument_key', "")
        pk = item.get('put_options', {}).get('instrument_key', "")
        if ck:
            inst_keys.append(ck)
        if pk:
            inst_keys.append(pk)

    live_ohlc = {}
    if inst_keys:
        try:
            qr = requests.get(
                URL_QUOTE,
                params={"instrument_key": ",".join(inst_keys)},
                headers=headers,
                timeout=12
            )
            if qr.status_code == 200:
                live_ohlc = qr.json().get("data", {}) or {}
        except Exception as e:
            print(f"Option OHLC note: {e}")

    def get_true_hl(ikey, fallback_ltp):
        if not ikey:
            return fallback_ltp, fallback_ltp
        info = live_ohlc.get(ikey.replace("|", ":")) or live_ohlc.get(ikey)
        if not info:
            for v in live_ohlc.values():
                if v.get("instrument_token") == ikey:
                    info = v
                    break
        if info:
            ohlc = info.get("ohlc", {}) or {}
            h = float(ohlc.get("high", 0) or fallback_ltp)
            l = float(ohlc.get("low", 0) or fallback_ltp)
            return (h if h > 0 else fallback_ltp), (l if l > 0 else fallback_ltp)
        return fallback_ltp, fallback_ltp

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

        c_inst_key = item.get('call_options', {}).get('instrument_key', "")
        p_inst_key = item.get('put_options', {}).get('instrument_key', "")

        c_true_h, c_true_l = get_true_hl(c_inst_key, c_ltp)
        p_true_h, p_true_l = get_true_hl(p_inst_key, p_ltp)

        if not rec:
            c_pv, c_ph, c_pl, c_pc = fetch_prev_day_ohlcv(c_inst_key, headers, ist_now)
            p_pv, p_ph, p_pl, p_pc = fetch_prev_day_ohlcv(p_inst_key, headers, ist_now)
            rec = {
                "date": today_str,
                "c_prev_vol": c_pv, "c_prev_high": c_ph, "c_prev_low": c_pl,
                "c_prev_close": c_pc if c_pc > 0 else c_api_close,
                "p_prev_vol": p_pv, "p_prev_high": p_ph, "p_prev_low": p_pl,
                "p_prev_close": p_pc if p_pc > 0 else p_api_close,
                "c_today_vol": c_vol, "c_today_high": c_true_h, "c_today_low": c_true_l, "c_today_last": c_ltp,
                "p_today_vol": p_vol, "p_today_high": p_true_h, "p_today_low": p_true_l, "p_today_last": p_ltp,
            }
        else:
            if rec["date"] != today_str:
                rec["c_prev_vol"] = rec["c_today_vol"]
                rec["c_prev_high"] = rec["c_today_high"]
                rec["c_prev_low"] = rec["c_today_low"]
                rec["c_prev_close"] = rec["c_today_last"] if rec["c_today_last"] > 0 else c_api_close

                rec["p_prev_vol"] = rec["p_today_vol"]
                rec["p_prev_high"] = rec["p_today_high"]
                rec["p_prev_low"] = rec["p_today_low"]
                rec["p_prev_close"] = rec["p_today_last"] if rec["p_today_last"] > 0 else p_api_close

                rec["date"] = today_str
                rec["c_today_vol"] = c_vol
                rec["c_today_high"] = c_true_h
                rec["c_today_low"] = c_true_l
                rec["c_today_last"] = c_ltp

                rec["p_today_vol"] = p_vol
                rec["p_today_high"] = p_true_h
                rec["p_today_low"] = p_true_l
                rec["p_today_last"] = p_ltp
            else:
                if rec["c_prev_vol"] == 0 and c_inst_key:
                    c_pv, c_ph, c_pl, c_pc = fetch_prev_day_ohlcv(c_inst_key, headers, ist_now)
                    if c_pv > 0:
                        rec["c_prev_vol"], rec["c_prev_high"], rec["c_prev_low"] = c_pv, c_ph, c_pl
                        if c_pc > 0:
                            rec["c_prev_close"] = c_pc
                if rec["p_prev_vol"] == 0 and p_inst_key:
                    p_pv, p_ph, p_pl, p_pc = fetch_prev_day_ohlcv(p_inst_key, headers, ist_now)
                    if p_pv > 0:
                        rec["p_prev_vol"], rec["p_prev_high"], rec["p_prev_low"] = p_pv, p_ph, p_pl
                        if p_pc > 0:
                            rec["p_prev_close"] = p_pc

                rec["c_today_vol"] = max(rec["c_today_vol"], c_vol)
                rec["c_today_high"] = max(rec["c_today_high"], c_true_h)
                if c_true_l > 0:
                    rec["c_today_low"] = c_true_l if rec["c_today_low"] == 0 else min(rec["c_today_low"], c_true_l)
                rec["c_today_last"] = c_ltp

                rec["p_today_vol"] = max(rec["p_today_vol"], p_vol)
                rec["p_today_high"] = max(rec["p_today_high"], p_true_h)
                if p_true_l > 0:
                    rec["p_today_low"] = p_true_l if rec["p_today_low"] == 0 else min(rec["p_today_low"], p_true_l)
                rec["p_today_last"] = p_ltp

        prev_store[key] = rec


        c_low_val = round(float(rec["c_today_low"]), 2)
        c_plow_val = round(float(rec["c_prev_low"]), 2)
        if c_plow_val > 0 and 0 < c_low_val < c_plow_val:
            c_low_val = -c_low_val

        c_high_val = round(float(rec["c_today_high"]), 2)
        c_phigh_val = round(float(rec["c_prev_high"]), 2)
        if c_phigh_val > 0 and 0 < c_high_val < c_phigh_val:
            c_high_val = -c_high_val

        c_ltp_val = round(c_ltp, 2)
        c_pclose_val = round(float(rec["c_prev_close"]), 2)
        if c_pclose_val > 0 and 0 < c_ltp_val < c_pclose_val:
            c_ltp_val = -c_ltp_val

        p_low_val = round(float(rec["p_today_low"]), 2)
        p_plow_val = round(float(rec["p_prev_low"]), 2)
        if p_plow_val > 0 and 0 < p_low_val < p_plow_val:
            p_low_val = -p_low_val

        p_high_val = round(float(rec["p_today_high"]), 2)
        p_phigh_val = round(float(rec["p_prev_high"]), 2)
        if p_phigh_val > 0 and 0 < p_high_val < p_phigh_val:
            p_high_val = -p_high_val

        p_ltp_val = round(p_ltp, 2)
        p_pclose_val = round(float(rec["p_prev_close"]), 2)
        if p_pclose_val > 0 and 0 < p_ltp_val < p_pclose_val:
            p_ltp_val = -p_ltp_val

        rows.append([
            round(float(cg.get('delta', 0) or 0), 2), int(c_vol), int(rec["c_prev_vol"]), int(c_oi_chg), int(c_oi),
            c_plow_val, c_low_val, c_phigh_val, c_high_val, c_ltp_val,
            int(strike) if strike.is_integer() else strike,
            p_ltp_val, p_high_val, p_phigh_val, p_low_val, p_plow_val,
            int(p_oi), int(p_oi_chg), int(rec["p_prev_vol"]), round(float(pg.get('delta', 0) or 0), 2)
        ])

    df = pd.DataFrame(rows, columns=COLUMNS).fillna(0).sort_values('STRIKE').reset_index(drop=True)
    max_pain_val = calculate_max_pain(df)

    r1 = 1 + offset
    r2 = 2 + offset
    r3 = 3 + offset
    r4 = 4 + offset
    r6 = 6 + offset
    r12 = 12 + offset
    r22 = 22 + offset

    now_str = ist_now.strftime("%I:%M:%S %p")
    pct_chg = (net_change / (final_spot - net_change) * 100) if (final_spot - net_change) > 0 else 0
    change_str = f"'{net_change:+.2f} ({pct_chg:+.2f}%)"
    range_str = f"(H{spot_high:,.2f} - L{spot_low:,.2f})"

    fut_ltp, fut_atp = get_nifty_future_atp(headers, ist_now)

    near_df = df.iloc[5:16] if len(df) >= 16 else df
    near_call_oi = int(near_df['Call OI'].sum())
    near_put_oi = int(near_df['Put OI'].sum())
    total_call_oi = int(df['Call OI'].sum())
    total_put_oi = int(df['Put OI'].sum())

    today_call_chg = int(near_df['Call OI Chg'].sum())
    today_put_chg = int(near_df['Put OI Chg'].sum())

    is_bullish = near_put_oi > near_call_oi
    sentiment_text = "PUT WRITING (BULLISH)" if is_bullish else "CALL WRITING (BEARISH)"
    pcr_val = round(near_put_oi / near_call_oi, 2) if near_call_oi > 0 else 0

    is_today_bullish = today_put_chg > today_call_chg
    today_trend_text = "TODAY BULLISH (PUT ADD)" if is_today_bullish else "TODAY BEARISH (CALL ADD)"

    c_5m_chg, p_5m_chg = get_5m_oi_change()

    updates = [
        {"range": f"A{r1}", "values": [[title_label if title_label else "Expiry"]]},
        {"range": f"C{r1}", "values": [[expiry_date]]},
        {"range": f"A{r2}", "values": [["Range"]]},
        {"range": f"C{r2}", "values": [[range_str]]},
        {"range": f"A{r3}", "values": [["Net Change"]]},
        {"range": f"C{r3}", "values": [[change_str]]},
        {"range": f"A{r4}", "values": [["Max Pain"]]},
        {"range": f"C{r4}", "values": [[max_pain_val]]},
        {"range": f"G{r1}", "values": [[f'=IF(M{r4}>I{r4}, "PUT WRITING (BULLISH)", "CALL WRITING (BEARISH)")']]},
        {"range": f"G{r2}", "values": [["Nifty Fut ATP"]]},
        {"range": f"I{r2}", "values": [[round(fut_atp, 2) if fut_atp > 0 else "N/A"]]},
        {"range": f"G{r3}", "values": [["PCR"]]},
        {"range": f"I{r3}", "values": [[f"=IFERROR(ROUND(M{r4}/I{r4}, 2), 0)"]]},
        {"range": f"J{r3}", "values": [["5m OI Chg"]]},
        {"range": f"L{r3}", "values": [[f"C: {c_5m_chg:+,} | P: {p_5m_chg:+,}"]]},
        {"range": f"G{r4}", "values": [["Call Writing"]]},
        {"range": f"I{r4}", "values": [[f"=SUM(E{r12}:E{r22})"]]},
        {"range": f"K{r4}", "values": [["Put Writing"]]},
        {"range": f"M{r4}", "values": [[f"=SUM(Q{r12}:Q{r22})"]]},
        {"range": f"P{r1}", "values": [["Last Update"]]},
        {"range": f"R{r1}", "values": [[now_str]]},
        {"range": f"P{r2}", "values": [["Today OI Chg"]]},
        {"range": f"R{r2}", "values": [[f"C: {today_call_chg:+,} | P: {today_put_chg:+,}"]]},
        {"range": f"P{r3}", "values": [["Today Trend"]]},
        {"range": f"R{r3}", "values": [[today_trend_text]]},
        {"range": f"P{r4}", "values": [["Total OI"]]},
        {"range": f"R{r4}", "values": [[f"C: {total_call_oi:,} | P: {total_put_oi:,}"]]},
        {"range": f"A{r6}", "values": [COLUMNS] + df.values.tolist()}
    ]
    target_sheet.batch_update(updates, value_input_option="USER_ENTERED")

    red_bg = {"red": 0.98, "green": 0.84, "blue": 0.84}
    green_bg = {"red": 0.80, "green": 0.94, "blue": 0.85}
    red_txt = {"red": 0.80, "green": 0.0, "blue": 0.0}
    black_txt = {"red": 0.0, "green": 0.0, "blue": 0.0}

    banner_bg = green_bg if is_bullish else red_bg
    today_bg = green_bg if is_today_bullish else red_bg

    fmt_list = [
        {"range": f"C{r3}:E{r3}", "format": {"backgroundColor": green_bg if net_change >= 0 else red_bg}},
        {"range": f"G{r1}:N{r1}", "format": {"backgroundColor": banner_bg}},
        {"range": f"R{r3}:T{r3}", "format": {"backgroundColor": today_bg}},
        {"range": f"L{r3}:N{r3}", "format": {"textFormat": {"bold": True, "fontSize": 8}}}
    ]

    # Call Low (G), Call High (I), Call LTP (J), Put LTP (L), Put High (M), Put Low (O)
    col_map = [
        ("G", "Call Low"),
        ("I", "Call High"),
        ("J", "Call LTP"),
        ("L", "Put LTP"),
        ("M", "Put High"),
        ("O", "Put Low")
    ]
    start_data_row = r6 + 1
    for i in range(len(df)):
        row_num = start_data_row + i
        for col_let, col_name in col_map:
            val = float(df.loc[i, col_name])
            if val < 0:
                fmt_list.append({
                    "range": f"{col_let}{row_num}",
                    "format": {"textFormat": {"bold": True, "foregroundColor": red_txt}}
                })
            else:
                fmt_list.append({
                    "range": f"{col_let}{row_num}",
                    "format": {"textFormat": {"bold": False, "foregroundColor": black_txt}}
                })

    target_sheet.batch_format(fmt_list)
    if prev_levels:
        target_sheet.update(values=prev_levels, range_name="A33:G37")

    
    return {
        "final_spot": final_spot, "change_str": f"{net_change:+.2f}",
        "near_call_oi": near_call_oi, "near_put_oi": near_put_oi,
        "sentiment_text": sentiment_text, "pcr_val": pcr_val,
        "total_call_oi": total_call_oi, "total_put_oi": total_put_oi,
        "today_call_chg": today_call_chg, "today_put_chg": today_put_chg,
        "today_trend_text": today_trend_text, "banner_bg": banner_bg, "today_bg": today_bg
    }

def run_once():
    print("🚀 Script started...")
    f1 = os.environ.get("FORCE_RUN", "false").lower() == "true"
    f2 = os.environ.get("INPUT_FORCE_RUN", "false").lower() == "true"
    force_run = f1 or f2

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

    update_top_indices_ticker(sheet, headers, ist_now)
    prev_levels = get_nifty_prev_levels(token)

    spot, net_change, spot_high, spot_low = 0.0, 0.0, 0.0, 0.0
    try:
        q_resp = requests.get(
            URL_QUOTE,
            params={"instrument_key": INSTRUMENT_KEY},
            headers=headers,
            timeout=10
        )
        if q_resp.status_code == 200:
            item = q_resp.json().get("data", {}).get("NSE_INDEX:Nifty 50", {})
            ohlc = item.get("ohlc", {}) or {}
            spot = float(item.get("last_price", 0) or 0)
            prev = float(ohlc.get("close", 0) or item.get("close_price", 0) or 0)
            spot_high = float(ohlc.get("high", 0) or 0)
            spot_low = float(ohlc.get("low", 0) or 0)
            net_change = float(item.get("net_change", 0) or 0)
            if net_change == 0 and spot > 0 and prev > 0:
                net_change = spot - prev
    except Exception as e:
        print(f"Quote error: {e}")

    prev_store = load_prev_store()

    w_res = fetch_and_fill_block(
        sheet, headers, weekly_exp, spot, net_change,
        ist_now, prev_store, offset=3, freeze_rows=9,
        spot_high=spot_high, spot_low=spot_low, prev_levels=prev_levels
    )
    if not w_res:
        return
    time.sleep(3)
    if len(monthly_list) >= 1:
        fetch_and_fill_block(
            monthly_sheet, headers, monthly_list[0], spot, net_change,
            ist_now, prev_store, offset=0, title_label="CURRENT MONTHLY",
            freeze_rows=6, spot_high=spot_high, spot_low=spot_low, prev_levels=prev_levels
        )
        time.sleep(3)


    if len(monthly_list) >= 2:
        m1_dt = dt.datetime.strptime(monthly_list[1], "%Y-%m-%d")
        m1_name = m1_dt.strftime("%b").upper() + " EXPIRY"
        fetch_and_fill_block(
            next_monthly_sheet, headers, monthly_list[1], spot, net_change,
            ist_now, prev_store, offset=0, title_label=m1_name,
            freeze_rows=0, spot_high=spot_high, spot_low=spot_low
        )
        time.sleep(3)

    if len(monthly_list) >= 3:
        m2_dt = dt.datetime.strptime(monthly_list[2], "%Y-%m-%d")
        m2_name = m2_dt.strftime("%b").upper() + " EXPIRY"
        fetch_and_fill_block(
            next_monthly_sheet, headers, monthly_list[2], spot, net_change,
            ist_now, prev_store, offset=29, title_label=m2_name,
            freeze_rows=0, spot_high=spot_high, spot_low=spot_low
        )
        time.sleep(2)

    save_prev_store(prev_store)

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
        row0 = top_vals[0] if top_vals else []
        f1_val = float(str(row0[0]).replace(",", "").strip()) if len(row0) > 0 else 0
        g1_val = float(str(row0[1]).replace(",", "").strip()) if len(row0) > 1 else 0
        h1_val = str(row0[2]) if len(row0) > 2 else ""

        backup_sheet.batch_format([
            {"range": "F1", "format": {"backgroundColor": red_bg if f1_val >= 0 else green_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
            {"range": "G1", "format": {"backgroundColor": green_bg if g1_val >= 0 else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}},
            {"range": "H1", "format": {"backgroundColor": green_bg if "BULLISH" in h1_val else red_bg, "textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}}
        ])
    except Exception as e:
        print(f"Color format note: {e}")

    print(f"✅ All 4 Expiries Updated @ {now_str} | Weekly={weekly_exp} | Monthlies={monthly_list}")

if __name__ == "__main__":
    run_once()
