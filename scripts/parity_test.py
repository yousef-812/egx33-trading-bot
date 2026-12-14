"""اختبار تطابق: محرك JavaScript (نسخة الأندرويد) مقابل محرك Python.

بيشغّل نفس البيانات في المحركين ويقارن الأرقام. أي اختلاف > 0.01% = فشل.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from egx33bot.analysis.engine import analyze  # noqa: E402
from egx33bot.config import load_config  # noqa: E402
from egx33bot.signals import generator as gen  # noqa: E402

NODE_SCRIPT = r"""
const fs = require('fs');
const path = process.argv[2];
const E = require(path);
const input = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const out = [];
for (const item of input) {
  const a = E.analyze(item.candles, item.ticker, item.name, item.cfg);
  const dir = (a.features.p_up !== null && a.features.p_up < 0.45) ? 'bear' : 'bull';
  const g = E.generate(a, item.ticker, item.name, item.cfg, {}, item.session, item.account, dir);
  out.push({
    ticker: item.ticker,
    ind: a.ind,
    patterns: { bull: a.patterns.bullish.map(p => p.key), bear: a.patterns.bearish.map(p => p.key) },
    nearest_support: a.levels.nearest_support ? a.levels.nearest_support.price : null,
    nearest_resistance: a.levels.nearest_resistance ? a.levels.nearest_resistance.price : null,
    supports: a.levels.supports.map(s => s.price),
    resistances: a.levels.resistances.map(s => s.price),
    elliott: { phase: a.elliott.phase, direction: a.elliott.direction, target: a.elliott.target },
    p_up: a.forecast.p_up,
    adtv: a.liquidity.adtv,
    ok: g.ok,
    reason: g.reason || '',
    score: g.score,
    rr: g.rr,
    entry_low: g.entry_low, entry_high: g.entry_high, entry_ref: g.entry_ref,
    target1: g.target1, target2: g.target2, stop: g.stop,
    shares: g.position ? g.position.shares : 0,
    fingerprint: g.fingerprint,
    tools: g.tools
  });
}
fs.writeFileSync(process.argv[4], JSON.stringify(out));
"""


def close(a: Any, b: Any, tol: float = 1e-4) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    try:
        fa, fb = float(a), float(b)
    except Exception:
        return a == b
    if fa == fb:
        return True
    return abs(fa - fb) <= max(abs(fa), abs(fb)) * tol + 1e-9


def run_parity(tickers: List[str], limit: int = 400) -> Dict[str, Any]:
    cfg = load_config(ROOT / "config" / "settings.json")
    from egx33bot.store import Store
    store = Store(cfg.path_for("db"))
    from egx33bot.universe import load_universe
    stocks, _ = load_universe(cfg)
    names = {s.ticker: (s.name_ar or s.ticker) for s in stocks}

    items = []
    for t in tickers:
        rows = store.daily(t, limit=limit)
        if len(rows) < 150:
            continue
        items.append({
            "ticker": t, "name": names.get(t, t),
            "candles": [{"date": r["date"], "open": r["open"], "high": r["high"],
                         "low": r["low"], "close": r["close"], "volume": r["volume"] or 0}
                        for r in rows],
            "cfg": cfg.data, "session": rows[-1]["date"], "account": 653280.0,
        })
    if not items:
        return {"ok": False, "error": "no data"}

    with tempfile.TemporaryDirectory() as tmp:
        tmpp = Path(tmp)
        inp = tmpp / "in.json"
        outp = tmpp / "out.json"
        script = tmpp / "run.js"
        inp.write_text(json.dumps(items), encoding="utf-8")
        script.write_text(NODE_SCRIPT, encoding="utf-8")
        res = subprocess.run(
            ["node", str(script), str(ROOT / "web" / "engine.js"), str(inp), str(outp)],
            capture_output=True, text=True, timeout=180,
        )
        if res.returncode != 0:
            return {"ok": False, "error": res.stderr[-800:]}
        js_out = json.loads(outp.read_text(encoding="utf-8"))

    diffs = []
    for item, js in zip(items, js_out):
        a = analyze(item["candles"], ticker=item["ticker"], name_ar=item["name"], cfg=cfg.data)
        direction = "bear" if (a.features.get("p_up") is not None and a.features["p_up"] < 0.45) else "bull"
        py = gen.generate(a, item["ticker"], item["name"], cfg.data, {}, item["session"],
                           653280.0, direction)
        py_d = {
            "ind": {k: v for k, v in a.ind.items()},
            "patterns": {"bull": [p.key for p in a.patterns["bullish"]],
                         "bear": [p.key for p in a.patterns["bearish"]]},
            "nearest_support": a.levels["nearest_support"]["price"] if a.levels.get("nearest_support") else None,
            "nearest_resistance": a.levels["nearest_resistance"]["price"] if a.levels.get("nearest_resistance") else None,
            "elliott": {"phase": a.elliott["phase"], "direction": a.elliott["direction"], "target": a.elliott["target"]},
            "p_up": a.forecast["p_up"],
            "adtv": a.liquidity["adtv"],
            "ok": py.get("ok"), "reason": py.get("reason", ""),
            "score": py.get("score"), "rr": py.get("rr"),
            "entry_low": py.get("entry_low"), "entry_high": py.get("entry_high"),
            "entry_ref": py.get("entry_ref"), "target1": py.get("target1"),
            "target2": py.get("target2"), "stop": py.get("stop"),
            "shares": (py.get("position") or {}).get("shares", 0),
            "fingerprint": py.get("fingerprint"), "tools": py.get("tools"),
        }
        for key in ("ma20", "ma50", "ma200", "rsi14", "macd_hist", "atr"):
            if not close(py_d["ind"].get(key), js["ind"].get(key)):
                diffs.append({"ticker": item["ticker"], "field": "ind." + key,
                              "py": py_d["ind"].get(key), "js": js["ind"].get(key)})
        if py_d["patterns"] != js["patterns"]:
            diffs.append({"ticker": item["ticker"], "field": "patterns",
                          "py": py_d["patterns"], "js": js["patterns"]})
        for key in ("nearest_support", "nearest_resistance", "p_up", "adtv",
                    "entry_low", "entry_high", "entry_ref", "target1", "target2",
                    "stop", "rr", "score", "shares"):
            if not close(py_d.get(key), js.get(key)):
                diffs.append({"ticker": item["ticker"], "field": key,
                              "py": py_d.get(key), "js": js.get(key)})
        if py_d["ok"] != js["ok"]:
            diffs.append({"ticker": item["ticker"], "field": "decision",
                          "py": py_d["ok"], "js": js["ok"], "py_reason": py_d["reason"], "js_reason": js["reason"]})
        if py_d["ok"] and py_d["fingerprint"] != js["fingerprint"]:
            diffs.append({"ticker": item["ticker"], "field": "fingerprint",
                          "py": py_d["fingerprint"], "js": js["fingerprint"]})
        if py_d["elliott"]["phase"] != js["elliott"]["phase"]:
            diffs.append({"ticker": item["ticker"], "field": "elliott.phase",
                          "py": py_d["elliott"]["phase"], "js": js["elliott"]["phase"]})

    return {"ok": not diffs, "diffs": diffs, "checked": len(items),
            "signals_py": sum(1 for x in js_out if x["ok"]),
            "signals_js": sum(1 for x in js_out if x["ok"])}


if __name__ == "__main__":
    tickers = sys.argv[1:] or ["ETEL", "TMGH", "ORHD", "EFID", "PHDC", "MASR", "JUFO", "ICFC"]
    res = run_parity(tickers)
    print(json.dumps(res, ensure_ascii=False, indent=1)[:4000])
    sys.exit(0 if res.get("ok") else 1)
