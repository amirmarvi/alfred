package app.alfredo;

import android.Manifest;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Insets;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.net.Uri;
import android.os.Environment;
import android.provider.MediaStore;
import android.os.Build;
import android.os.Bundle;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.view.WindowInsets;
import android.widget.FrameLayout;
import android.widget.Toast;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.HashMap;
import java.util.Map;
import java.util.ArrayList;
import java.util.Locale;

/**
 * Alfred's phone body: the shared interface in a WebView, plus the parts only a
 * phone has: on-device speech recognition, a voice, and a buzz in the hand.
 *
 * The interface is served from http://alfredo.local/ out of the APK's assets
 * (intercepted, never touches the network), so ES modules load and calls to the
 * PC over the VPN are plain same-scheme HTTP.
 */
public class MainActivity extends Activity implements SensorEventListener {
    static volatile boolean visible;
    private static final int NOTIFY_REQUEST = 8;
    private static final String LOCAL_NETWORK = "android.permission.ACCESS_LOCAL_NETWORK";
    private boolean pageReady, listenOnLoad;
    private String actionOnLoad;
    private long lastShake;
    private static final String HOST = "alfredo.local";
    private static final int MIC_REQUEST = 7;
    private static final int FILE_REQUEST = 9;
    private ValueCallback<Uri[]> filePick;  // the page's <input type=file> waiting for the chooser's answer

    private WebView web;
    private SpeechRecognizer recognizer;
    private TextToSpeech tts;
    private boolean ttsReady;
    private String pendingLang;
    private boolean pendingRecord;
    private SharedPreferences prefs;
    // Recording for Whisper on the PC. Done here, not in the page: the page's origin
    // (http://alfredo.local) isn't a secure context, so the WebView won't give it the microphone.
    private android.media.MediaRecorder recorder;
    private java.io.File recFile;
    private final android.os.Handler recHandler = new android.os.Handler(android.os.Looper.getMainLooper());
    private long recStart, recQuietSince;
    private boolean recHeard, recCancelled;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("alfredo", MODE_PRIVATE);

