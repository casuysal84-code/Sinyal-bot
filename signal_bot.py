"""
SinyalBot - dip/tepe sinyallerini ve kâr/zarar sonuçlarını telefona bildirim olarak gönderir.
Veri: Kraken (herkese açık, anahtarsız). Bildirim: ntfy.sh (Telegram'sız).
Bu bot SENİN hesabına bağlanmaz, işlem açmaz. Sadece sinyal ve "kağıt üzerinde" kâr/zarar takibi yapar.
"""
import json
import os
import sys
import urllib.request
from pathlib import Path

# ======================= AYARLAR =======================
SYMBOLS = {                      # Bildirimde görünen ad : Kraken çifti
    "BTCUSD": "XBTUSD",
    "ETHUSD": "ETHUSD",
    "ALTIN (PAXG)": "PAXGUSD",   # PAXG altına bağlı token, XM'deki XAUUSD'den birkaç dolar farklı olabilir
}
INTERVAL       = 60      # mum süresi (dakika). 60 = 1 saat
STRENGTH       = 5       # dip/tepe için sol-sağ mum sayısı
ATR_PERIOD     = 14
ATR_BUF        = 0.2     # SL'yi dipten/tepeden ne kadar uzağa koy (ATR katı)
RISK_PCT       = 3.0     # zarar kes: bakiyenin %'si
TARGET_PCT     = 20.0    # kâr hedefi: bakiyenin %'si
BE_PCT         = 3.0     # kâr bu % olunca SL giriş fiyatına çekilir
LOCK_START_PCT = 8.0     # kâr bu % olunca kısmi kâr kilitlenir
LOCK_PCT       = 4.0     # kilitlenen kâr %
MIN_EXIT_PCT   = 1.0     # ters sinyalde kapatmak için en az kâr %
MIN_SL_PCT     = 0.25    # SL mesafesi fiyatın en az %'si olsun (kaldıraç 15 ile %3 riske izin vermesi için)
STATE_FILE     = Path("state.json")
TOPIC          = os.environ.get("NTFY_TOPIC", "")
# =======================================================


