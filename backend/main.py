from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from datetime import datetime, timedelta, timezone
from typing import Optional

try:
    import MetaTrader5 as mt5
    MOCK_MODE = False
except ImportError:
    mt5 = None
    MOCK_MODE = True

# One MT5 terminal installation per account on the VPS, each logged into its own account.
# Adding an account: install another terminal, log it in, add its path here, and add the id
# to ACCOUNT_IDS in frontend/app/dashboard.tsx (plus an EA_PROFILES entry if it runs an EA).
ACCOUNT_PATHS = {
    1: r"C:\Program Files\MetaTrader 5\terminal64.exe",
    2: r"C:\Program Files\MetaTrader 5 - Port2\terminal64.exe",
    3: r"C:\Program Files\MetaTrader 5 - Port3\terminal64.exe",
}

TIMEFRAME_NAMES = ["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"]
if MOCK_MODE:
    TIMEFRAME_MAP = {name: name for name in TIMEFRAME_NAMES}
else:
    TIMEFRAME_MAP = {
        "M1": mt5.TIMEFRAME_M1,
        "M5": mt5.TIMEFRAME_M5,
        "M15": mt5.TIMEFRAME_M15,
        "M30": mt5.TIMEFRAME_M30,
        "H1": mt5.TIMEFRAME_H1,
        "H4": mt5.TIMEFRAME_H4,
        "D1": mt5.TIMEFRAME_D1,
        "W1": mt5.TIMEFRAME_W1,
        "MN1": mt5.TIMEFRAME_MN1,
    }

# Side-selection rule the EAs use (same for v1.8 and v2.09):
#   BUY : last closed H4 bar closes above EMA20, EMA20 above EMA60, and H1 ADX(14) >= 20
#   SELL: mirror image (close below EMA20, EMA20 below EMA60, ADX >= 20)
#   otherwise no trend -> EA waits. The EA only re-evaluates when an H4 bar closes.
EA_SIGNAL_RULE = {"ema_fast": 20, "ema_slow": 60, "adx_period": 14, "adx_min": 20.0}
EA_DEFAULT_SYMBOL = {1: "XAUUSDm", 2: "XAUUSDm", 3: "XAUUSDm"}

# GoldTrendScalper v1.00 votes on 8 timeframes (+1 if close > EMA20 > EMA50, -1 if the
# reverse, else 0). W1/D1 read the bar still forming, every other TF the last closed bar.
GTS_RULE = {
    "ema_fast": 20, "ema_slow": 50,
    "weights": {"W1": 1, "D1": 2, "H4": 3, "H1": 3},
    "min_score": 5, "strong_score": 8, "require_h1": True,
    "adx_period": 14, "adx_min": 18.0, "adx_strong": 25.0,
}
GTS_TIMEFRAMES = ["W1", "D1", "H4", "H1", "M30", "M15", "M5", "M1"]
GTS_LIVE_BAR_TFS = {"W1", "D1"}

