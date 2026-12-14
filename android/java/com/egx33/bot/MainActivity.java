package com.egx33.bot;

import android.annotation.SuppressLint;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.KeyEvent;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.net.Uri;
import android.provider.Settings;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.security.MessageDigest;
import android.webkit.JavascriptInterface;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.app.Activity;
import android.widget.Toast;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.zip.GZIPInputStream;

/**
 * محترف تداول EGX33 - الشريعة — Android shell.
 * WebView UI + native HTTP bridge (no CORS) + اتصال بخادم الروبوت على الشبكة المحلية.
 */
public class MainActivity extends Activity {

    private WebView web;
    private final ExecutorService pool = Executors.newFixedThreadPool(4);
    private final ExecutorService streamPool = Executors.newCachedThreadPool();
    private final ConcurrentHashMap<String, AtomicBoolean> streamCancels = new ConcurrentHashMap<>();
    private final ConcurrentHashMap<String, HttpURLConnection> streamConns = new ConcurrentHashMap<>();
    private final Handler main = new Handler(Looper.getMainLooper());

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setLoadWithOverviewMode(false);
        s.setUseWideViewPort(false);
        s.setBuiltInZoomControls(false);
        s.setSupportZoom(false);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        web.setWebViewClient(new WebViewClient());
        web.addJavascriptInterface(new Bridge(), "AndroidBridge");
        web.setBackgroundColor(0xFF000000);
        setContentView(web);
        web.loadUrl("file:///android_asset/index.html");
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_BACK && web != null && web.canGoBack()) {
            web.goBack();
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            web.destroy();
        }
        for (String id : streamCancels.keySet()) {
            streamCancels.get(id).set(false);
            HttpURLConnection c = streamConns.get(id);
            if (c != null) { try { c.disconnect(); } catch (Exception ignored) {} }
        }
        if (installReceiver != null) { try { unregisterReceiver(installReceiver); } catch (Exception ignored) {} }
        pool.shutdownNow();
        streamPool.shutdownNow();
        super.onDestroy();
    }

    /** JS <-> Java bridge. Every network call happens on a worker thread. */
    public class Bridge {

        @JavascriptInterface
        public void get(final String id, final String url) {
            pool.execute(new Runnable() {
                public void run() {
                    String body = "";
                    String err = null;
                    try {
                        body = http(url, null);
                    } catch (Exception e) {
                        err = String.valueOf(e.getMessage());
                    }
                    deliver(id, body, err);
                }
            });
        }

        @JavascriptInterface
        public void post(final String id, final String url, final String payload) {
            startPost(id, url, payload);
        }

        /**
         * nativePost — يعكس nativeGet (الاسم المطلوب). POST أصلي عبر خيط عامل،
         * ثم يستدعي window.__onFetch عبر deliver بنفس عقد (id, body, err).
         * لا يُنفّذ أي شراء/بيع؛ يمرّر الحمولة فقط (مثل /api/approve، /api/reject، /api/scan).
         */
        @JavascriptInterface
        public void nativePost(final String id, final String url, final String payload) {
            startPost(id, url, payload);
        }

        private void startPost(final String id, final String url, final String payload) {
            pool.execute(new Runnable() {
                public void run() {
                    String body = "";
                    String err = null;
                    try {
                        String p = payload;
                        if (p == null || p.trim().isEmpty()) {
                            p = "{}";
                        }
                        body = http(url, p);
                    } catch (Exception e) {
                        err = String.valueOf(e.getMessage());
                    }
                    deliver(id, body, err);
                }
            });
        }

        @JavascriptInterface
        public void req(final String id, final String method, final String url, final String payload, final String token) {
            pool.execute(new Runnable() {
                public void run() {
                    String out; String err = null;
                    try { out = httpReq(method, url, payload, token); }
                    catch (Exception e) { out = ""; err = String.valueOf(e.getMessage()); }
                    deliver(id, out, err);
                }
            });
        }

        @JavascriptInterface
        public void toast(final String msg) {
            main.post(new Runnable() {
                public void run() {
                    Toast.makeText(MainActivity.this, msg, Toast.LENGTH_SHORT).show();
                }
            });
        }

        @JavascriptInterface
        public void open(final String url) {
            main.post(new Runnable() {
                public void run() {
                    try {
                        android.content.Intent intent = new android.content.Intent(
                                android.content.Intent.ACTION_VIEW, android.net.Uri.parse(url));
                        intent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
                        startActivity(intent);
                    } catch (Exception ignored) {
                    }
                }
            });
        }

        /**
         * اتصال مفتوح (Server-Sent Events) للأسعار اللحظية.
         * يقرأ أحداث SSE على خيط منفصل ويمرّرها لـ window.__onStream(id,event,data).
         */
        @JavascriptInterface
        public void stream(final String id, final String url) {
            AtomicBoolean alive = new AtomicBoolean(true);
            streamCancels.put(id, alive);
            streamPool.execute(new Runnable() {
                public void run() {
                    HttpURLConnection conn = null;
                    try {
                        conn = (HttpURLConnection) new URL(url).openConnection();
                        conn.setConnectTimeout(20000);
                        conn.setReadTimeout(60000);
                        conn.setRequestMethod("GET");
                        conn.setRequestProperty("Accept", "text/event-stream");
                        conn.setRequestProperty("User-Agent", "EGX33-Android-Stream");
                        streamConns.put(id, conn);
                        int code = conn.getResponseCode();
                        if (code >= 400) {
                            deliverStream(id, "error", "{\"message\":\"HTTP " + code + "\"}");
                            return;
                        }
                        InputStream in = conn.getInputStream();
                        BufferedReader br = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8));
                        String event = "message";
                        StringBuilder data = new StringBuilder();
                        String line;
                        while (alive.get() && (line = br.readLine()) != null) {
                            if (line.startsWith("event:")) {
                                event = line.substring(6).trim();
                            } else if (line.startsWith("data:")) {
                                if (data.length() > 0) data.append('\n');
                                data.append(line.substring(5).trim());
                            } else if (line.isEmpty() && data.length() > 0) {
                                deliverStream(id, event, data.toString());
                                data.setLength(0);
                                event = "message";
                            }
                        }
                    } catch (Exception e) {
                        if (alive.get()) {
                            deliverStream(id, "error", "{\"message\":\"" + safeMsg(e.getMessage()) + "\"}");
                        }
                    } finally {
                        streamConns.remove(id);
                        streamCancels.remove(id);
                        if (conn != null) { try { conn.disconnect(); } catch (Exception ignored) {} }
                    }
                }
            });
        }

        @JavascriptInterface
        public void sse(final String id, final String url, final String token) {
            AtomicBoolean alive = new AtomicBoolean(true);
            streamCancels.put(id, alive);
            streamPool.execute(new Runnable() {
                public void run() {
                    HttpURLConnection conn = null;
                    try {
                        conn = (HttpURLConnection) new URL(url).openConnection();
                        conn.setConnectTimeout(20000);
                        conn.setReadTimeout(45000);
                        conn.setRequestMethod("GET");
                        conn.setRequestProperty("Accept", "text/event-stream");
                        if (token != null && !token.isEmpty()) conn.setRequestProperty("X-API-Token", token);
                        conn.setRequestProperty("User-Agent", "EGX33-Android-Stream");
                        streamConns.put(id, conn);
                        int code = conn.getResponseCode();
                        if (code >= 400) {
                            deliverStream(id, "error", "{\"message\":\"HTTP " + code + "\"}");
                            return;
                        }
                        InputStream in = conn.getInputStream();
                        BufferedReader br = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8));
                        String event = "message";
                        StringBuilder data = new StringBuilder();
                        String line;
                        while (alive.get() && (line = br.readLine()) != null) {
                            if (line.startsWith(":")) {
                                deliverStream(id, "ping", "{}");
                            } else if (line.startsWith("event:")) {
                                event = line.substring(6).trim();
                            } else if (line.startsWith("data:")) {
                                if (data.length() > 0) data.append('\n');
                                data.append(line.substring(5).trim());
                            } else if (line.isEmpty() && data.length() > 0) {
                                deliverStream(id, event, data.toString());
                                data.setLength(0);
                                event = "message";
                            }
                        }
                    } catch (Exception e) {
                        if (alive.get()) {
                            deliverStream(id, "error", "{\"message\":\"" + safeMsg(e.getMessage()) + "\"}");
                        }
                    } finally {
                        streamConns.remove(id);
                        streamCancels.remove(id);
                        if (conn != null) { try { conn.disconnect(); } catch (Exception ignored) {} }
                    }
                }
            });
        }


        @JavascriptInterface
        public int appVersionCode() {
            try {
                PackageInfo pi = getPackageManager().getPackageInfo(getPackageName(), 0);
                return (int) pi.versionCode;
            } catch (Exception e) { return 0; }
        }

        @JavascriptInterface
        public String appVersionName() {
            try { return getPackageManager().getPackageInfo(getPackageName(), 0).versionName; }
            catch (Exception e) { return ""; }
        }

        /** تنزيل APK من الخادم (بالتوكن)، التحقق من sha256، ثم تسليمه لمثبّت أندرويد. المستخدم يضغط تثبيت. */
        @JavascriptInterface
        public void installUpdate(final String id, final String url, final String token, final String sha256) {
            streamPool.execute(new Runnable() {
                public void run() {
                    try {
                        if (Build.VERSION.SDK_INT >= 26 && !getPackageManager().canRequestPackageInstalls()) {
                            deliverStream(id, "perm", "");
                            main.post(new Runnable() { public void run() {
                                try {
                                    Intent i = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                        Uri.parse("package:" + getPackageName()));
                                    startActivity(i);
                                } catch (Exception ignored) {}
                            }});
                            return;
                        }
                        File dir = new File(getCacheDir(), "updates");
                        dir.mkdirs();
                        File f = new File(dir, "update.apk");
                        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
                        conn.setConnectTimeout(20000);
                        conn.setReadTimeout(60000);
                        if (token != null && !token.isEmpty()) conn.setRequestProperty("X-API-Token", token);
                        int code = conn.getResponseCode();
                        if (code != 200) throw new Exception("HTTP " + code);
                        long total = conn.getContentLength();
                        MessageDigest md = MessageDigest.getInstance("SHA-256");
                        long got = 0; long lastTick = 0;
                        try (InputStream in = conn.getInputStream(); FileOutputStream out = new FileOutputStream(f)) {
                            byte[] buf = new byte[32768]; int n;
                            while ((n = in.read(buf)) > 0) {
                                out.write(buf, 0, n); md.update(buf, 0, n); got += n;
                                long now = System.currentTimeMillis();
                                if (now - lastTick > 300) { lastTick = now; deliverStream(id, "progress", got + "/" + total); }
                            }
                        }
                        StringBuilder hex = new StringBuilder();
                        for (byte b : md.digest()) hex.append(String.format("%02x", b));
                        if (sha256 != null && !sha256.isEmpty() && !hex.toString().equalsIgnoreCase(sha256)) {
                            f.delete();
                            throw new Exception("checksum mismatch");
                        }
                        deliverStream(id, "verified", "");
                        commitInstall(id, f);
                    } catch (Exception e) {
                        deliverStream(id, "error", String.valueOf(e.getMessage()));
                    }
                }
            });
        }

        @JavascriptInterface
        public void cancelStream(final String id) {
            AtomicBoolean alive = streamCancels.get(id);
            if (alive != null) alive.set(false);
            HttpURLConnection conn = streamConns.get(id);
            if (conn != null) { try { conn.disconnect(); } catch (Exception ignored) {} }
        }
    }


    private BroadcastReceiver installReceiver;
    private String installId = "upd";

    private void commitInstall(String id, File f) throws Exception {
        installId = id;
        if (installReceiver == null) {
            installReceiver = new BroadcastReceiver() {
                @Override public void onReceive(Context c, Intent intent) {
                    int st = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, -1);
                    if (st == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                        Intent confirm = (Intent) intent.getParcelableExtra(Intent.EXTRA_INTENT);
                        if (confirm != null) {
                            confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                            startActivity(confirm);
                            deliverStream(installId, "prompt", "");
                        }
                    } else if (st == PackageInstaller.STATUS_SUCCESS) {
                        deliverStream(installId, "done", "");
                    } else {
                        deliverStream(installId, "error", "install " + st + " " + intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE));
                    }
                }
            };
            IntentFilter flt = new IntentFilter("com.egx33.bot.INSTALL_RESULT");
            if (Build.VERSION.SDK_INT >= 33) registerReceiver(installReceiver, flt, Context.RECEIVER_NOT_EXPORTED);
            else registerReceiver(installReceiver, flt);
        }
        PackageInstaller pi = getPackageManager().getPackageInstaller();
        PackageInstaller.SessionParams sp = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        int sid = pi.createSession(sp);
        PackageInstaller.Session sess = pi.openSession(sid);
        try (InputStream in = new FileInputStream(f); OutputStream out = sess.openWrite("update.apk", 0, f.length())) {
            byte[] buf = new byte[32768]; int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            sess.fsync(out);
        }
        Intent i = new Intent("com.egx33.bot.INSTALL_RESULT").setPackage(getPackageName());
        int fl = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
        PendingIntent pend = PendingIntent.getBroadcast(this, sid, i, fl);
        sess.commit(pend.getIntentSender());
        sess.close();
    }

    private static String safeMsg(String raw) {
        if (raw == null) return "stream error";
        return raw.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", " ").substring(0, Math.min(160, raw.length()));
    }

    private void deliverStream(final String id, final String event, final String data) {
        main.post(new Runnable() {
            public void run() {
                String js = "window.__onStream(" + jsString(id) + "," + jsString(event) + "," + jsString(data) + ")";
                web.evaluateJavascript(js, null);
            }
        });
    }

    private void deliver(final String id, final String body, final String err) {
        main.post(new Runnable() {
            public void run() {
                String js = "window.__onFetch(" + jsString(id) + "," + jsString(body) + "," + jsString(err) + ")";
                web.evaluateJavascript(js, null);
            }
        });
    }

    private static String jsString(String raw) {
        if (raw == null) {
            return "null";
        }
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < raw.length(); i++) {
            char c = raw.charAt(i);
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                case '\u2028': case '\u2029': sb.append(' '); break;
                default:
                    if (c < 0x20) {
                        sb.append(String.format("\\u%04x", (int) c));
                    } else {
                        sb.append(c);
                    }
            }
        }
        return sb.append("\"").toString();
    }

    private static String http(String url, String payload) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setConnectTimeout(20000);
        conn.setReadTimeout(45000);
        conn.setRequestProperty("User-Agent",
                "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) "
                        + "Chrome/124.0.0.0 Mobile Safari/537.36");
        conn.setRequestProperty("Accept", "*/*");
        conn.setRequestProperty("Accept-Encoding", "gzip");
        if (payload != null) {
            conn.setRequestMethod("POST");
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json");
            byte[] body = payload.getBytes(StandardCharsets.UTF_8);
            conn.setFixedLengthStreamingMode(body.length);
            try (OutputStream os = conn.getOutputStream()) {
                os.write(body);
            }
        }
        int code = conn.getResponseCode();
        InputStream in = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
        if (in == null) {
            throw new RuntimeException("HTTP " + code + " (no body)");
        }
        if ("gzip".equalsIgnoreCase(conn.getContentEncoding())) {
            in = new GZIPInputStream(in);
        }
        StringBuilder sb = new StringBuilder();
        try (BufferedReader br = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
            String line;
            while ((line = br.readLine()) != null) {
                sb.append(line).append('\n');
            }
        }
        if (code >= 400) {
            throw new RuntimeException("HTTP " + code);
        }
        return sb.toString();
    }

    /** Returns "<status>\n<body>" so the page can react to 401 / 403 / 503. */
    private static String httpReq(String method, String url, String payload, String token) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setConnectTimeout(20000);
        conn.setReadTimeout(60000);
        conn.setRequestMethod(method);
        conn.setRequestProperty("Accept", "application/json");
        if (token != null && !token.isEmpty()) conn.setRequestProperty("X-API-Token", token);
        if (payload != null && !payload.isEmpty() && !"GET".equals(method)) {
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json");
            byte[] body = payload.getBytes(StandardCharsets.UTF_8);
            conn.setFixedLengthStreamingMode(body.length);
            try (OutputStream os = conn.getOutputStream()) { os.write(body); }
        }
        int code = conn.getResponseCode();
        InputStream in = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
        StringBuilder sb = new StringBuilder();
        sb.append(code).append('\n');
        if (in != null) {
            try (BufferedReader br = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
                String line;
                while ((line = br.readLine()) != null) sb.append(line).append('\n');
            }
        }
        return sb.toString();
    }
}
