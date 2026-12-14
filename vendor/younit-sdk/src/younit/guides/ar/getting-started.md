<div dir="rtl">

# البدء مع Younit

> مترجم من [الدليل الإنجليزي](../en/getting-started.md). إذا اختلفت النسختان، فالنسخة الإنجليزية هي الصحيحة.

Younit هي واجهة التداول البرمجية (API) من EFG Hermes للتداول في البورصة المصرية (EGX، بما فيها بورصة النيل NILEX). الأسعار بالجنيه المصري، وكل المواعيد بتوقيت القاهرة. يأخذك هذا الدليل من البداية حتى أول سعر وأول أمر.

## ما تحتاجه

- **حساب EFG Hermes ONE** مفعّل عليه Younit.
- **رقم التداول (Trading ID) ومفتاح API** من صفحة مفاتيح Younit على موقع EFG ONE.
- **Python 3.11 أو أحدث**، أو أداة [uv](https://github.com/astral-sh/uv) التي تثبّت Python بنفسها.
- **لإرسال الأوامر:** جهاز Windows 10 أو 11 فيه شريحة أمان TPM 2.0. بيانات السوق تعمل على أي جهاز. راجع [إعداد التداول](../en/trading-setup.md).

## 1. احصل على رقم التداول ومفتاح API

من موقع EFG ONE افتح صفحة **Younit API Key** وأنشئ مفتاحًا.

- **رقم التداول ليس رقم حسابك ولا رقم العميل.** انسخه من صفحة المفاتيح نفسها. استخدام رقم خاطئ هو أكثر سبب شائع لفشل أول تسجيل دخول.
- **مفاتيح API تنتهي بعد 7 أيام من إنشائها.** عند انتهاء المفتاح أنشئ مفتاحًا جديدًا من الصفحة نفسها.
- **تعامل مع المفتاح ككلمة سر.** لا تشاركه ولا تلصقه في محادثات ولا ترفعه على Git.

## 2. ثبّت الـ SDK

ثبّت uv، ثم نزّل الـ SDK وثبّته:

</div>

```bash
# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

git clone https://github.com/efg-hermes-younit/younit-python.git
cd younit-python
uv sync
```

<div dir="rtl">

## 3. أضف بياناتك

انسخ ملف القالب واكتب فيه القيمتين:

</div>

```bash
cp .env.example .env
```

```dotenv
TRADING_ID=your-trading-id
API_KEY=your-api-key
```

<div dir="rtl">

ملف `.env` لا يُرفع على Git، فيبقى على جهازك فقط.

## 4. أول سعر

</div>

```python
from younit import Client

with Client() as client:
    quote = client.quote("COMI")
    print(quote)
    print("Market:", client.market_status())
```

<div dir="rtl">

شغّله بالأمر `uv run python first_price.py`. إذا ظهر السعر فتسجيل الدخول يعمل.

## 5. أول أمر

أول أمر ترسله **يسجّل جهازك** أيضًا: يظهر طلب صلاحية المسؤول (Administrator) من Windows مرة واحدة، فاختر **Yes**. بعدها تُوقَّع الأوامر تلقائيًا. التفاصيل في [إعداد التداول](../en/trading-setup.md).

ابدأ بكمية صغيرة، بأمر محدد السعر (Limit) أقل بكثير من سعر السوق حتى لا يُنفَّذ، ثم ألغِه:

</div>

```python
from younit import Client

with Client() as client:
    last = client.live_price("COMI").last
    order = client.buy_limit("COMI", qty=1, price=round(last * 0.95, 2))
    print(order)
    print("Cancelled:", client.cancel_order(order.order_id))
```

<div dir="rtl">

السوق مفتوح **من الأحد إلى الخميس، من 10:00 حتى 14:30 بتوقيت القاهرة**.

## تدرّب بدون أموال حقيقية

فعّل [التداول الورقي](../en/paper-trading.md) بكتابة `EFG_PAPER_TRADING=true` في ملف `.env`. يعمل كودك كما هو بأسعار السوق الحقيقية، لكن الأوامر والرصيد والمراكز محاكاة على جهازك ولا يُرسَل أي أمر.

## الخطوات التالية

| اقرأ | متى |
|---|---|
| [الممارسات الجيدة](../en/good-practices.md) | قبل أن تكتب حلقة تكرار أو خوارزمية |
| [حدود الاستخدام](rate-limits.md) | لتعرف عدد الطلبات المسموح بها |
| [بيانات السوق](../en/market-data.md) | الأسعار والبث المباشر والشموع وسجل الصفقات |
| [الأوامر](../en/orders.md) | أنواع الأوامر وحالتها والتعديل والإلغاء |
| [الأخطاء وحلولها](errors-and-fixes.md) | عندما يحدث خطأ |
| [استخدام Younit مع الذكاء الاصطناعي](../en/mcp-setup.md) | للتداول والبحث من خلال Claude Desktop |
| [التداول العادل](../en/fair-trading.md) | قبل تشغيل خوارزمية على حساب حقيقي |

في مجلد `examples` سكربت قصير لكل مهمة تقريبًا (من `examples/01_quote.py` إلى `examples/19_streaming_trades.py`).

الأسئلة: [support@younit.io](mailto:support@younit.io)

</div>