# Which EA runs on which account. The MT5 Python API cannot read the EA attached to a
# chart, so this is configuration: update it when an EA is swapped (see the deploy notes).
# `kind` picks the signal engine; `facts` is what the dashboard shows under "กฎของ EA".
EA_PROFILES = {
    1: {
        "kind": "gts", "name": "GoldTrendScalper", "version": "v1.00", "short": "GTS v1.00", "magic": 99001,
        "cadence": "ประเมินทุกแท่ง M1 (ไม่รอปิดแท่ง H4)",
        "facts": [
            {"title": "วิธีเปิดไม้", "items": [
                "เล่นตามเทรนด์ใหญ่เท่านั้น แล้วรอจังหวะย่อบน M5 (ตรวจตอนแท่ง M5 ปิด): ย่อแตะ EMA20 ภายใน 8 แท่ง แล้วปิดกลับทิศเทรนด์",
                "ไม่เข้าถ้าราคายืดห่าง EMA เกิน 1.5×ATR หรือ ATR(M5) เกิน $6",
                "lot 0.01 ทุกไม้ · SL เซิร์ฟเวอร์ $18 · TP $4 (SCALP) หรือ $20 (RUNNER)",
            ]},
            {"title": "เมื่อไปผิดทาง", "items": [
                "ราคาสวน ≥ $5 (หรือ 1.5×ATR) และเทรนด์ใหญ่ยังเดิม และแท่ง M5 ปิดกลับทิศ → เพิ่มชั้น lot เท่าเดิม สูงสุด 3 ไม้",
                "มี 2 ไม้ขึ้นไป → รวบปิดที่กำไรสุทธิ +$3",
                "ตัดทั้งชุดที่ขาดทุน $30 · H1 พลิกสวนทิศ → ปิดทันที · ถือเกิน 360 นาที → ปิด",
            ]},
            {"title": "ป้องกัน", "items": [
                "Breakeven เมื่อกำไร $2.5 (ล็อก +$0.30) · RUNNER trail เริ่มที่ +$4 ตามหลัง $2.5",
                "หลังแพ้พัก 30 นาที · แพ้ติดกัน 3 รอบพัก 4 ชม. · ขาดทุนรายวัน 5% หยุดทั้งวัน",
                "เปิดรอบใหม่ 01–21 เวลาเซิร์ฟเวอร์ · ปิดทุกไม้ศุกร์ 19:00 · equity ต่ำกว่า 70% ของทุน = ปิดหมดแล้ว HALT",
            ]},
        ],
    },
    2: {
        "kind": "gsg", "name": "GSG", "version": "v2.09", "short": "GSG v2.09", "magic": 88101,
        "cadence": "เช็กฝั่งเฉพาะตอนแท่ง H4 ปิด (00, 04, 08, 12, 16, 20 น. เวลาเซิร์ฟเวอร์)",
        "facts": [
            {"title": "วิธีวางออเดอร์", "items": [
                "Buy/Sell Stop ห่างจากราคา $2 และถอยห่างเพิ่ม $1 ทุกครั้งที่มีไม้เข้า (band 2–4) · lot 0.01",
                "เล่นฝั่งเดียวตามตัวกรอง ไม่ถือ BUY+SELL ซ้อนกัน · TP $16 ต่อไม้",
            ]},
            {"title": "เป้าและตัดขาดทุน", "items": [
                "เป้ากำไรทั้งชุด $64 · ตัดขาดทุนทั้งชุด (BSL) $260",
                "Emergency SL $90 ติดมากับทุกไม้และ pending · Breakeven เมื่อกำไร +$8 ล็อก +$0.30",
            ]},
            {"title": "ตัวกรองทิศ", "items": [
                "ใช้ตัวกรองอย่างเดียว ไม่มีล็อกทางเดียวและ Side SL เพราะเล่นฝั่งเดียวอยู่แล้ว",
                "ถ้าสัญญาณกลับตอนมีไม้ค้าง หยุดเปิดไม้ฝั่งเก่า รอปิดหมดก่อนค่อยเริ่มฝั่งใหม่",
            ]},
        ],
    },
}
H4_SECONDS = 4 * 3600
H1_SECONDS = 3600


def ema_last(values, period):
    """EMA as MT5 computes it: seeded with the first value, alpha = 2 / (period + 1)."""
    alpha = 2.0 / (period + 1)
    ema = values[0]
    for v in values[1:]:
        ema = alpha * v + (1 - alpha) * ema
    return ema


def adx_last(highs, lows, closes, period):
    """Wilder ADX of the last bar, or None when there are too few bars."""
    n = len(closes)
    if n < period * 2 + 1:
        return None
    tr, plus_dm, minus_dm = [], [], []
    for i in range(1, n):
        up = highs[i] - highs[i - 1]
        down = lows[i - 1] - lows[i]
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
        tr.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))

    sm_tr = sum(tr[:period])
    sm_plus = sum(plus_dm[:period])
    sm_minus = sum(minus_dm[:period])
    dx_values = []
    for i in range(period, len(tr) + 1):
        if i > period:
            sm_tr = sm_tr - sm_tr / period + tr[i - 1]
            sm_plus = sm_plus - sm_plus / period + plus_dm[i - 1]
            sm_minus = sm_minus - sm_minus / period + minus_dm[i - 1]
        if sm_tr == 0:
            dx_values.append(0.0)
            continue
        plus_di = 100.0 * sm_plus / sm_tr
        minus_di = 100.0 * sm_minus / sm_tr
        di_sum = plus_di + minus_di
        dx_values.append(0.0 if di_sum == 0 else 100.0 * abs(plus_di - minus_di) / di_sum)

    if len(dx_values) < period:
        return None
    adx = sum(dx_values[:period]) / period
    for dx in dx_values[period:]:
        adx = (adx * (period - 1) + dx) / period
    return adx


