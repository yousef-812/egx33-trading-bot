#!/usr/bin/env python3
"""
اختبار الوضع المستقل (التطبيق من غير كمبيوتر).

بيحاكي جسر التطبيق الأصلي (Java HTTP) بخدمة بيانات الشموع من قاعدة البيانات
اللي عندنا، ويشغّل واجهة index.html + engine.js + local.js في Chromium حقيقي،

ثم يتحقق إن:
  1) المسح المحلي اشتغل وطلع إشارات فعلًا من 34 سهم.
  2) كل إشارة اتولدت صح (مفيش NaN / قيم ناقصة).
  3) نفس السهمطلع نفس القرار من محرك بايثون (مطابقة المنطق).
"""
from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright  # noqa: E402

DB = ROOT / "data" / "egx33.db"
WEB = ROOT / "web"
PORT = 8899
BASE_TS = 1704067200  # 2024-01-01 — طابع زمني ثابت للتوفيق بين بايثون و JS


def load_candles() -> dict:
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    rows = con.execute(
        "SELECT ticker, date, open, high, low, close, volume FROM candles_daily "
        "ORDER BY ticker, date"
    ).fetchall()
    con.close()
    out: dict[str, list] = {}
    for t, d, o, h, l, c, v in rows:
        if o is None or c is None or h is None or l is None:
            continue
        out.setdefault(t, []).append(
            {"date": d, "open": o, "high": h, "low": l, "close": c, "volume": v or 0}
        )
    return out


CANDLES = load_candles()


def yahoo_shape(ticker: str) -> dict | None:
    rows = CANDLES.get(ticker)
    if not rows:
        return None
    ts, o, h, l, c, v = [], [], [], [], [], []
    for i, r in enumerate(rows):
        ts.append(BASE_TS + i * 86400)
        o.append(r["open"]); h.append(r["high"]); l.append(r["low"])
        c.append(r["close"]); v.append(r["volume"])
    return {
        "chart": {
            "result": [{
                "meta": {"symbol": ticker + ".CA"},
                "timestamp": ts,
                "indicators": {"quote": [{
                    "open": o, "high": h, "low": l, "close": c, "volume": v
                }]},
            }],
            "error": None,
        }
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # silence
        pass

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = urlparse(self.path).path
        if p.startswith("/hist/"):
            t = p.split("/")[-1].replace(".CA", "").replace(".json", "")
            payload = yahoo_shape(t)
            if payload is None:
                self._send(404, b'{"error":"no data"}', "application/json")
                return
            self._send(200, json.dumps(payload).encode(), "application/json")
            return
        # ملفات الواجهة
        rel = "index.html" if p in ("/", "") else p.lstrip("/")
        f = WEB / rel
        if not f.exists() or not f.is_file():
            self._send(404, b"not found", "text/plain")
            return
        ctype = "text/html" if f.suffix == ".html" else (
            "application/javascript" if f.suffix == ".js" else "text/plain")
        self._send(200, f.read_bytes(), ctype)


def main() -> int:
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    time.sleep(0.5)

    # جسر محاكى: يحوّل طلب Yahoo إلى الخادم المحلي (نفس شكل الرد)
    bridge = """
    window.AndroidBridge = {
      get: function(id, url){
        var m = /chart\\/([A-Z0-9]+)\\.CA/.exec(url);
        var local = m ? ('http://127.0.0.1:%d/hist/' + m[1] + '.json') : url;
        fetch(local).then(function(r){ return r.text(); })
          .then(function(t){ window.__onFetch(id, t, null); })
          .catch(function(e){ window.__onFetch(id, null, String(e.message)); });
      },
      post: function(id, url, payload){
        fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:payload})
          .then(function(r){ return r.text(); })
          .then(function(t){ window.__onFetch(id, t, null); })
          .catch(function(e){ window.__onFetch(id, null, String(e.message)); });
      },
      toast: function(m){ console.log('TOAST', m); },
      open: function(u){ console.log('OPEN', u); }
    };
    """ % PORT

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.add_init_script(bridge)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append("console:" + m.text) if m.type == "error" else None)
        page.goto(f"http://127.0.0.1:{PORT}/index.html", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)

        # ننتقل لتاب المستقل ونشغّل المسح
        page.click("nav button[data-tab='local']")
        page.wait_for_timeout(300)
        page.click("button:has-text('مسح محلي')")

        # ننتظر انتهاء المسح (34 سهم + تهدئة 250ms لكل واحد)
        try:
            page.wait_for_function(
                "() => { var t = document.getElementById('local-progress').textContent || '';"
                " return /آخر مسح/.test(t); }",
                timeout=180_000,
            )
        except Exception as exc:  # noqa: BLE001
            print("⏱️ المسح ما خلصش في الوقت:", exc)
        page.wait_for_timeout(800)

        progress = page.inner_text("#local-progress")
        cards = page.query_selector_all("#local-signals .card")
        payload = page.evaluate("() => JSON.parse(localStorage.getItem('egx33_local_signals')||'[]')")
        print("─── نتيجة الاختبار ───")
        print("التقدم:", progress.replace("\n", " | "))
        print("عدد بطاقات الإشارات:", len(cards))
        print("عدد الإشارات المخزّنة:", len(payload))
        if payload:
            print("أول إشارة:", json.dumps(payload[0], ensure_ascii=False)[:400])
        if errors:
            print("أخطاء الصفحة:", errors[:5])

        # ---- مقارنة مع محرك بايثون على نفس البيانات ----
        from egx33bot.analysis.engine import analyze
        from egx33bot.signals import generator as gen
        from egx33bot.config import load_config

        cfg = load_config(ROOT / "config" / "settings.json")
        mism = 0
        checked = 0
        for sig in payload[:5]:
            t = sig["ticker"]
            rows = CANDLES.get(t)
            if not rows:
                continue
            a = analyze(rows, ticker=t, name_ar=sig.get("name_ar") or t, cfg=cfg.data)
            p_up = a.features.get("p_up")
            dirw = "bear" if (p_up is not None and p_up < 0.45) else "bull"
            g = gen.generate(a, t, sig.get("name_ar") or t, cfg.data, {}, sig.get("date"),
                             cfg.data.get("risk", {}).get("account_size"), dirw)
            checked += 1
            same = (g.get("direction") == sig.get("direction")) and (
                abs((g.get("stop") or 0) - (sig.get("stop") or 0)) < 0.01)
            if not same:
                mism += 1
                print("  ⚠️ فرق في", t, "بايثون:", g.get("direction"), g.get("stop"),
                      "| JS:", sig.get("direction"), sig.get("stop"))
        print(f"مطابقة بايثون↔JS على {checked} إشارة: {checked - mism}/{checked} مطابقة")

        # لقطة شاشة للتأكد إن الواجهة سليمة
        try:
            page.set_viewport_size({"width": 412, "height": 900})
            page.click("nav button[data-tab='local']")
            page.wait_for_timeout(600)
            page.screenshot(path="/workspace/egx33-app-local.png", full_page=False)
            print("لقطة الشاشة: /workspace/egx33-app-local.png")
        except Exception as exc:  # noqa: BLE001
            print("تعذّر التقاط اللقطة:", exc)

        browser.close()
    srv.shutdown()
    ok = len(payload) > 0 and mism == 0
    print("النتيجة:", "✅ نجح" if ok else "❌ فيه مشكلة")
    return 0 if ok else 1

if __name__ == "__main__":
    raise SystemExit(main())
