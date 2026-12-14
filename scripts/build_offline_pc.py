#!/usr/bin/env python3
"""
يبني نسخة الكمبيوتر «ملف واحد» تشتغل بضغطة واحدة:
EGX33-PC-Offline.html — كل حاجة (محرك JS + الواجهة + بيانات 5 سنوات) في ملف واحد.

- بيشتغل من غير Python و من غير إنترنت (البيانات مدمجة).
- نفس محرك EGX33 بايثون (نسخة JS المطابقة 1:1).
- التحديث: python3 scripts/build_offline_pc.py
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DB = ROOT / "data" / "egx33.db"
OUT = ROOT / "pc" / "EGX33-PC-Offline.html"


def r(x, nd=4):
    if x is None:
        return None
    try:
        return round(float(x), nd)
    except (TypeError, ValueError):
        return None


def main() -> int:
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    rows = con.execute(
        "SELECT ticker, date, open, high, low, close, volume FROM candles_daily "
        "ORDER BY ticker, date"
    ).fetchall()
    con.close()

    data: dict[str, list] = {}
    for t, d, o, h, l, c, v in rows:
        if o is None or c is None or h is None or l is None:
            continue
        data.setdefault(t, []).append([d, r(o), r(h), r(l), r(c), r(v or 0, 0)])

    cfg = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))
    # إعدادات المحرك فقط (مش الإعدادات الكاملة)
    engine_cfg = {k: cfg.get(k) for k in
                  ("indicators", "structure", "elliott", "forecast", "liquidity", "signals", "risk")}

    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    engine_js = (ROOT / "web" / "engine.js").read_text(encoding="utf-8")
    local_js = (ROOT / "web" / "local.js").read_text(encoding="utf-8")

    loader = """<script>
/* تحميل محرك JS والوضع المستقل:
   - داخل التطبيق (file://)  → من أصول التطبيق: engine.js / local.js
   - من السيرفر (http://IP:8765) → من /static/                          */
(function(){
  var base = (location.protocol === 'file:') ? '' : '/static/';
  document.write('<scr' + 'ipt src="' + base + 'engine.js"><\\/scr' + 'ipt>');
  document.write('<scr' + 'ipt src="' + base + 'local.js"><\\/scr' + 'ipt>');
})();
</script>"""

    if loader not in index_html:
        print("⚠️  بلوك تحميل السكربتات اتغيّر — راجع web/index.html")
        return 2

    def safe(js: str) -> str:
        return js.replace("</script", "<\\/script").replace("<!--", "<\\!--")

    compact = {t: rows_ for t, rows_ in data.items()}
    payload = {
        "meta": {
            "built_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
            "latest_bar": max((rr[0] for rows_ in compact.values() for rr in rows_), default=""),
            "tickers": len(compact),
            "candles": sum(len(v) for v in compact.values()),
        },
        "cfg": engine_cfg,
        "data": compact,
    }

    head = (
        "<!DOCTYPE html>\n<html lang=\"ar\" dir=\"rtl\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<title>محترف تداول EGX33 - الشريعة — نسخة الكمبيوتر (أوفلاين)</title>\n"
    )
    # خد الـ<style> والـ<body> من index.html الأصلي
    style = index_html[index_html.index("<style>"):index_html.index("</style>") + 8]
    body = index_html[index_html.index("<body>"):index_html.index("</body>")]

    html = (
        head
        + style + "\n</head>\n"
        + body.replace(
            loader,
            "<script>\n"
            "window.EGX33_OFFLINE = true;\n"
            "window.EGX33_EMBEDDED_META = " + json.dumps(payload["meta"], ensure_ascii=False) + ";\n"
            "window.EGX33_EMBEDDED_CFG = " + json.dumps(payload["cfg"], ensure_ascii=False) + ";\n"
            "window.EGX33_EMBEDDED_DATA = " + json.dumps(payload["data"], ensure_ascii=False,
                                                        separators=(",", ":")) + ";\n"
            "(function(){var D=window.EGX33_EMBEDDED_DATA;for(var k in D){"
            "D[k]=D[k].map(function(r){return {date:r[0],open:r[1],high:r[2],low:r[3],"
            "close:r[4],volume:r[5]};});}})();\n"
            "</script>\n"
            + "<script>\n" + safe(engine_js) + "\n</script>\n"
            + "<script>\n" + safe(local_js) + "\n</script>",
        )
    )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(html, encoding="utf-8")
    size = OUT.stat().st_size
    print(f"✅ {OUT.name} — {size/1024/1024:.2f} MB · "
          f"{len(compact)} سهم · {payload['meta']['candles']:,} شمعة · "
          f"آخر تحديث {payload['meta']['latest_bar']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