app = FastAPI(title="MT5 EA Monitor API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory state for mock mode
_mock_positions = {
    1: [
        {
            "ticket": 100001,
            "type": "BUY",
            "volume": 0.1,
            "price_open": 2345.50,
            "price_current": 2351.20,
            "sl": 2330.00,
            "tp": 2380.00,
            "profit": 57.00,
        },
        {
            "ticket": 100002,
            "type": "SELL",
            "volume": 0.2,
            "price_open": 2360.00,
            "price_current": 2351.20,
            "sl": 2375.00,
            "tp": 2330.00,
            "profit": 176.00,
        },
    ],
    2: [
        {
            "ticket": 200001,
            "type": "BUY",
            "volume": 0.05,
            "price_open": 2348.00,
            "price_current": 2351.20,
            "sl": 2335.00,
            "tp": 2370.00,
            "profit": 16.00,
        },
    ],
}

_active_account = None


def resolve_range(year: Optional[int], month: Optional[int], start: Optional[str], end: Optional[str]):
    """Return (date_from, date_to) in UTC, date_to exclusive.

    Accepts either an inclusive start/end date pair (YYYY-MM-DD) or a year+month.
    """
    if start and end:
        try:
            date_from = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            date_to = datetime.strptime(end, "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=1)
        except ValueError:
            raise HTTPException(status_code=400, detail="start/end must be YYYY-MM-DD")
        if date_to <= date_from:
            raise HTTPException(status_code=400, detail="end must not be before start")
        return date_from, date_to

    if year and month:
        date_from = datetime(year, month, 1, tzinfo=timezone.utc)
        if month == 12:
            date_to = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
        else:
            date_to = datetime(year, month + 1, 1, tzinfo=timezone.utc)
        return date_from, date_to

    raise HTTPException(status_code=400, detail="Provide year+month or start+end")


def validate_account(account_id: int):
    if account_id not in ACCOUNT_PATHS:
        raise HTTPException(status_code=404, detail=f"Unknown account id {account_id}")


def ensure_connection(account_id: int):
    global _active_account
    validate_account(account_id)
    if MOCK_MODE:
        return

    if _active_account != account_id:
        mt5.shutdown()
        if not mt5.initialize(path=ACCOUNT_PATHS[account_id]):
            _active_account = None
            raise HTTPException(status_code=503, detail=f"MT5 terminal {account_id} not available")
        _active_account = account_id


@app.on_event("shutdown")
def shutdown():
    if not MOCK_MODE:
        mt5.shutdown()


@app.get("/api/account/{account_id}")
def get_account(account_id: int):
    ensure_connection(account_id)

    if MOCK_MODE:
        return {
            "balance": 10000.00 if account_id == 1 else 5000.00,
            "equity": 10233.00 if account_id == 1 else 5016.00,
            "margin": 470.00 if account_id == 1 else 80.00,
            "free_margin": 9763.00 if account_id == 1 else 4936.00,
            "margin_level": 2177.23 if account_id == 1 else 6270.00,
            "currency": "USD",
        }

    info = mt5.account_info()
    if info is None:
        raise HTTPException(status_code=503, detail="Unable to fetch account info")
    trade_modes = {0: "Demo", 1: "Contest", 2: "Real"}
    return {
        "balance": info.balance,
        "equity": info.equity,
        "margin": info.margin,
        "free_margin": info.margin_free,
        "margin_level": info.margin_level,
        "currency": info.currency,
        "login": info.login,
        "name": info.name,
        "company": info.company,
        "server": info.server,
        "trade_mode": trade_modes.get(info.trade_mode, "Unknown"),
    }


@app.get("/api/debug/positions/{account_id}")
def debug_positions(account_id: int):
    ensure_connection(account_id)
    if MOCK_MODE:
        return []
    positions = mt5.positions_get()
    if positions is None:
        return []
    return [{"ticket": p.ticket, "symbol": p.symbol, "type": p.type} for p in positions]


@app.get("/api/positions/{account_id}")
def get_positions(account_id: int):
    ensure_connection(account_id)

    if MOCK_MODE:
        return _mock_positions.get(account_id, [])

    positions = mt5.positions_get()
    if positions is None:
        return []
    result = []
    for pos in positions:
        result.append({
            "ticket": pos.ticket,
            "symbol": pos.symbol,
            "type": "BUY" if pos.type == mt5.ORDER_TYPE_BUY else "SELL",
            "volume": pos.volume,
            "price_open": pos.price_open,
            "price_current": pos.price_current,
            "sl": pos.sl,
            "tp": pos.tp,
            "profit": pos.profit,
        })
    return result


@app.get("/api/orders/{account_id}")
def get_orders(account_id: int):
    ensure_connection(account_id)

    if MOCK_MODE:
        return []

    orders = mt5.orders_get()
    if orders is None:
        return []

    order_types = {
        mt5.ORDER_TYPE_BUY_LIMIT: "BUY LIMIT",
        mt5.ORDER_TYPE_SELL_LIMIT: "SELL LIMIT",
        mt5.ORDER_TYPE_BUY_STOP: "BUY STOP",
        mt5.ORDER_TYPE_SELL_STOP: "SELL STOP",
        mt5.ORDER_TYPE_BUY_STOP_LIMIT: "BUY STOP LIMIT",
        mt5.ORDER_TYPE_SELL_STOP_LIMIT: "SELL STOP LIMIT",
    }
    result = []
    for o in orders:
        result.append({
            "ticket": o.ticket,
            "symbol": o.symbol,
            "type": order_types.get(o.type, str(o.type)),
            "volume": o.volume_current,
            "price_open": o.price_open,
            "sl": o.sl,
            "tp": o.tp,
        })
    return result


def _public_profile(profile):
    return {k: profile[k] for k in ("kind", "name", "version", "short", "magic", "cadence", "facts")}


def _side(a, b):
    return "above" if a > b else "below" if a < b else "equal"


def _ema_flip_thresholds(ema_fast, ema_slow, period_fast, period_slow):
    """Close needed on the next bar for `close > EMA_fast > EMA_slow` (or the mirror).

    A close c moves each EMA to a*c + (1-a)*prev, so `close > EMA_fast'` flips exactly at
    the current EMA_fast, and `EMA_fast' > EMA_slow'` flips at the solved cross price (the
    inequality is oriented by the faster EMA having the larger alpha).
    """
    a_fast = 2.0 / (period_fast + 1)
    a_slow = 2.0 / (period_slow + 1)
    cross = ((1 - a_slow) * ema_slow - (1 - a_fast) * ema_fast) / (a_fast - a_slow)
    return max(ema_fast, cross), min(ema_fast, cross), cross


def _signal_gsg(profile, symbol):
    rule = EA_SIGNAL_RULE

    if MOCK_MODE:
        return {
            "signal": "BUY", "h4_close": 2351.2, "ema_fast": 2342.8, "ema_slow": 2330.1,
            "adx": 24.6, "adx_now": 26.1, "adx_min": rule["adx_min"],
            "price_vs_fast": "above", "fast_vs_slow": "above", "adx_ok": True,
            "decided_at": 1700000000, "next_check": 1700000000 + H4_SECONDS, "rule": rule,
            "price_now": 2351.5,
            "flip": {"buy_above": 2342.8, "sell_below": 2342.8, "cross_price": 2300.0},
        }

    h4 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H4, 0, 400)
    h1 = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H1, 0, 600)
    if h4 is None or h1 is None or len(h4) < rule["ema_slow"] + 3 or len(h1) < rule["adx_period"] * 3:
        raise HTTPException(status_code=503, detail=f"Not enough candle data for {symbol}")

    # The last bar returned is the one still forming; its open time is the moment the
    # previous H4 bar closed, i.e. when the EA last made its decision.
    decided_at = int(h4[-1]["time"])
    closes = [float(r["close"]) for r in h4[:-1]]
    h4_close = closes[-1]
    ema_fast = ema_last(closes, rule["ema_fast"])
    ema_slow = ema_last(closes, rule["ema_slow"])

    def adx_of(rows):
        return adx_last(
            [float(r["high"]) for r in rows],
            [float(r["low"]) for r in rows],
            [float(r["close"]) for r in rows],
            rule["adx_period"],
        )

    adx_at_decision = adx_of([r for r in h1 if int(r["time"]) <= decided_at - H1_SECONDS])
    adx_now = adx_of(h1[:-1])

    price_vs_fast = _side(h4_close, ema_fast)
    fast_vs_slow = _side(ema_fast, ema_slow)
    adx_ok = adx_at_decision is not None and adx_at_decision >= rule["adx_min"]

    if adx_ok and price_vs_fast == "above" and fast_vs_slow == "above":
        signal = "BUY"
    elif adx_ok and price_vs_fast == "below" and fast_vs_slow == "below":
        signal = "SELL"
    else:
        signal = "WAIT"

    buy_above, sell_below, cross_price = _ema_flip_thresholds(ema_fast, ema_slow, rule["ema_fast"], rule["ema_slow"])
    tick = mt5.symbol_info_tick(symbol)

    return {
        "signal": signal,
        "h4_close": h4_close,
        "ema_fast": ema_fast,
        "ema_slow": ema_slow,
        "adx": adx_at_decision,
        "adx_now": adx_now,
        "adx_min": rule["adx_min"],
        "price_vs_fast": price_vs_fast,
        "fast_vs_slow": fast_vs_slow,
        "adx_ok": adx_ok,
        "decided_at": decided_at,
        "next_check": decided_at + H4_SECONDS,
        "price_now": tick.bid if tick else None,
        "flip": {"buy_above": buy_above, "sell_below": sell_below, "cross_price": cross_price},
        "rule": rule,
    }


