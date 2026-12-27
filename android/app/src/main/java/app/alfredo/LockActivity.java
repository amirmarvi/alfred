package app.alfredo;

import android.app.Activity;
import android.app.KeyguardManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.media.AudioManager;
import android.os.BatteryManager;
import android.os.PowerManager;
import android.view.WindowManager;
import android.os.Bundle;
import android.provider.Settings;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import java.io.IOException;

/**
 * Alfred's lock screen on the phone: the same night page as the Mac's (ui/lock.html, phone layout
 * with #phone=1) shown above Android's lock screen. It never replaces the phone's security: swiping
 * up (or Back) asks Android to dismiss the keyguard, which brings up the phone's own PIN, pattern or
 * fingerprint; once the phone is unlocked (USER_PRESENT) this screen closes itself.
 *
 * AlfredoService starts it when the screen goes off (Lock.enabled and "Display over other apps"
 * allowed: that permission is what lets an app open a screen from the background). Not during calls.
 * Read-only and discreet: anyone holding the locked phone can read it (see Brief).
 *
 * Alfred's Always On (Lock.aod): Samsung lets no app draw on its own Always On Display, so Alfred keeps
 * its own. When the screen goes off it lights it again with this activity in mode "aod": pure black,
 * lowest brightness, a small clock and a few dim lines, kept on and nudged a few pixels every minute
 * against burn-in. Modes: "aod" | "full" (the night page) | "blank" (black, screen allowed to sleep).
 * It rests (no relighting until the next unlock) after the power button is pressed on it, or when the
 * proximity sensor is covered (pocket, face down). Off below 15 % battery unless charging.
 * A double tap or a swipe on it opens the full page; swiping there asks for the PIN / fingerprint.
 */
public class LockActivity extends Activity implements SensorEventListener {
    private WebView web;
    private boolean loaded, preview; // preview: opened from the menu on an unlocked phone
    private String mode = "full";
    private boolean wakeLaunch;      // started by the screen going off, to light it as Always On
    static volatile boolean resting; // no Always On until the next unlock
    static volatile long aodSeenAt;  // the Always On was on screen until this moment
    private final BroadcastReceiver unlocked = new BroadcastReceiver() {
        @Override public void onReceive(Context c, Intent i) { resting = false; finish(); }
    };

