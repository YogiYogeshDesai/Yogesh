import os
import json
import time
import requests
import datetime as dt
import gspread
from google.oauth2.service_account import Credentials

SHEET_NAME = "Upstox_Option_Chain"
SCOPES = [
    "https:" + "//www.googleapis." + "com/auth/spreadsheets",
    "https:" + "//www.googleapis." + "com/auth/drive"
]

def get_gspread_client():
    creds_json = os.environ.get("GCP_CREDENTIALS")
    info = json.loads(creds_json)
    creds = Credentials.from_service_account_info(info, scopes=SCOPES)
    return gspread.authorize(creds)

def get_upstox_token(gc):
    for key in ["UPSTOX_ACCESS_TOKEN", "UPSTOX_TOKEN", "ACCESS_TOKEN"]:
        tok = os.environ.get(key, "").strip()
        if tok:
            return tok
    sh = gc.open(SHEET_NAME)
    for ws in sh.worksheets():
        if ws.title.lower() in ["token", "config", "settings", "credentials"]:
            val = ws.acell("B2").value or ws.acell("B1").value or ws.acell("A2").value
            if val and len(val.strip()) > 20:
                return val.strip()
    raise ValueError(f"Token not found. Tabs: {[w.title for w in sh.worksheets()]}")

def get_headers(token):
    return {"Accept": "application/json", "Authorization": f"Bearer {token}"}

def get_nifty_quote(headers):
    inst = "NSE_INDEX%7CNifty%2050"
    base = "https:" + "//api." + "upstox." + "com/v2/market-quote/quotes"
    url = f"{base}?instrument_key={inst}"
    try:
        r = requests.get(url, headers=headers, timeout=15).json()
        q = r.get("data", {}).get("NSE_INDEX:Nifty 50", {})
        ohlc = q.get("ohlc", {})
        spot = float(q.get("last_price", 0.0))
        net_chg = float(q.get("net_change", 0.0))
        high = float(ohlc.get("high", 0.0))
        low = float(ohlc.get("low", 0.0))
        return spot, net_chg, high, low
    except Exception:
        return 0.0, 0.0, 0.0, 0.0

def get_expiry_dates(headers):
    inst = "NSE_INDEX%7CNifty%2050"
    base = "https:" + "//api." + "upstox." + "com/v2/option/contract"
    url = f"{base}?instrument_key={inst}"
    r = requests.get(url, headers=headers, timeout=15).json()
    contracts = r.get("data", [])
    exps = sorted(list({c["expiry"] for c in contracts if "expiry" in c}))
    weekly_exp = exps[0] if exps else ""
    monthly_map = {}
    for e in exps:
        ym = e[:7]
        monthly_map[ym] = e
    monthly_list = [monthly_map[k] for k in sorted(monthly_map.keys())]
    return weekly_exp, monthly_list


def get_nifty_prev_levels(access_token):
    inst = "NSE_INDEX%7CNifty%2050"
    now = dt.datetime.now()
    to_d = now.strftime("%Y-%m-%d")
    fr_d = (now - dt.timedelta(days=160)).strftime("%Y-%m-%d")
    base = "https:" + "//api." + "upstox." + "com/v2/historical-candle"
    url = f"{base}/{inst}/day/{to_d}/{fr_d}"
    hdr = {"Accept": "application/json", "Authorization": f"Bearer {access_token}"}
    try:
        r = requests.get(url, headers=hdr, timeout=15).json()
        candles = r.get("data", {}).get("candles", [])
    except Exception:
        return []
    if not candles:
        return []
    today_s = now.strftime("%Y-%m-%d")
    past = [c for c in candles if not c[0].startswith(today_s)]
    if not past:
        return []
    days_list = []
    for c in past[:4]:
        c_dt = dt.datetime.strptime(c[0][:10], "%Y-%m-%d")
        days_list.append((c_dt.strftime("%a"), c[2], c[3]))
    while len(days_list) < 4:
        days_list.append(("", "", ""))
    curr_yw = now.isocalendar()[:2]
    w_map = {}
    for c in past:
        c_dt = dt.datetime.strptime(c[0][:10], "%Y-%m-%d")
        yw = c_dt.isocalendar()[:2]
        if yw != curr_yw:
            if yw not in w_map:
                w_map[yw] = [c[2], c[3]]
            else:
                w_map[yw][0] = max(w_map[yw][0], c[2])
                w_map[yw][1] = min(w_map[yw][1], c[3])
    s_weeks = sorted(w_map.keys(), reverse=True)[:4]
    weeks_list = [(w_map[k][0], w_map[k][1]) for k in s_weeks]
    while len(weeks_list) < 4:
        weeks_list.append(("", ""))
    curr_ym = (now.year, now.month)
    m_map = {}
    for c in past:
        c_dt = dt.datetime.strptime(c[0][:10], "%Y-%m-%d")
        ym = (c_dt.year, c_dt.month)
        if ym != curr_ym:
            if ym not in m_map:
                m_map[ym] = [c[2], c[3]]
            else:
                m_map[ym][0] = max(m_map[ym][0], c[2])
                m_map[ym][1] = min(m_map[ym][1], c[3])
    s_months = sorted(m_map.keys(), reverse=True)[:4]
    months_list = [(m_map[k][0], m_map[k][1]) for k in s_months]
    while len(months_list) < 4:
        months_list.append(("", ""))
    rows = [
        ["", "prevAllDay", "", "pWeek", "", "p.Month", ""],
        ["Day", "High", "Low", "High", "Low", "High", "Low"]
    ]
    for i in range(4):
        rows.append([
            days_list[i][0], days_list[i][1], days_list[i][2],
            weeks_list[i][0], weeks_list[i][1],
            months_list[i][0], months_list[i][1]
        ])
    return rows