def _signal_gts(profile, symbol):
    rule = GTS_RULE

    if MOCK_MODE:
        votes = [
            {"tf": tf, "vote": v, "weight": rule["weights"].get(tf, 0), "close": 2351.2, "ema_fast": 2342.8,
             "ema_slow": 2330.1, "live_bar": tf in GTS_LIVE_BAR_TFS, "loaded": True}
            for tf, v in zip(GTS_TIMEFRAMES, [1, 1, 1, 1, 1, 0, -1, 0])
        ]
        return {
            "signal": "BUY", "mode": "SCALP", "score": 9, "votes": votes, "h1_vote": 1,
            "adx": 24.6, "adx_min": rule["adx_min"], "adx_strong": rule["adx_strong"], "adx_ok": True,
            "blockers": [], "price_now": 2351.5, "next_check": 1700003600,
            "h1_flip": {"up_above": 2342.8, "down_below": 2342.8, "cross_price": 2300.0}, "rule": rule,
        }

    votes = []
    h1_rows = None
    for tf in GTS_TIMEFRAMES:
        rows = mt5.copy_rates_from_pos(symbol, TIMEFRAME_MAP[tf], 0, 300)
        live = tf in GTS_LIVE_BAR_TFS
        if rows is not None and tf == "H1":
            h1_rows = rows
        usable = None if rows is None else (rows if live else rows[:-1])
        weight = rule["weights"].get(tf, 0)
        if usable is None or len(usable) < rule["ema_slow"] + 2:
            votes.append({"tf": tf, "vote": 0, "weight": weight, "close": None, "ema_fast": None,
                          "ema_slow": None, "live_bar": live, "loaded": False})
            continue
        closes = [float(r["close"]) for r in usable]
        close = closes[-1]
        ema_fast = ema_last(closes, rule["ema_fast"])
        ema_slow = ema_last(closes, rule["ema_slow"])
        vote = 1 if close > ema_fast > ema_slow else -1 if close < ema_fast < ema_slow else 0
        votes.append({"tf": tf, "vote": vote, "weight": weight, "close": close, "ema_fast": ema_fast,
                      "ema_slow": ema_slow, "live_bar": live, "loaded": True})

    if h1_rows is None or len(h1_rows) < rule["adx_period"] * 3:
        raise HTTPException(status_code=503, detail=f"Not enough H1 data for {symbol}")

    score = sum(v["vote"] * v["weight"] for v in votes)
    h1_vote = next(v["vote"] for v in votes if v["tf"] == "H1")
    closed_h1 = h1_rows[:-1]
    adx = adx_last(
        [float(r["high"]) for r in closed_h1],
        [float(r["low"]) for r in closed_h1],
        [float(r["close"]) for r in closed_h1],
        rule["adx_period"],
    )
    adx_ok = adx is not None and adx >= rule["adx_min"]

    def h1_ok(direction):
        return (not rule["require_h1"]) or h1_vote == direction

    if score >= rule["min_score"] and h1_ok(1) and adx_ok:
        signal = "BUY"
    elif score <= -rule["min_score"] and h1_ok(-1) and adx_ok:
        signal = "SELL"
    else:
        signal = "WAIT"

    mode = None
    if signal != "WAIT" and abs(score) >= rule["strong_score"] and adx is not None and adx >= rule["adx_strong"]:
        mode = "RUNNER"
    elif signal != "WAIT":
        mode = "SCALP"

    # Why it is standing aside (mirrors the EA panel's "Now" line).
    blockers = []
    if signal == "WAIT":
        if abs(score) < rule["min_score"]:
            blockers.append("score")
        elif rule["require_h1"] and h1_vote != (1 if score > 0 else -1):
            blockers.append("h1")
        if not adx_ok:
            blockers.append("adx")

    h1v = next(v for v in votes if v["tf"] == "H1")
    h1_flip = None
    if h1v["loaded"]:
        up_above, down_below, cross = _ema_flip_thresholds(h1v["ema_fast"], h1v["ema_slow"], rule["ema_fast"], rule["ema_slow"])
        h1_flip = {"up_above": up_above, "down_below": down_below, "cross_price": cross}

    tick = mt5.symbol_info_tick(symbol)
    return {
        "signal": signal,
        "mode": mode,
        "score": score,
        "votes": votes,
        "h1_vote": h1_vote,
        "adx": adx,
        "adx_min": rule["adx_min"],
        "adx_strong": rule["adx_strong"],
        "adx_ok": adx_ok,
        "blockers": blockers,
        "price_now": tick.bid if tick else None,
        "next_check": int(h1_rows[-1]["time"]) + H1_SECONDS,
        "h1_flip": h1_flip,
        "rule": rule,
    }


