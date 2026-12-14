#!/usr/bin/env python3
"""
اختبار نسخة الكمبيوتر:
  (أ) EGX33-PC-Offline.html — ملف واحد: يفتح بضغطة، يشتغل أوفلاين، ويطلع إشارات.
  (ب) السيرفر + الواجهة من http://127.0.0.1:8765/ — محرّك JS و local.js بيتحملوا صح،
      و /api/scan شغال، و CORS بيمنع أي موقع خارجي يوافق على إشارة.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright  # noqa: E402

PORT = 8765
OFFLINE = ROOT / "pc" / "EGX33-PC-Offline.html"


def wait_port(url: str, timeout: float = 40) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urlopen(url, timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(1)
    return False


def part_a() -> bool:
    print("─── (أ) نسخة الملف الواحد أوفلاين ───")
    if not OFFLINE.exists():
        print("❌ الملف مش موجود:", OFFLINE)
        return False
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        page = b.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(OFFICE_URL := OFFLINE.as_uri())
        page.wait_for_timeout(1200)
        active = page.eval_on_selector("nav button.active", "e => e.getAttribute('data-tab')")
        print("التبويب النشط عند الفتح:", active)
        page.click("button:has-text('مسح محلي')")
        page.wait_for_function(
            "() => /آخر مسح/.test(document.getElementById('local-progress').textContent||'')",
            timeout=120_000)
        page.wait_for_timeout(500)
        prog = page.inner_text("#local-progress")
        cards = page.query_selector_all("#local-signals .card")
        sigs = page.evaluate("() => JSON.parse(localStorage.getItem('egx33_local_signals')||'[]')")
        print("التقدم:", prog.replace("\n", " | "))
        print("عدد الإشارات:", len(cards))
        mode = page.inner_text("#local-mode")
        print("وضع البيانات:", mode)
        page.set_viewport_size({"width": 412, "height": 900})
        page.wait_for_timeout(300)
        page.screenshot(path="/workspace/egx33-pc-offline.png")
        if errors:
            print("أخطاء JS:", errors[:4])
        b.close()
    ok = active == "local" and len(sigs) > 0 and not errors
    print("النتيجة (أ):", "✅" if ok else "❌")
    return ok


def part_b() -> bool:
    print("─── (ب) السيرفر + الواجهة ───")
    proc = subprocess.Popen(
        [sys.executable, "-m", "egx33bot.cli", "serve", "--no-scan"],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    base = f"http://127.0.0.1:{PORT}"
    ok_server = wait_port(base + "/api/status")
    print("السيرفر شغّال:", ok_server)
    if not ok_server:
        proc.terminate()
        return False
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        page = b.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append("console:" + m.text) if m.type == "error" else None)
        page.goto(base + "/", wait_until="networkidle")
        page.wait_for_timeout(1500)
        has_engine = page.evaluate("() => typeof EGX33 !== 'undefined' && typeof EGX33.analyze === 'function'")
        has_local = page.evaluate("() => typeof LOCAL !== 'undefined'")
        print("المحرك EGX33 متاح في الصفحة:", has_engine, "| LOCAL متاح:", has_local)
        print("عدد تبويبات الشريط:", page.eval_on_selector_all("nav button", "els => els.length"))
        page.click("nav button[data-tab='scan']")
        page.wait_for_timeout(1200)
        uni_rows = page.eval_on_selector_all("#uni-table tbody tr", "els => els.length")
        print("صفوف جدول المكونات:", uni_rows)
        page.screenshot(path="/workspace/egx33-pc-server.png")
        if errors:
            print("أخطاء JS:", errors[:4])
        b.close()

    # CORS: موقع خارجي لازم يترفض
    req = Request(base + "/api/approve", data=json.dumps({"id": 1}).encode(),
                  headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
                  method="POST")
    try:
        with urlopen(req, timeout=5) as r:
            code, body = r.status, r.read().decode()[:200]
    except HTTPError as e:
        code, body = e.code, e.read().decode()[:200]
    print("POST من أصل خارجي →", code, body)
    cors_blocked = code == 403

    # نفس الأصل لازم يمر
    req2 = Request(base + "/api/status", headers={"Origin": base})
    with urlopen(req2, timeout=5) as r:
        code2 = r.status
    print("GET من نفس الأصل →", code2)

    proc.terminate()
    try:
        proc.wait(timeout=10)
    except Exception:
        proc.kill()
    ok = has_engine and has_local and uni_rows > 0 and cors_blocked and code2 == 200 and not errors
    print("النتيجة (ب):", "✅" if ok else "❌")
    return ok


if __name__ == "__main__":
    a = part_a()
    b = part_b()
    print("\nالنتيجة النهائية:", "✅ كل حاجة تمام" if (a and b) else "❌ فيه مشكلة")
    raise SystemExit(0 if (a and b) else 1)