def notify(title, message, priority=3, tags=None):
    print(f"[{title}] {message}")
    if not TOPIC:
        return
    body = json.dumps({"topic": TOPIC, "title": title, "message": message,
                       "priority": priority, "tags": tags or []}).encode("utf-8")
    req = urllib.request.Request("https://ntfy.sh", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except Exception as e:
        print("Bildirim gönderilemedi:", e)


def fetch_candles(pair):
    url = f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval={INTERVAL}"
    req = urllib.request.Request(url, headers={"User-Agent": "signal-bot"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    if data.get("error"):
        raise RuntimeError(data["error"])
    res = data["result"]
    key = next(k for k in res if k != "last")
    rows = res[key][:-1]                       # son mum henüz kapanmadı, çıkar
    return [dict(t=int(r[0]), o=float(r[1]), h=float(r[2]), l=float(r[3]), c=float(r[4])) for r in rows]


def atr(candles, period=ATR_PERIOD):
    trs = []
    for i in range(1, len(candles)):
        p, c = candles[i - 1]["c"], candles[i]
        trs.append(max(c["h"] - c["l"], abs(c["h"] - p), abs(c["l"] - p)))
    if len(trs) < period:
        return None
    a = sum(trs[:period]) / period
    for tr in trs[period:]:
        a = (a * (period - 1) + tr) / period
    return a


def swing(candles):
    """Onaylanmış dip/tepe: (tip, fiyat, mum_zamanı) ya da None."""
    n = 2 * STRENGTH + 1
    if len(candles) < n:
        return None
    w = candles[-n:]
    mid = w[STRENGTH]
    others = w[:STRENGTH] + w[STRENGTH + 1:]
    if all(o["l"] > mid["l"] for o in others):
        return ("LOW", mid["l"], mid["t"])
    if all(o["h"] < mid["h"] for o in others):
        return ("HIGH", mid["h"], mid["t"])
    return None


def pnl_pct(pos, price):
    risk = abs(pos["entry"] - pos["sl0"])
    move = price - pos["entry"] if pos["side"] == "BUY" else pos["entry"] - price
    return move / risk * RISK_PCT


def f(x):
    return f"{x:,.2f}"


def close_pos(state, name, pos, price, reason):
    pct = pnl_pct(pos, price)
    st = state["stats"]
    if pct > 0.1:
        st["win"] += 1
    elif pct < -0.1:
        st["loss"] += 1
    st["net"] = round(st["net"] + pct, 2)
    state["pos"].pop(name, None)
    if pct > 0.1:
        title, tag, prio = f"KÂR {name}: %{pct:+.1f}", ["moneybag"], 4
    elif pct < -0.1:
        title, tag, prio = f"ZARAR {name}: %{pct:+.1f}", ["warning"], 4
    else:
        title, tag, prio = f"BAŞABAŞ {name}", ["balance_scale"], 3
    side = "AL" if pos["side"] == "BUY" else "SAT"
    notify(title,
           f"{reason}\n{side} işlemi: giriş {f(pos['entry'])} → çıkış {f(price)}\n"
           f"Bakiyeye etkisi (tahmini): %{pct:+.1f}\n"
           f"Toplam (kağıt): {st['win']} kâr / {st['loss']} zarar, net %{st['net']:+.1f}",
           prio, tag)


def track_position(state, name, candles):
    pos = state["pos"].get(name)
    if not pos:
        return
    for c in candles:
        if c["t"] <= pos["checked"]:
            continue
        buy = pos["side"] == "BUY"
        hit_sl = c["l"] <= pos["sl"] if buy else c["h"] >= pos["sl"]
        hit_tp = c["h"] >= pos["tp"] if buy else c["l"] <= pos["tp"]
        if hit_sl:                                    # aynı mumda ikisi de olursa temkinli: SL
            reason = "Zarar kes (SL) seviyesine gelindi." if pos["sl"] == pos["sl0"] else "Korunan seviyeye (SL) geri dönüldü."
            close_pos(state, name, pos, pos["sl"], reason)
            return
        if hit_tp:
            close_pos(state, name, pos, pos["tp"], f"Hedefe (%{TARGET_PCT:.0f}) ulaşıldı.")
            return
        best = c["h"] if buy else c["l"]
        pct = pnl_pct(pos, best)
        risk = abs(pos["entry"] - pos["sl0"])
        if LOCK_START_PCT and pct >= LOCK_START_PCT:
            lock = pos["entry"] + risk * LOCK_PCT / RISK_PCT * (1 if buy else -1)
            if (buy and lock > pos["sl"]) or (not buy and lock < pos["sl"]):
                pos["sl"] = lock
                notify(f"KÂR KİLİTLENDİ {name}", f"Kâr %{pct:.1f}'e ulaştı. SL {f(lock)} seviyesine çekilsin (en az %{LOCK_PCT:.0f} kâr).", 4, ["lock"])
        elif BE_PCT and pct >= BE_PCT and not pos["be"]:
            pos["be"] = True
            if (buy and pos["entry"] > pos["sl"]) or (not buy and pos["entry"] < pos["sl"]):
                pos["sl"] = pos["entry"]
                notify(f"BAŞABAŞA ÇEK {name}", f"Kâr %{pct:.1f}'e ulaştı. SL'yi giriş fiyatına ({f(pos['entry'])}) çek.", 3, ["shield"])
        pos["checked"] = c["t"]
    pos["checked"] = candles[-1]["t"]


def handle_signal(state, name, candles):
    if len(candles) <= STRENGTH:
        return
    last = state["last_signal"].get(name)
    if last is None:                                 # ilk çalışma: eski sinyalleri bildirme
        state["last_signal"][name] = candles[-1 - STRENGTH]["t"]
        return
    sig = swing(candles)
    if not sig:
        return
    kind, price, t = sig
    if t <= last:                                    # zaten bildirildi
        return
    state["last_signal"][name] = t
    a = atr(candles)
    close = candles[-1]["c"]
    pos = state["pos"].get(name)
    want = "BUY" if kind == "LOW" else "SELL"

    if pos and pos["side"] != want:                  # ters sinyal: kârdaysa kapat
        pct = pnl_pct(pos, close)
        if pct >= MIN_EXIT_PCT:
            close_pos(state, name, pos, close, "Ters sinyal geldi, kârdayken kapatman önerilir.")
            pos = None
    if pos or a is None:
        return

    if want == "BUY":
        sl = price - a * ATR_BUF
        risk = close - sl
        tp = close + risk * TARGET_PCT / RISK_PCT
    else:
        sl = price + a * ATR_BUF
        risk = sl - close
        tp = close - risk * TARGET_PCT / RISK_PCT
    if risk <= 0:
        return
    if risk / close * 100 < MIN_SL_PCT:               # SL çok yakın: kaldıraç 15 ile %3 risk alınamaz
        print(f"{name}: SL çok yakın (%{risk / close * 100:.2f}), sinyal atlandı.")
        return
    state["pos"][name] = dict(side=want, entry=close, sl=sl, sl0=sl, tp=tp, be=False, checked=candles[-1]["t"])
    word = "AL (dip)" if want == "BUY" else "SAT (tepe)"
    notify(f"{word} {name}",
           f"Fiyat: {f(close)}\nSL: {f(sl)}\nTP: {f(tp)}\n"
           f"Zarar %{RISK_PCT:.0f} / Hedef %{TARGET_PCT:.0f} (bakiyeye göre)\n"
           f"Sinyal dipten/tepeden {STRENGTH} mum sonra gelir, girmeden fiyatı kontrol et.",
           5, ["green_circle" if want == "BUY" else "red_circle"])


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8")), False
    return {"pos": {}, "last_signal": {}, "stats": {"win": 0, "loss": 0, "net": 0.0}}, True


def main():
    state, first = load_state()
    before = json.dumps(state, sort_keys=True)
    for name, pair in SYMBOLS.items():
        try:
            candles = fetch_candles(pair)
            track_position(state, name, candles)
            handle_signal(state, name, candles)
        except Exception as e:
            print(f"{name} hata: {e}")
    if first:
        notify("SinyalBot çalışıyor", "Kurulum tamam. Yeni dip/tepe sinyallerinde bildirim gelecek.", 3, ["white_check_mark"])
    if json.dumps(state, sort_keys=True) != before or first:
        STATE_FILE.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