@app.get("/api/ea_signal/{account_id}")
def get_ea_signal(account_id: int, symbol: Optional[str] = Query(None)):
    """Recompute the side-selection rule of the EA running on this account from MT5 candles.

    This mirrors the EA's rule rather than reading it from the EA (the MT5 Python API
    cannot see inside a compiled EA), so values are an estimate of what the EA saw.
    `EA_PROFILES` says which rule applies to which account.
    """
    ensure_connection(account_id)
    profile = EA_PROFILES.get(account_id)
    symbol = symbol or EA_DEFAULT_SYMBOL.get(account_id, "XAUUSDm")
    if profile is None:
        # Account exists but no EA rule has been configured for it yet.
        return {"symbol": symbol, "kind": "none", "profile": None}

    if not MOCK_MODE:
        mt5.symbol_select(symbol, True)

    engine = _signal_gts if profile["kind"] == "gts" else _signal_gsg
    result = engine(profile, symbol)
    return {"symbol": symbol, "kind": profile["kind"], "profile": _public_profile(profile), **result}


@app.get("/api/tick/{account_id}")
def get_tick(account_id: int, symbol: str = Query(...)):
    ensure_connection(account_id)

    if MOCK_MODE:
        return {"time": int(datetime.now(timezone.utc).timestamp()), "bid": 2350.0, "ask": 2350.2}

    mt5.symbol_select(symbol, True)
    tick = mt5.symbol_info_tick(symbol)
    if tick is None:
        raise HTTPException(status_code=503, detail=f"No tick data for {symbol}")
    return {"time": int(tick.time), "bid": tick.bid, "ask": tick.ask}