        web = new WebView(this);
        web.setBackgroundColor(0);
        // WebView ignores its own padding, so a frame around it takes the insets:
        // the page then shrinks to the space above the keyboard and below the status bar.
        FrameLayout root = new FrameLayout(this);
        root.addView(web, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        setContentView(root);
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            Insets i = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime() | WindowInsets.Type.displayCutout());
            v.setPadding(i.left, i.top, i.right, i.bottom);
            return WindowInsets.CONSUMED;
        });

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        web.addJavascriptInterface(new Bridge(), "AlfredoNative");
        web.setWebChromeClient(new WebChromeClient() {
            // The composer's paperclip: Android's own chooser (photos, camera apps, files), several at once.
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (filePick != null) filePick.onReceiveValue(null);
                filePick = callback;
                Intent pick = new Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*");
                if (params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE) pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                try {
                    startActivityForResult(Intent.createChooser(pick, null), FILE_REQUEST);
                } catch (ActivityNotFoundException e) {
                    filePick = null;
                    callback.onReceiveValue(null);
                    return false;
                }
                return true;
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest req) {
                if (!HOST.equals(req.getUrl().getHost())) return null;
                String path = req.getUrl().getPath();
                if (path == null || path.equals("/") || path.isEmpty()) path = "/index.html";
                try {
                    InputStream in = getAssets().open("ui" + path);
                    return new WebResourceResponse(mime(path), "utf-8", in);
                } catch (IOException e) {
                    return new WebResourceResponse("text/plain", "utf-8", 404, "Not found", null, null);
                }
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                pageReady = true;
                if (listenOnLoad) { listenOnLoad = false; view.postDelayed(() -> js("window.__alfredo.listenNow()"), 700); }
                if (actionOnLoad != null) {
                    String act = actionOnLoad; actionOnLoad = null;
                    view.postDelayed(() -> js("window.__alfredo.quickAction && window.__alfredo.quickAction(" + JSONObject.quote(act) + ")"), 700);
                }
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                Uri u = req.getUrl();
                if (HOST.equals(u.getHost())) return false;
                // Never wander off to other sites inside the app. Claude's sign-in page (adding an
                // account) opens in the phone's browser instead.
                String h = u.getHost() == null ? "" : u.getHost();
                if ("https".equals(u.getScheme()) && (h.equals("claude.ai") || h.endsWith(".claude.ai") || h.equals("claude.com") || h.endsWith(".claude.com"))) {
                    try { startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (Exception ignored) { }
                }
                return true;
            }
        });
        listenOnLoad = getIntent().getBooleanExtra("listen", false);
        actionOnLoad = getIntent().getStringExtra("quick_action");
        AlfredoService.useComputer(this, getIntent().getStringExtra("computer")); // opened from a notification
        web.loadUrl("http://" + HOST + "/index.html");
        // Notifications, and on Android 17+ the local network: without it the app can't reach a computer
        // on the VPN's own subnet (a Mac at 192.168.100.199 next to this phone's 192.168.100.200).
        ArrayList<String> ask = new ArrayList<>();
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            ask.add(Manifest.permission.POST_NOTIFICATIONS);
        if (Build.VERSION.SDK_INT >= 37 && checkSelfPermission(LOCAL_NETWORK) != PackageManager.PERMISSION_GRANTED)
            ask.add(LOCAL_NETWORK);
        if (!ask.isEmpty()) requestPermissions(ask.toArray(new String[0]), NOTIFY_REQUEST);
        AlfredoService.start(this);

        tts = new TextToSpeech(this, status -> ttsReady = status == TextToSpeech.SUCCESS);
        tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
            @Override public void onStart(String id) { js("window.__alfredo.tts('start')"); }
            @Override public void onDone(String id) { js("window.__alfredo.tts('end')"); }
            @Override public void onError(String id) { js("window.__alfredo.tts('end')"); }
        });
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (AlfredoService.useComputer(this, intent.getStringExtra("computer"))) { // a notification from another computer
            pageReady = false;
            listenOnLoad = intent.getBooleanExtra("listen", false);
            actionOnLoad = intent.getStringExtra("quick_action");
            web.reload();
            return;
        }
        String qa = intent.getStringExtra("quick_action");
        if (qa != null && !qa.isEmpty()) {
            if (pageReady) js("window.__alfredo.quickAction && window.__alfredo.quickAction(" + JSONObject.quote(qa) + ")");
            else actionOnLoad = qa;
        }
        if (intent.getBooleanExtra("listen", false)) {
            if (pageReady) js("window.__alfredo.listenNow()"); else listenOnLoad = true;
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        visible = true;
        Updates.front = this;
        js("window.__alfredo && window.__alfredo.lockPanel && window.__alfredo.lockPanel()"); // back from Android's settings
        Updates.openConfirm(this);  // an update waiting for "Install?" (Android wouldn't open it from the background)
        Updates.maybeCheck(this, true, Updates.ON_OPEN_MS, () -> js("window.__alfredo.updates && window.__alfredo.updates()"));
        SensorManager sm = getSystemService(SensorManager.class);
        Sensor acc = sm == null ? null : sm.getDefaultSensor(Sensor.TYPE_LINEAR_ACCELERATION);
        if (acc != null) sm.registerListener(this, acc, SensorManager.SENSOR_DELAY_UI);
    }

    @Override
    protected void onPause() {
        visible = false;
        if (Updates.front == this) Updates.front = null;
        SensorManager sm = getSystemService(SensorManager.class);
        if (sm != null) sm.unregisterListener(this);
        if (recorder != null) { recCancelled = true; finishRecording(); } // never keep the mic open in the background
        super.onPause();
    }

    // Shake to stop: a firm shake (two jolts within half a second) silences and interrupts Alfred.
    private long firstJolt;
    @Override
    public void onSensorChanged(SensorEvent e) {
        float g = (float) Math.sqrt(e.values[0] * e.values[0] + e.values[1] * e.values[1] + e.values[2] * e.values[2]);
        if (g < 17f) return;
        long now = System.currentTimeMillis();
        if (now - firstJolt > 500) { firstJolt = now; return; }
        if (now - lastShake < 2000) return;
        lastShake = now; firstJolt = 0;
        if (tts != null) tts.stop();
        js("window.__alfredo.shake()");
    }
    @Override public void onAccuracyChanged(Sensor s, int a) {}

    static String mime(String path) {
        if (path.endsWith(".html")) return "text/html";
        if (path.endsWith(".js")) return "text/javascript";
        if (path.endsWith(".css")) return "text/css";
        if (path.endsWith(".svg")) return "image/svg+xml";
        if (path.endsWith(".woff2")) return "font/woff2";
        return "application/octet-stream";
    }

    private final Map<String, Uri> saved = new HashMap<>();

    private void fileDone(String id, String result) { js("window.__alfredo.fileDone('" + id + "','" + result + "')"); }

    private void open(Uri uri, String mime) {
        Intent i = new Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try { startActivity(i); }
        catch (ActivityNotFoundException e) { Toast.makeText(this, "Saved to Downloads/Alfred. No app here opens this kind of file.", Toast.LENGTH_LONG).show(); }
    }

    private void js(String code) {
        runOnUiThread(() -> web.evaluateJavascript(code, null));
    }

    private void voice(String event, String payload) {
        js("window.__alfredo.voice(" + JSONObject.quote(event) + "," + (payload == null ? "null" : payload) + ")");
    }

    // ---- listening ----
    private void listen(String lang) {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            pendingLang = lang;
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, MIC_REQUEST);
            return;
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            voice("error", JSONObject.quote("Speech recognition isn't installed on this phone. Type instead."));
            return;
        }
        if (recognizer == null) {
            recognizer = SpeechRecognizer.createSpeechRecognizer(this);
            recognizer.setRecognitionListener(new Listener());
        }
        Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE, lang);
        i.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
        i.putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 1400L);
        recognizer.startListening(i);
    }

    @Override
    protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (code != FILE_REQUEST || filePick == null) return;
        Uri[] got = null;
        if (result == RESULT_OK && data != null) {
            if (data.getClipData() != null) {
                int n = data.getClipData().getItemCount();
                got = new Uri[n];
                for (int i = 0; i < n; i++) got[i] = data.getClipData().getItemAt(i).getUri();
            } else if (data.getData() != null) {
                got = new Uri[]{data.getData()};
            }
        }
        filePick.onReceiveValue(got);  // null = cancelled; the page's input must always hear back
        filePick = null;
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] perms, int[] results) {
        if (code == NOTIFY_REQUEST) { AlfredoService.start(this); web.reload(); return; } // reconnect with what was allowed
        if (code != MIC_REQUEST) return;
        boolean ok = results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED;
        if (ok && pendingRecord && recHold) voice("error", JSONObject.quote("The microphone is ready. Hold to talk.")); // they let go for the question
        else if (ok && pendingRecord) startRecording();
        else if (ok && pendingLang != null) listen(pendingLang);
        else voice("error", JSONObject.quote("Alfred needs the microphone to hear you. Allow it in Settings, or type instead."));
        pendingLang = null;
        pendingRecord = false;
    }

    // ---- recording for Whisper: stop after 1.4 s of quiet once speech was heard, 8 s if nothing, 30 s at most ----
    private boolean recHold;  // push to talk: records until let go, however quiet

    private void startRecording() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            pendingRecord = true;
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, MIC_REQUEST);
            return;
        }
        if (recorder != null) return;
        try {
            recFile = java.io.File.createTempFile("hear", ".ogg", getCacheDir());
            recorder = Build.VERSION.SDK_INT >= 31 ? new android.media.MediaRecorder(this) : new android.media.MediaRecorder();
            recorder.setAudioSource(android.media.MediaRecorder.AudioSource.VOICE_RECOGNITION);
            recorder.setOutputFormat(android.media.MediaRecorder.OutputFormat.OGG);
            recorder.setAudioEncoder(android.media.MediaRecorder.AudioEncoder.OPUS);
            recorder.setAudioSamplingRate(16000);
            recorder.setAudioChannels(1);
            recorder.setAudioEncodingBitRate(24000);
            recorder.setOutputFile(recFile);
            recorder.prepare();
            recorder.start();
        } catch (Exception e) {
            releaseRecorder();
            voice("error", JSONObject.quote("The microphone isn't available."));
            return;
        }
        recStart = recQuietSince = android.os.SystemClock.uptimeMillis();
        recHeard = recCancelled = false;
        recHandler.post(recTick);
    }

    private final Runnable recTick = new Runnable() {
        @Override public void run() {
            if (recorder == null) return;
            float level = Math.min(1f, recorder.getMaxAmplitude() / 12000f);
            voice("level", String.valueOf(level));
            long now = android.os.SystemClock.uptimeMillis();
            if (level > 0.12f) { recHeard = true; recQuietSince = now; }
            if (recHold) {
                if (now - recStart > 120000) { finishRecording(); return; }
                recHandler.postDelayed(this, 100);
                return;
            }
            if ((recHeard && now - recQuietSince > 1400) || (!recHeard && now - recStart > 8000) || now - recStart > 30000) { finishRecording(); return; }
            recHandler.postDelayed(this, 100);
        }
    };

    private void finishRecording() {
        if (recorder == null) return;
        recHandler.removeCallbacks(recTick);
        boolean heard = (recHeard || recHold && android.os.SystemClock.uptimeMillis() - recStart > 500) && !recCancelled;
        try { recorder.stop(); } catch (RuntimeException e) { heard = false; } // stop() throws if nothing was captured
        java.io.File f = recFile;
        releaseRecorder();
        if (recCancelled) { voice("end", null); f.delete(); return; }
        if (!heard) { voice("error", JSONObject.quote("I didn't hear anything. Tap and try again.")); f.delete(); return; }
        new Thread(() -> {
            try {
                byte[] b = java.nio.file.Files.readAllBytes(f.toPath());
                String b64 = android.util.Base64.encodeToString(b, android.util.Base64.NO_WRAP);
                js("window.__alfredo.recorded(" + JSONObject.quote(b64) + ",'audio/ogg')");
            } catch (IOException e) {
                voice("error", JSONObject.quote("Couldn't read the recording. Try again."));
            } finally {
                f.delete();
            }
        }).start();
    }

    private void releaseRecorder() {
        if (recorder != null) { try { recorder.release(); } catch (RuntimeException ignored) {} }
        recorder = null;
    }

    private class Listener implements RecognitionListener {
        @Override public void onReadyForSpeech(Bundle b) {}
        @Override public void onBeginningOfSpeech() {}
        @Override public void onRmsChanged(float db) { voice("level", String.valueOf(Math.max(0, Math.min(1, (db + 2) / 12f)))); }
        @Override public void onBufferReceived(byte[] b) {}
        @Override public void onEndOfSpeech() {}
        @Override public void onEvent(int t, Bundle b) {}
        @Override public void onPartialResults(Bundle b) { voice("partial", JSONObject.quote(first(b))); }
        @Override public void onResults(Bundle b) { voice("final", JSONObject.quote(first(b))); }
        @Override public void onError(int error) {
            String msg = error == SpeechRecognizer.ERROR_NO_MATCH || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT
                    ? "I didn't catch that. Tap and try again."
                    : error == SpeechRecognizer.ERROR_NETWORK || error == SpeechRecognizer.ERROR_NETWORK_TIMEOUT
                    ? "Speech recognition needs the internet for this language. Type instead, or try English."
                    : error == SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED || error == SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE
                    ? "This phone can't recognize that language yet. Switch language, or type."
                    : "The microphone is busy. Tap and try again.";
            voice("error", JSONObject.quote(msg));
        }
        private String first(Bundle b) {
            ArrayList<String> r = b.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
            return r == null || r.isEmpty() ? "" : r.get(0);
        }
    }

    // ---- the bridge the page talks to ----
    private class Bridge {
        @JavascriptInterface public String getConfig() { return prefs.getString("config", "{}"); }
        @JavascriptInterface public void setConfig(String json) {
            prefs.edit().putString("config", json).commit();
            AlfredoService.start(MainActivity.this);
        }
        @JavascriptInterface public String deviceName() { return Build.MANUFACTURER + " " + Build.MODEL; }
        @JavascriptInterface public void startListening(String lang) { runOnUiThread(() -> listen(lang)); }
        @JavascriptInterface public void stopListening() { runOnUiThread(() -> { if (recognizer != null) recognizer.stopListening(); }); }
        @JavascriptInterface public void startHold() { runOnUiThread(() -> { recHold = true; MainActivity.this.startRecording(); }); }
        @JavascriptInterface public void startRecording() { runOnUiThread(() -> { recHold = false; MainActivity.this.startRecording(); }); }
        @JavascriptInterface public void finishRecording() { runOnUiThread(MainActivity.this::finishRecording); }
        @JavascriptInterface public void cancelRecording() { runOnUiThread(() -> { recCancelled = true; finishRecording(); }); }

        @JavascriptInterface public void speak(String text, String lang) {
            if (!ttsReady) return;
            Locale loc = Locale.forLanguageTag(lang);
            if (tts.isLanguageAvailable(loc) >= TextToSpeech.LANG_AVAILABLE) tts.setLanguage(loc);
            tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "alfredo");
        }

        @JavascriptInterface public void stopSpeaking() { tts.stop(); js("window.__alfredo.tts('end')"); }

        // A file Alfred sent: fetch it from the computer with this phone's token, save it to
        // Downloads/Alfred (MediaStore, no storage permission needed) and open it.
        @JavascriptInterface public void download(String id, String name, String mime) {
            if (id == null || !id.matches("[A-Za-z0-9_-]{12,32}")) return;
            Uri done = saved.get(id);
            if (done != null) { runOnUiThread(() -> open(done, mime)); fileDone(id, "ok"); return; }
            new Thread(() -> {
                String result = "failed";
                Uri uri = null;
                ContentResolver cr = getContentResolver();
                try {
                    JSONObject c = AlfredoService.config(MainActivity.this);
                    HttpURLConnection con = (HttpURLConnection) new URL(c.optString("server", "").replaceAll("/$", "") + "/api/files/" + id).openConnection();
                    con.setConnectTimeout(8000);
                    con.setReadTimeout(60000);
                    con.setRequestProperty("Authorization", "Bearer " + c.optString("token", ""));
                    int code = con.getResponseCode();
                    if (code == 404) { result = "gone"; throw new IOException("gone"); }
                    if (code >= 400) throw new IOException("HTTP " + code);
                    String type = mime == null || mime.isEmpty() ? con.getContentType() : mime;
                    ContentValues v = new ContentValues();
                    v.put(MediaStore.MediaColumns.DISPLAY_NAME, name.replaceAll("[/\\\\:*?\"<>|]", "_"));
                    v.put(MediaStore.MediaColumns.MIME_TYPE, type);
                    v.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/Alfred");
                    v.put(MediaStore.MediaColumns.IS_PENDING, 1);
                    uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
                    if (uri == null) throw new IOException("no space in Downloads");
                    try (InputStream in = con.getInputStream(); OutputStream out = cr.openOutputStream(uri)) {
                        byte[] buf = new byte[65536];
                        for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
                    }
                    v.clear();
                    v.put(MediaStore.MediaColumns.IS_PENDING, 0);
                    cr.update(uri, v, null, null);
                    saved.put(id, uri);
                    result = "ok";
                    final Uri u = uri;
                    runOnUiThread(() -> open(u, type));
                } catch (Exception e) {
                    if (uri != null) try { cr.delete(uri, null, null); } catch (Exception ignored) { }
                }
                fileDone(id, result);
            }).start();
        }

        // The app's own updates (Updates.java): status for the menu, the person's key, install.
        @JavascriptInterface public String updateStatus() { return Updates.status(MainActivity.this); }
        @JavascriptInterface public String setUpdateKey(String key) {
            String err = Updates.setKey(MainActivity.this, key);
            if (err.isEmpty()) new Thread(() -> { Updates.check(MainActivity.this); js("window.__alfredo.updates && window.__alfredo.updates()"); }).start();
            return err;
        }
        @JavascriptInterface public void confirmInstall() { runOnUiThread(() -> Updates.openConfirm(MainActivity.this)); }
        @JavascriptInterface public void checkUpdate() {
            Updates.state = "checking";  // so the page sees it at once
            new Thread(() -> {
                Updates.state = "idle";
                Updates.check(MainActivity.this);
                js("window.__alfredo.updates && window.__alfredo.updates()");
            }).start();
        }
        @JavascriptInterface public void installUpdate() { runOnUiThread(() -> Updates.install(MainActivity.this)); }

        // The phone's lock screen (LockActivity) and the Always On widget (BriefWidget), for the menu panel.
        @JavascriptInterface public String lockStatus() {
            try {
                return new org.json.JSONObject().put("on", LockActivity.Lock.enabled(MainActivity.this))
                        .put("allowed", LockActivity.Lock.allowed(MainActivity.this))
                        .put("widgets", Brief.anyWidgets(MainActivity.this))
                        .put("aod", LockActivity.Lock.aod(MainActivity.this))
                        .put("live", LiveBrief.enabled(MainActivity.this))
                        .put("android16", Build.VERSION.SDK_INT >= 36)
                        .put("promotable", LiveBrief.promotable(MainActivity.this))
                        .put("samsung", "samsung".equalsIgnoreCase(Build.MANUFACTURER))
                        .put("diag", LiveBrief.diag(MainActivity.this)).toString();
            } catch (Exception e) { return "{}"; }
        }
        @JavascriptInterface public void setLockScreen(boolean on) {
            LockActivity.Lock.set(MainActivity.this, on);
            if (on) Brief.refreshAsync(MainActivity.this, null);
        }
        @JavascriptInterface public void setLiveBrief(boolean on) { LiveBrief.set(MainActivity.this, on); }
        /** Android 16: the per-app "Live updates" switch, if the person turned it off. */
        @JavascriptInterface public void liveSettings() {
            runOnUiThread(() -> {
                Intent i = Build.VERSION.SDK_INT >= 36
                        ? new Intent("android.settings.APP_NOTIFICATION_PROMOTION_SETTINGS")
                        : new Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS);
                i.putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, getPackageName());
                try { startActivity(i); } catch (Exception e) {
                    try { startActivity(new Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, getPackageName())); } catch (Exception ignored) { }
                }
            });
        }
        @JavascriptInterface public void setAlwaysOn(boolean on) {
            LockActivity.Lock.setAod(MainActivity.this, on);
            if (on) Brief.refreshAsync(MainActivity.this, null);
        }
        @JavascriptInterface public void previewAlwaysOn() {
            runOnUiThread(() -> startActivity(new Intent(MainActivity.this, LockActivity.class).putExtra("preview", true).putExtra("mode", "aod")));
        }
        /** "Display over other apps": what lets Alfred open its lock screen when the screen goes off. */
        @JavascriptInterface public void allowLockScreen() {
            runOnUiThread(() -> {
                try { startActivity(new Intent(android.provider.Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName()))); }
                catch (Exception ignored) { }
            });
        }
        /** Asks the launcher to place the brief widget (home screen; from there One UI can show it on the lock screen). */
        @JavascriptInterface public boolean pinBriefWidget() {
            android.appwidget.AppWidgetManager m = getSystemService(android.appwidget.AppWidgetManager.class);
            Brief.refreshAsync(MainActivity.this, null);
            return m != null && m.isRequestPinAppWidgetSupported()
                    && m.requestPinAppWidget(new android.content.ComponentName(MainActivity.this, BriefWidget.class), null, null);
        }
        @JavascriptInterface public void previewLockScreen() {
            runOnUiThread(() -> startActivity(new Intent(MainActivity.this, LockActivity.class).putExtra("preview", true)));
        }

        @JavascriptInterface public void vibrate(int ms) {
            Vibrator v = (Vibrator) getSystemService(Context.VIBRATOR_SERVICE);
            if (v != null && v.hasVibrator()) v.vibrate(VibrationEffect.createOneShot(Math.max(5, Math.min(ms, 200)), ms > 25 ? 200 : 90));
        }

        // Hardware Fingerprint / Face unlock for Alfred's Vault (VaultBio.java).
        private String currentPcId() {
            try { return AlfredoService.config(MainActivity.this).optString("id", "default"); }
            catch (Exception e) { return "default"; }
        }

        @JavascriptInterface public String bioStatus() {
            return VaultBio.statusJson(MainActivity.this, currentPcId());
        }

        @JavascriptInterface public void bioEnroll(String serverPub, String challenge, String password) {
            final String pcId = currentPcId();
            runOnUiThread(() -> VaultBio.enroll(MainActivity.this, pcId, serverPub, challenge, password, (ok, sealed, err) -> {
                js("window.__alfredo && window.__alfredo.bioDone && window.__alfredo.bioDone('enroll'," + ok + ","
                        + JSONObject.quote(sealed == null ? "" : sealed) + "," + JSONObject.quote(err == null ? "" : err) + ")");
            }));
        }

        @JavascriptInterface public void bioUnlock(String serverPub, String challenge, String reason) {
            final String pcId = currentPcId();
            runOnUiThread(() -> VaultBio.unlock(MainActivity.this, pcId, serverPub, challenge, reason, (ok, sealed, err) -> {
                js("window.__alfredo && window.__alfredo.bioDone && window.__alfredo.bioDone('unlock'," + ok + ","
                        + JSONObject.quote(sealed == null ? "" : sealed) + "," + JSONObject.quote(err == null ? "" : err) + ")");
            }));
        }

        @JavascriptInterface public void bioClear() {
            VaultBio.clear(MainActivity.this, currentPcId());
        }
    }

    @Override
    protected void onDestroy() {
        if (recognizer != null) recognizer.destroy();
        if (tts != null) tts.shutdown();
        web.destroy();
        super.onDestroy();
    }
}