def get_option_chain_data(headers, expiry_date):
    inst = "NSE_INDEX%7CNifty%2050"
    base = "https:" + "//api." + "upstox." + "com/v2/option/chain"
    url = f"{base}?instrument_key={inst}&expiry_date={expiry_date}"
    try:
        r = requests.get(url, headers=headers, timeout=20).json()
        return r.get("data", [])
    except Exception:
        return []

def calculate_max_pain(chain_data):
    strikes = sorted({float(item["strike_price"]) for item in chain_data})
    if not strikes:
        return 0.0
    min_pain = None
    mp_strike = strikes[0]
    for s in strikes:
        pain = 0.0
        for item in chain_data:
            k = float(item["strike_price"])
            ce_oi = float(item.get("call_options", {}).get("market_data", {}).get("oi", 0) or 0)
            pe_oi = float(item.get("put_options", {}).get("market_data", {}).get("oi", 0) or 0)
            if s > k:
                pain += (s - k) * ce_oi
            elif s < k:
                pain += (k - s) * pe_oi
        if min_pain is None or pain < min_pain:
            min_pain = pain
            mp_strike = s
    return mp_strike


def fetch_and_fill_block(
    target_sheet, headers, expiry_date, spot, net_change,
    ist_now, offset=0, title_label="",
    freeze_rows=0, spot_high=0.0, spot_low=0.0, prev_levels=None
):
    chain_data = get_option_chain_data(headers, expiry_date)
    if not chain_data:
        return {}
    if spot <= 0:
        spot = float(chain_data[0].get("underlying_spot_price", 0.0))
    max_pain = calculate_max_pain(chain_data)
    strikes = sorted({float(item["strike_price"]) for item in chain_data})
    atm_strike = min(strikes, key=lambda x: abs(x - spot))
    atm_idx = strikes.index(atm_strike)
    start_idx = max(0, atm_idx - 10)
    end_idx = min(len(strikes), atm_idx + 11)
    sel_strikes = strikes[start_idx:end_idx]
    chain_map = {float(item["strike_price"]): item for item in chain_data}



    rows_data = []
    tot_ce_oi = 0.0
    tot_pe_oi = 0.0
    tot_ce_chg = 0.0
    tot_pe_chg = 0.0
    for k in sel_strikes:
        item = chain_map.get(k, {})
        ce = item.get("call_options", {})
        pe = item.get("put_options", {})
        ce_m = ce.get("market_data", {})
        pe_m = pe.get("market_data", {})
        ce_g = ce.get("option_greeks", {})
        pe_g = pe.get("option_greeks", {})
        ce_oi = float(ce_m.get("oi", 0) or 0)
        pe_oi = float(pe_m.get("oi", 0) or 0)
        ce_prev = float(ce_m.get("prev_oi", 0) or 0)
        pe_prev = float(pe_m.get("prev_oi", 0) or 0)
        ce_chg = ce_oi - ce_prev
        pe_chg = pe_oi - pe_prev
        tot_ce_oi += ce_oi
        tot_pe_oi += pe_oi
        tot_ce_chg += ce_chg
        tot_pe_chg += pe_chg
        rows_data.append([
            int(ce_oi), int(ce_chg), int(ce_m.get("volume", 0) or 0),
            round(float(ce_g.get("iv", 0) or 0), 2),
            round(float(ce_g.get("delta", 0) or 0), 2),
            round(float(ce_m.get("ltp", 0) or 0), 2),
            int(k),
            round(float(pe_m.get("ltp", 0) or 0), 2),
            round(float(pe_g.get("delta", 0) or 0), 2),
            round(float(pe_g.get("iv", 0) or 0), 2),
            int(pe_m.get("volume", 0) or 0), int(pe_chg), int(pe_oi)
        ])

    pcr_val = round(tot_pe_oi / tot_ce_oi, 2) if tot_ce_oi > 0 else 0.0
    if pcr_val >= 1.2:
        sentiment = "BULLISH"
    elif pcr_val <= 0.8:
        sentiment = "BEARISH"
    else:
        sentiment = "SIDEWAYS"

    lbl = title_label if title_label else f"EXPIRY: {expiry_date}"
    top_rows = [
        [lbl, "SPOT", round(spot, 2), "CHG", f"{net_change:+.2f}", "HIGH", round(spot_high, 2), "LOW", round(spot_low, 2), "PCR", pcr_val, "MAX PAIN", int(max_pain)],
        ["UPDATED", ist_now.strftime("%H:%M:%S"), "CE OI", int(tot_ce_oi), "PE OI", int(tot_pe_oi), "CE CHG", int(tot_ce_chg), "PE CHG", int(tot_pe_chg), "TREND", sentiment, ""],
        ["CE OI", "CE CHG", "CE VOL", "CE IV", "CE DELTA", "CE LTP", "STRIKE", "PE LTP", "PE DELTA", "PE IV", "PE VOL", "PE CHG", "PE OI"]
    ]
    total_row = [
        int(tot_ce_oi), int(tot_ce_chg), "", "", "", "",
        "TOTAL",
        "", "", "", "", int(tot_pe_chg), int(tot_pe_oi)
    ]
    all_rows = top_rows + rows_data + [total_row]
    start_r = offset + 1
    end_r = start_r + len(all_rows) - 1
    target_sheet.update(values=all_rows, range_name=f"A{start_r}:M{end_r}")
    if prev_levels:
        target_sheet.update(values=prev_levels, range_name="A33:G38")
        try:
            target_sheet.merge_cells("B33:C33")
            target_sheet.merge_cells("D33:E33")
            target_sheet.merge_cells("F33:G33")
        except Exception:
            pass
        fmt_lvl = [
            {
                "range": "A33:G34",
                "format": {
                    "horizontalAlignment": "CENTER",
                    "textFormat": {"bold": True},
                    "backgroundColor": {"red": 0.9, "green": 0.93, "blue": 0.98}
                }
            },
            {
                "range": "A35:G38",
                "format": {"horizontalAlignment": "CENTER"}
            }
        ]
        target_sheet.batch_format(fmt_lvl)
    fmt_main = [
        {
            "range": f"A{start_r}:M{start_r + 2}",
            "format": {
                "horizontalAlignment": "CENTER",
                "textFormat": {"bold": True},
                "backgroundColor": {"red": 0.92, "green": 0.95, "blue": 0.92}
            }
        },
        {
            "range": f"A{start_r + 3}:M{end_r}",
            "format": {"horizontalAlignment": "CENTER"}
        },
        {
            "range": f"A{end_r}:M{end_r}",
            "format": {"textFormat": {"bold": True}}
        }
    ]
    target_sheet.batch_format(fmt_main)
    if freeze_rows > 0:
        try:
            target_sheet.freeze(rows=freeze_rows)
        except Exception:
            pass
    return {"spot": spot, "pcr": pcr_val, "max_pain": max_pain}

def run_once():
    gc = get_gspread_client()
    token = get_upstox_token(gc)
    headers = get_headers(token)
    ist_now = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)

    spot, net_change, spot_high, spot_low = get_nifty_quote(headers)
    weekly_exp, monthly_list = get_expiry_dates(headers)
    prev_levels = get_nifty_prev_levels(token)

    sh = gc.open(SHEET_NAME)
    sheet = sh.worksheet("CurrentExp")
    if weekly_exp:
        fetch_and_fill_block(
            sheet, headers, weekly_exp, spot, net_change,
            ist_now, offset=3, freeze_rows=6,
            spot_high=spot_high, spot_low=spot_low, prev_levels=prev_levels
        )
        time.sleep(2)

    monthly_sheet = sh.worksheet("Monthly_Expiry")
    if len(monthly_list) >= 1:
        fetch_and_fill_block(
            monthly_sheet, headers, monthly_list[0], spot, net_change,
            ist_now, offset=0, title_label="CURRENT MONTHLY",
            freeze_rows=3, spot_high=spot_high, spot_low=spot_low, prev_levels=prev_levels
        )
        time.sleep(2)

    print("Option chain & A33:G38 levels updated successfully!")

if __name__ == "__main__":
    run_once()
