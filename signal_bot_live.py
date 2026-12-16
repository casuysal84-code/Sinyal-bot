"""
SinyalBot CANLI - Fiyata her 5 saniyede bakar.
signal_bot.py ile AYNI klasörde olmalı. Bilgisayarda baslat.bat ile çalıştırılır.
Bu bot XM hesabına bağlanmaz, işlem açmaz. Sinyal ve kağıt üzerinde kâr/zarar bildirir.
"""
import json
import os
import time
import urllib.request
from pathlib import Path

# Konu adı: önce konu.txt dosyasına, yoksa NTFY_TOPIC ortam değişkenine bakar
_konu = Path(__file__).with_name("konu.txt")
if _konu.exists() and not os.environ.get("NTFY_TOPIC"):
    os.environ["NTFY_TOPIC"] = _konu.read_text(encoding="utf-8").strip()

import signal_bot as sb

# ======================= AYARLAR =======================
sb.INTERVAL = 5          # mum süresi (dakika): 1, 5, 15, 30, 60 olabilir
sb.STRENGTH = 3          # dip/tepe onayı için sol-sağ mum sayısı (5 dk x 3 = ~15 dk gecikme)
POLL_SEC     = 5         # fiyat kontrol aralığı (saniye)
CANDLE_SEC   = 20        # yeni sinyal için mum kontrol aralığı (saniye)
HEARTBEAT_SEC = 6 * 3600 # "bot çalışıyor" mesajı aralığı
# =======================================================


def fetch_price(pair):
    url = f"https://api.kraken.com/0/public/Ticker?pair={pair}"
    req = urllib.request.Request(url, headers={"User-Agent": "signal-bot"})
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.load(r)
    if data.get("error"):
        raise RuntimeError(data["error"])
    res = data["result"]
    return float(res[next(iter(res))]["c"][0])      # son işlem fiyatı


def live_check(state, name, price):
    """Açık pozisyonu anlık fiyata göre kontrol eder (SL, TP, başabaş, kâr kilidi)."""
    pos = state["pos"].get(name)
    if not pos:
        return
    buy = pos["side"] == "BUY"
    if (buy and price <= pos["sl"]) or (not buy and price >= pos["sl"]):
        reason = ("Zarar kes (SL) seviyesine gelindi." if pos["sl"] == pos["sl0"]
                  else "Korunan seviyeye (SL) geri dönüldü.")
        sb.close_pos(state, name, pos, price, reason)
        return
    if (buy and price >= pos["tp"]) or (not buy and price <= pos["tp"]):
        sb.close_pos(state, name, pos, price, f"Hedefe (%{sb.TARGET_PCT:.0f}) ulaşıldı.")
        return
    pct = sb.pnl_pct(pos, price)
    risk = abs(pos["entry"] - pos["sl0"])
    if sb.LOCK_START_PCT and pct >= sb.LOCK_START_PCT:
        lock = pos["entry"] + risk * sb.LOCK_PCT / sb.RISK_PCT * (1 if buy else -1)
        if (buy and lock > pos["sl"]) or (not buy and lock < pos["sl"]):
            pos["sl"] = lock
            sb.notify(f"KÂR KİLİTLENDİ {name}",
                      f"Kâr %{pct:.1f}'e ulaştı. SL {sb.f(lock)} seviyesine çekilsin (en az %{sb.LOCK_PCT:.0f} kâr).",
                      4, ["lock"])
    elif sb.BE_PCT and pct >= sb.BE_PCT and not pos["be"]:
        pos["be"] = True
        if (buy and pos["entry"] > pos["sl"]) or (not buy and pos["entry"] < pos["sl"]):
            pos["sl"] = pos["entry"]
            sb.notify(f"BAŞABAŞA ÇEK {name}",
                      f"Kâr %{pct:.1f}'e ulaştı. SL'yi giriş fiyatına ({sb.f(pos['entry'])}) çek.",
                      3, ["shield"])


def main():
    state, first = sb.load_state()
    sb.notify("SinyalBot CANLI başladı",
              f"{sb.INTERVAL} dk mum, {POLL_SEC} sn fiyat kontrolü. Semboller: {', '.join(sb.SYMBOLS)}",
              3, ["white_check_mark"])
    last_candle = 0.0
    last_beat = time.time()
    prices = {}
    while True:
        t0 = time.time()
        before = json.dumps(state, sort_keys=True)
        for name, pair in sb.SYMBOLS.items():
            try:
                prices[name] = fetch_price(pair)
                live_check(state, name, prices[name])
            except Exception as e:
                print(f"{name} fiyat hatası: {e}")
        if t0 - last_candle >= CANDLE_SEC:
            last_candle = t0
            for name, pair in sb.SYMBOLS.items():
                try:
                    sb.handle_signal(state, name, sb.fetch_candles(pair))
                except Exception as e:
                    print(f"{name} mum hatası: {e}")
        if t0 - last_beat >= HEARTBEAT_SEC:
            last_beat = t0
            sb.notify("Bot çalışıyor", "\n".join(f"{n}: {sb.f(p)}" for n, p in prices.items()), 2, ["heartbeat"])
        if json.dumps(state, sort_keys=True) != before:
            sb.STATE_FILE.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")
        time.sleep(max(0.0, POLL_SEC - (time.time() - t0)))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Durduruldu.")