@app.get("/api/candles/{account_id}")
def get_candles(account_id: int, symbol: str = Query(...), timeframe: str = Query("M15"), count: int = Query(150)):
    ensure_connection(account_id)

    tf = TIMEFRAME_MAP.get(timeframe.upper())
    if tf is None:
        raise HTTPException(status_code=400, detail=f"Unknown timeframe {timeframe}")
    count = max(10, min(count, 500))

    if MOCK_MODE:
        import random
        now = datetime.now(timezone.utc)
        step_seconds = {
            "M1": 60, "M5": 300, "M15": 900, "M30": 1800,
            "H1": 3600, "H4": 14400, "D1": 86400, "W1": 604800, "MN1": 2592000,
        }[timeframe.upper()]
        price = 2350.0
        candles = []
        for i in range(count):
            o = price
            c = o + random.uniform(-3, 3)
            h = max(o, c) + random.uniform(0, 2)
            l = min(o, c) - random.uniform(0, 2)
            candles.append({
                "time": int(now.timestamp()) - (count - i) * step_seconds,
                "open": round(o, 2), "high": round(h, 2), "low": round(l, 2), "close": round(c, 2),
            })
            price = c
        return candles

    mt5.symbol_select(symbol, True)
    rates = mt5.copy_rates_from_pos(symbol, tf, 0, count)
    if rates is None or len(rates) == 0:
        raise HTTPException(status_code=503, detail=f"No candle data for {symbol}")
    return [
        {
            "time": int(r["time"]),
            "open": float(r["open"]),
            "high": float(r["high"]),
            "low": float(r["low"]),
            "close": float(r["close"]),
        }
        for r in rates
    ]