    /** Settings: prefs "alfredo_lock". */
    static final class Lock {
        static android.content.SharedPreferences p(Context ctx) { return ctx.getSharedPreferences("alfredo_lock", MODE_PRIVATE); }
        static boolean enabled(Context ctx) { return p(ctx).getBoolean("on", false); }
        static void set(Context ctx, boolean on) { p(ctx).edit().putBoolean("on", on).apply(); }
        static boolean aod(Context ctx) { return p(ctx).getBoolean("aod", false); }
        static void setAod(Context ctx, boolean on) { p(ctx).edit().putBoolean("aod", on).apply(); }
        static boolean allowed(Context ctx) { return Settings.canDrawOverlays(ctx); }
        static boolean batteryOk(Context ctx) {
            BatteryManager bm = ctx.getSystemService(BatteryManager.class);
            return bm == null || bm.isCharging() || bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) > 15;
        }
    }

    /** The screen just went off: light Alfred's Always On, or put the night page above the lock for the next glance. */
    static void maybeShow(Context ctx) {
        boolean lock = Lock.enabled(ctx), aod = Lock.aod(ctx);
        if ((!lock && !aod) || !Lock.allowed(ctx) || AlfredoService.computers(ctx).isEmpty()) return;
        AudioManager am = ctx.getSystemService(AudioManager.class);
        int m = am == null ? AudioManager.MODE_NORMAL : am.getMode();
        if (m == AudioManager.MODE_IN_CALL || m == AudioManager.MODE_IN_COMMUNICATION || m == AudioManager.MODE_RINGTONE) return;
        // the power button pressed while the Always On showed: the person wants it dark
        if (System.currentTimeMillis() - aodSeenAt < 2500) resting = true;
        boolean light = aod && !resting && Lock.batteryOk(ctx);
        if (!light && !lock) return;
        try {
            ctx.startActivity(new Intent(ctx, LockActivity.class).putExtra("mode", light ? "aod" : "full")
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION | Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS));
        } catch (Exception ignored) { }
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        setShowWhenLocked(true);
        take(getIntent());
        // the phone was unlocked (fingerprint straight from this screen, or the PIN): step aside
        registerReceiver(unlocked, new IntentFilter(Intent.ACTION_USER_PRESENT), Context.RECEIVER_NOT_EXPORTED);

        web = new WebView(this);
        web.setBackgroundColor(0xFF000000);
        setContentView(web);
        immersive();
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        web.addJavascriptInterface(new Bridge(), "AlfredoLock");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest req) {
                if (!"alfredo.local".equals(req.getUrl().getHost())) return new WebResourceResponse("text/plain", "utf-8", 403, "No", null, null);
                String path = req.getUrl().getPath();
                if (path == null || path.isEmpty() || path.equals("/")) path = "/lock.html";
                try { return new WebResourceResponse(MainActivity.mime(path), "utf-8", getAssets().open("ui" + path)); }
                catch (IOException e) { return new WebResourceResponse("text/plain", "utf-8", 404, "Not found", null, null); }
            }
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) { return true; }
            @Override public void onPageFinished(WebView v, String url) { js("window.__mode && window.__mode('" + mode + "')"); }
        });
        web.loadUrl("http://alfredo.local/lock.html#phone=1");
        loaded = true;
    }

    private void take(Intent i) {
        preview = i.getBooleanExtra("preview", false);
        wakeLaunch = "aod".equals(i.getStringExtra("mode"));
        setTurnScreenOn(wakeLaunch); // only the Always On lights the screen; the night page waits for a glance
    }

    private void immersive() {
        WindowInsetsController c = getWindow().getInsetsController();
        if (c != null) {
            c.hide(WindowInsets.Type.systemBars());
            c.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
        }
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN);
    }

    /** Switch between "aod", "full" and "blank". */
    private void apply(String m) {
        mode = m;
        WindowManager.LayoutParams lp = getWindow().getAttributes();
        if (m.equals("aod")) {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            lp.screenBrightness = 0.01f;
        } else {
            getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON); // the phone's own timeout turns it off
            lp.screenBrightness = m.equals("blank") ? 0f : WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE;
            setTurnScreenOn(false);
        }
        getWindow().setAttributes(lp);
        SensorManager sm = getSystemService(SensorManager.class);
        Sensor prox = sm == null ? null : sm.getDefaultSensor(Sensor.TYPE_PROXIMITY);
        if (sm != null) {
            sm.unregisterListener(this);
            if (prox != null && !m.equals("full")) sm.registerListener(this, prox, SensorManager.SENSOR_DELAY_NORMAL);
        }
        js("window.__mode && window.__mode('" + m + "')");
    }

    // Pocket or face down: go black and let the screen sleep; taken out again within the timeout, light up again.
    @Override
    public void onSensorChanged(SensorEvent e) {
        boolean near = e.values[0] < Math.min(3f, e.sensor.getMaximumRange());
        if (near && mode.equals("aod")) { resting = true; apply("blank"); }
        else if (!near && mode.equals("blank")) {
            PowerManager pm = getSystemService(PowerManager.class);
            if (pm != null && pm.isInteractive()) { resting = false; apply("aod"); }
        }
    }
    @Override public void onAccuracyChanged(Sensor s, int a) { }

    @Override
    protected void onResume() {
        super.onResume();
        KeyguardManager km = getSystemService(KeyguardManager.class);
        PowerManager pm = getSystemService(PowerManager.class);
        // the phone is on and open already (the keyguard may lag a moment behind the screen going off, so only when lit)
        if (!preview && !wakeLaunch && km != null && !km.isKeyguardLocked() && pm != null && pm.isInteractive()) { finish(); return; }
        if (wakeLaunch) { wakeLaunch = false; apply("aod"); }
        else if (!mode.equals("full")) apply(preview ? mode : "full"); // the person woke the phone themselves
        Brief.listener = () -> runOnUiThread(() -> js("window.__lock && window.__lock()"));
        js("window.__lock && window.__lock()");
        Brief.refreshIfOlder(this, mode.equals("aod") ? 5 * 60_000L : 30_000L);
    }

    @Override
    protected void onPause() {
        if (mode.equals("aod")) aodSeenAt = System.currentTimeMillis();
        Brief.listener = null;
        SensorManager sm = getSystemService(SensorManager.class);
        if (sm != null) sm.unregisterListener(this);
        super.onPause();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        take(intent);
        if (preview && "aod".equals(intent.getStringExtra("mode"))) { wakeLaunch = true; }
        if (loaded) js("window.__lock && window.__lock()");
    }

    @SuppressWarnings("deprecation")
    @Override
    public void onBackPressed() { if (mode.equals("full")) unlock(); else apply("full"); }

    private void unlock() {
        KeyguardManager km = getSystemService(KeyguardManager.class);
        if (preview || km == null || !km.isKeyguardLocked()) { finish(); return; }
        km.requestDismissKeyguard(this, new KeyguardManager.KeyguardDismissCallback() {
            @Override public void onDismissSucceeded() { finish(); }
        });
    }

    private void js(String code) { if (web != null) web.evaluateJavascript(code, null); }

    @Override
    protected void onDestroy() {
        try { unregisterReceiver(unlocked); } catch (Exception ignored) { }
        SensorManager sm = getSystemService(SensorManager.class);
        if (sm != null) sm.unregisterListener(this);
        if (web != null) web.destroy();
        super.onDestroy();
    }

    private class Bridge {
        @JavascriptInterface public String brief() { return Brief.load(LockActivity.this).toString(); }
        @JavascriptInterface public void unlock() { runOnUiThread(LockActivity.this::unlock); }
        /** From the Always On: a double tap or a swipe opens the full night page. */
        @JavascriptInterface public void wake() { runOnUiThread(() -> apply("full")); }
        @JavascriptInterface public void refresh() { Brief.refreshIfOlder(LockActivity.this, mode.equals("full") ? 20_000L : 5 * 60_000L); }
    }
}
