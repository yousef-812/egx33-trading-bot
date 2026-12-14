#!/usr/bin/env bash
# بناء APK لتطبيق "محترف تداول EGX33 - الشريعة" (من غير Gradle / Android Studio)
# المتطلبات: JDK 11+ + build-tools 34 + android.jar (platform 32+)
# التوقيع: android/egx33bot.keystore — كلمة السر في android/.ks.pass (gitignored،
# نسختها الآمنة في الـvault). ما تتحطش في git ولا في الشات.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SDK="${ANDROID_SDK:-/tmp/androidsdk}"
BT="$SDK/android-14"
PLATFORM="$SDK/platforms/android-34"
OUT="$HERE/build"
APK_NAME="egx33-app.apk"
KS="$HERE/egx33bot.keystore"
KSPW="$HERE/.ks.pass"
VCODE=16
VNAME=2.0.11

if [ ! -x "$BT/aapt2" ]; then
  echo "❌ build-tools مش موجودة: $BT (غيّر ANDROID_SDK)" >&2
  exit 1
fi
if [ ! -f "$KS" ] || [ ! -f "$KSPW" ]; then
  echo "❌ الـkeystore أو ملف كلمة السر مش موجود — شغّل make_keystore.sh الأول" >&2
  exit 1
fi

echo "▸ تنظيف"
rm -rf "$OUT"; mkdir -p "$OUT/res" "$OUT/classes" "$OUT/dex" "$OUT/gen"

echo "▸ 1/6 aapt2 compile"
"$BT/aapt2" compile --dir "$HERE/res" -o "$OUT/res/res.zip"

echo "▸ 2/6 aapt2 link"
"$BT/aapt2" link \
  -o "$OUT/base.apk" \
  -I "$PLATFORM/android.jar" \
  --manifest "$HERE/AndroidManifest.xml" \
  -A "$HERE/assets" \
  --java "$OUT/gen" \
  --min-sdk-version 26 \
  --target-sdk-version 34 \
  --version-code "$VCODE" \
  --version-name "$VNAME" \
  "$OUT/res/res.zip"

echo "▸ 3/6 javac"
javac -source 8 -target 8 -nowarn -encoding UTF-8 \
  -bootclasspath "$PLATFORM/android.jar" \
  -classpath "$PLATFORM/android.jar" \
  -d "$OUT/classes" \
  "$HERE/java/com/egx33/bot/MainActivity.java"

echo "▸ 4/6 d8"
"$BT/d8" --lib "$PLATFORM/android.jar" --min-api 26 --release \
  --output "$OUT/dex" \
  "$OUT/classes/com/egx33/bot/"*.class

echo "▸ 5/6 تجميع + محاذاة + توقيع"
( cd "$OUT/dex" && zip -q -X "$OUT/base.apk" classes.dex )
"$BT/zipalign" -f -p 4 "$OUT/base.apk" "$OUT/aligned.apk"
"$BT/apksigner" sign \
  --ks "$KS" --ks-pass "file:$KSPW" \
  --v1-signing-enabled true --v2-signing-enabled true --v3-signing-enabled true \
  --out "$HERE/$APK_NAME" "$OUT/aligned.apk"

echo "▸ 6/6 التحقق"
"$BT/apksigner" verify --print-certs "$HERE/$APK_NAME" | head -6

echo ""
echo "✅ تم: $HERE/$APK_NAME"
ls -lh "$HERE/$APK_NAME"