def _close_positions(positions):
    closed = 0
    errors = []
    for pos in positions:
        order_type = mt5.ORDER_TYPE_SELL if pos.type == mt5.ORDER_TYPE_BUY else mt5.ORDER_TYPE_BUY
        tick = mt5.symbol_info_tick(pos.symbol)
        price = tick.bid if order_type == mt5.ORDER_TYPE_SELL else tick.ask

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": pos.symbol,
            "volume": pos.volume,
            "type": order_type,
            "position": pos.ticket,
            "price": price,
            "deviation": 20,
            "magic": 123456,
            "comment": "panic close",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }
        result = mt5.order_send(request)
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            errors.append({"ticket": pos.ticket, "retcode": result.retcode})
        else:
            closed += 1

    return {"closed": closed, "errors": errors}


@app.post("/api/close_all/{account_id}")
def close_all(account_id: int):
    ensure_connection(account_id)

    if MOCK_MODE:
        closed = len(_mock_positions.get(account_id, []))
        _mock_positions.get(account_id, []).clear()
        return {"closed": closed, "errors": []}

    positions = mt5.positions_get()
    if positions is None or len(positions) == 0:
        return {"closed": 0, "errors": []}

    return _close_positions(positions)


@app.post("/api/close_profitable/{account_id}")
def close_profitable(account_id: int):
    ensure_connection(account_id)

    if MOCK_MODE:
        current = _mock_positions.get(account_id, [])
        profitable = [p for p in current if p["profit"] > 0]
        _mock_positions[account_id] = [p for p in current if p["profit"] <= 0]
        return {"closed": len(profitable), "errors": []}

    positions = mt5.positions_get()
    if positions is None or len(positions) == 0:
        return {"closed": 0, "errors": []}

    profitable = [p for p in positions if p.profit > 0]
    if not profitable:
        return {"closed": 0, "errors": []}

    return _close_positions(profitable)


@app.get("/api/overview")
def get_overview():
    accounts = []
    total_balance = 0.0
    total_equity = 0.0
    total_profit = 0.0
    total_positions = 0

    for account_id in ACCOUNT_PATHS:
        try:
            ensure_connection(account_id)
            if MOCK_MODE:
                continue
            info = mt5.account_info()
            positions = mt5.positions_get() or []
            profit = sum(p.profit for p in positions)
            trade_modes = {0: "Demo", 1: "Contest", 2: "Real"}
            accounts.append({
                "account_id": account_id,
                "login": info.login,
                "name": info.name,
                "company": info.company,
                "server": info.server,
                "trade_mode": trade_modes.get(info.trade_mode, "Unknown"),
                "currency": info.currency,
                "balance": info.balance,
                "equity": info.equity,
                "free_margin": info.margin_free,
                "margin_level": info.margin_level,
                "open_positions": len(positions),
                "floating_profit": profit,
            })
            total_balance += info.balance
            total_equity += info.equity
            total_profit += profit
            total_positions += len(positions)
        except Exception:
            accounts.append({"account_id": account_id, "error": "offline"})

    return {
        "total_balance": total_balance,
        "total_equity": total_equity,
        "total_floating_profit": total_profit,
        "total_open_positions": total_positions,
        "accounts": accounts,
    }


@app.get("/api/history/{account_id}")
def get_history(
    account_id: int,
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    granularity: str = Query("day"),
):
    ensure_connection(account_id)
    date_from, date_to = resolve_range(year, month, start, end)
    key_format = "%Y-%m-%dT%H:00:00Z" if granularity == "hour" else "%Y-%m-%d"

    if MOCK_MODE:
        return []

    deals = mt5.history_deals_get(date_from, date_to)
    if deals is None:
        return []

    # Group closing deals by date (or by hour when granularity=hour)
    daily: dict = {}
    for d in deals:
        # entry 1 = DEAL_ENTRY_OUT (closing), skip balance/deposit deals (type != 0,1)
        if d.entry != 1:
            continue
        dt = datetime.fromtimestamp(d.time, tz=timezone.utc)
        day_key = dt.strftime(key_format)
        if day_key not in daily:
            daily[day_key] = {"date": day_key, "profit": 0.0, "trades": 0}
        daily[day_key]["profit"] += d.profit + d.commission + d.swap
        daily[day_key]["trades"] += 1

    return list(daily.values())


@app.get("/api/symbol_stats/{account_id}")
def get_symbol_stats(
    account_id: int,
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
):
    ensure_connection(account_id)
    date_from, date_to = resolve_range(year, month, start, end)

    if MOCK_MODE:
        return []

    deals = mt5.history_deals_get(date_from, date_to)
    if deals is None:
        return []

    stats: dict = {}
    for d in deals:
        if d.entry != 1:
            continue
        if d.symbol not in stats:
            stats[d.symbol] = {"symbol": d.symbol, "profit": 0.0, "trades": 0}
        stats[d.symbol]["profit"] += d.profit + d.commission + d.swap
        stats[d.symbol]["trades"] += 1

    return list(stats.values())


@app.get("/api/balance_ops/{account_id}")
def get_balance_ops(
    account_id: int,
    year: int = Query(...),
    month: int = Query(...),
):
    ensure_connection(account_id)

    if MOCK_MODE:
        return []

    date_from = datetime(year, month, 1, tzinfo=timezone.utc)
    if month == 12:
        date_to = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        date_to = datetime(year, month + 1, 1, tzinfo=timezone.utc)

    deals = mt5.history_deals_get(date_from, date_to)
    if deals is None:
        return []

    result = []
    for d in deals:
        # DEAL_TYPE_BALANCE = 2: manual deposit/withdrawal (not a trade)
        if d.type != 2:
            continue
        result.append({
            "ticket": d.ticket,
            "time": datetime.fromtimestamp(d.time, tz=timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "amount": d.profit,
            "comment": d.comment,
        })

    result.sort(key=lambda x: x["time"])
    return result


@app.get("/api/balance_summary/{account_id}")
def get_balance_summary(account_id: int):
    ensure_connection(account_id)

    if MOCK_MODE:
        return {"deposits": 0.0, "withdrawals": 0.0, "net": 0.0}

    date_from = datetime(2000, 1, 1, tzinfo=timezone.utc)
    date_to = datetime.now(timezone.utc)

    deals = mt5.history_deals_get(date_from, date_to)
    if deals is None:
        return {"deposits": 0.0, "withdrawals": 0.0, "net": 0.0}

    deposits = 0.0
    withdrawals = 0.0
    for d in deals:
        if d.type != 2:
            continue
        if d.profit >= 0:
            deposits += d.profit
        else:
            withdrawals += d.profit

    return {"deposits": deposits, "withdrawals": withdrawals, "net": deposits + withdrawals}


@app.get("/api/trades/{account_id}")
def get_trades(
    account_id: int,
    year: int = Query(...),
    month: int = Query(...),
    day: int = Query(...),
):
    ensure_connection(account_id)

    if MOCK_MODE:
        return []

    date_from = datetime(year, month, 1, tzinfo=timezone.utc)
    if month == 12:
        date_to = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        date_to = datetime(year, month + 1, 1, tzinfo=timezone.utc)

    deals = mt5.history_deals_get(date_from, date_to)
    if deals is None:
        return []

    target_day = f"{year}-{month:02d}-{day:02d}"

    # Group buy/sell deals by position, matching each close (entry=OUT) back to its open (entry=IN)
    by_position: dict = {}
    for d in deals:
        if d.type not in (0, 1):  # skip balance/credit/etc, keep DEAL_TYPE_BUY/SELL only
            continue
        pos = by_position.setdefault(d.position_id, {"entry": None, "exits": []})
        if d.entry == 0:
            pos["entry"] = d
        elif d.entry == 1:
            dt = datetime.fromtimestamp(d.time, tz=timezone.utc)
            if dt.strftime("%Y-%m-%d") == target_day:
                pos["exits"].append(d)

    trades = []
    for position_id, info in by_position.items():
        exits = info["exits"]
        if not exits:
            continue
        entry = info["entry"]
        last_exit = max(exits, key=lambda e: e.time)
        total_profit = sum(e.profit + e.commission + e.swap for e in exits)
        total_volume = sum(e.volume for e in exits)
        direction = ("BUY" if entry.type == 0 else "SELL") if entry else ("SELL" if last_exit.type == 0 else "BUY")

        trades.append({
            "ticket": position_id,
            "symbol": last_exit.symbol,
            "type": direction,
            "volume": total_volume,
            "open_time": datetime.fromtimestamp(entry.time, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if entry else None,
            "open_price": entry.price if entry else None,
            "close_time": datetime.fromtimestamp(last_exit.time, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "close_price": last_exit.price,
            "profit": total_profit,
        })

    trades.sort(key=lambda t: t["close_time"])
    return trades
