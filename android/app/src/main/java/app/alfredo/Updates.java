package app.alfredo;

import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInstaller;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;

/**
 * The phone app's own updates, from Alfred's hub (hub/hub.py, alfred.vayudev.ir).
 *
 * The person's update key (from the hub's download page, saved via the menu) opens
 * /api/release/latest?platform=android: a manifest with version, file, sha256 and size.
 * A newer version is announced once by notification and shows in the menu; installing
 * downloads the APK, checks it against the manifest and hands it to Android's installer,
 * which asks the person to confirm. Android itself refuses any APK not signed with the
 * installed app's key, so the hub can't slip in a different app.
 */
final class Updates {
    static final String HUB = "https://alfred.vayudev.ir";
    private static final String CHANNEL = "updates";
    private static final int NOTIFY_ID = 9100;
    static final long EVERY_MS = 3600L * 1000;       // in the background
    static final long ON_OPEN_MS = 2L * 60 * 1000;   // when the app is opened
    private static final String ACTION_DONE = "app.alfredo.UPDATE_INSTALLED";

    static volatile String state = "idle";  // idle | checking | downloading | installing | confirm | needs_permission | error
    static volatile String error = "";
    // While downloading: bytes so far, the whole size, and which try this is (1..TRIES).
    static volatile long done = 0, total = 0;
    static volatile int attempt = 0;
    static volatile int tries = 5;
    static volatile String via = "";
    private static final int STALL_MS = 20000;  // no bytes for this long: drop the connection and resume

    private Updates() {}

    private static SharedPreferences prefs(Context c) { return c.getSharedPreferences("alfredo_updates", Context.MODE_PRIVATE); }

    static String current(Context c) {
        try { return c.getPackageManager().getPackageInfo(c.getPackageName(), 0).versionName; }
        catch (Exception e) { return "0"; }
    }

    /** Dotted numbers compared as numbers; anything else counts as oldest. */
    static int compare(String a, String b) {
        String[] x = a == null ? new String[0] : a.split("\\."), y = b == null ? new String[0] : b.split("\\.");
        for (int i = 0; i < Math.max(x.length, y.length); i++) {
            long p = i < x.length ? num(x[i]) : 0, q = i < y.length ? num(y[i]) : 0;
            if (p != q) return Long.compare(p, q);
        }
        return 0;
    }

    private static long num(String s) { try { return Long.parseLong(s); } catch (NumberFormatException e) { return 0; } }

    static String key(Context c) { return prefs(c).getString("key", ""); }

    /** Returns "" when saved, else what's wrong. */
    static String setKey(Context c, String key) {
        key = key == null ? "" : key.trim();
        if (!key.matches("ak_[A-Za-z0-9_-]{20,64}")) return "That doesn't look like an update key. Copy it from the Alfred download page.";
        prefs(c).edit().putString("key", key).remove("last_check").apply();
        return "";
    }

    /** The newer version's manifest, if one was found. */
    static JSONObject found(Context c) {
        try {
            JSONObject m = new JSONObject(prefs(c).getString("found", "{}"));
            return compare(m.optString("version"), current(c)) > 0 ? m : null;
        } catch (Exception e) { return null; }
    }

    static String status(Context c) {
        try {
            JSONObject m = found(c);
            return new JSONObject().put("enabled", true).put("needs_key", true).put("has_key", !key(c).isEmpty())
                    .put("current", current(c)).put("available", m == null ? JSONObject.NULL : m.optString("version"))
                    .put("state", state).put("error", error)
                    .put("done", done).put("total", total).put("attempt", attempt).put("tries", tries).put("via", via).toString();
        } catch (Exception e) { return "{}"; }
    }

    private static HttpURLConnection get(Context c, String path) throws IOException { return get(c, path, 0); }

    /** from > 0 asks for the rest of the file only (the hub answers 206). */
    private static HttpURLConnection get(Context c, String path, long from) throws IOException {
        HttpURLConnection con = (HttpURLConnection) new URL(HUB + path).openConnection();
        con.setConnectTimeout(15000);
        con.setReadTimeout(path.startsWith("/api/release/file/") ? STALL_MS : 60000);
        con.setRequestProperty("Authorization", "Bearer " + key(c));
        con.setRequestProperty("User-Agent", "Alfred-Android-updater");
        con.setRequestProperty("Accept-Encoding", "identity");
        if (from > 0) con.setRequestProperty("Range", "bytes=" + from + "-");
        int code = con.getResponseCode();
        if (code == 401) throw new IOException("the update key isn't valid any more");
        if (code >= 400) throw new IOException("the download site answered " + code);
        return con;
    }

    /** Asks the hub. Blocking: call off the main thread. */
    static JSONObject check(Context c) {
        if (key(c).isEmpty()) { error = "No update key yet."; return null; }
        if ("downloading".equals(state) || "installing".equals(state)) return found(c);
        state = "checking";
        try {
            HttpURLConnection con = get(c, "/api/release/latest?platform=android");
            String body;
            try (InputStream in = con.getInputStream()) { body = read(in); }
            JSONObject m = new JSONObject(new JSONObject(body).getString("manifest"));
            if (!"alfred".equals(m.optString("package")) || !m.optString("file").matches("alfred_\\d+(\\.\\d+){1,4}\\.apk")
                    || !m.optString("sha256").matches("[0-9a-f]{64}") || m.optLong("size") <= 0) throw new IOException("bad manifest");
            prefs(c).edit().putString("found", m.toString()).putLong("last_check", System.currentTimeMillis()).apply();
            error = "";
        } catch (Exception e) {
            error = "Couldn't check for updates: " + e.getMessage();
        }
        state = "idle";
        return found(c);
    }

    /** Checks if it's been a while; tells the person once per new version when notify is set. */
    static void maybeCheck(Context ctx, boolean notify, long minAgeMs, Runnable after) {
        Context c = ctx.getApplicationContext();
        if (key(c).isEmpty() || System.currentTimeMillis() - prefs(c).getLong("last_check", 0) < minAgeMs) {
            if (after != null) after.run();
            return;
        }
        new Thread(() -> {
            JSONObject m = check(c);
            if (m != null && notify && !m.optString("version").equals(prefs(c).getString("told", ""))) {
                prefs(c).edit().putString("told", m.optString("version")).apply();
                announce(c, m.optString("version"));
            }
            if (after != null) after.run();
        }).start();
    }

    private static void announce(Context c, String version) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel(CHANNEL, "Updates", NotificationManager.IMPORTANCE_DEFAULT));
        nm.notify(NOTIFY_ID, new Notification.Builder(c, CHANNEL)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle("Alfred update ready")
                .setContentText("Version " + version + ". Open Alfred's menu and tap Update Alfred.")
                .setContentIntent(AlfredoService.openApp(c, false))
                .setAutoCancel(true)
                .build());
    }

    /** Downloads, checks and installs the newer version (Android asks the person to confirm). */
    static void install(Activity a) {
        if ("downloading".equals(state) || "installing".equals(state) || "checking".equals(state)) return;
        if (!a.getPackageManager().canRequestPackageInstalls()) {
            state = "needs_permission";
            error = "Allow Alfred to install updates, then tap Update Alfred again.";
            a.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + a.getPackageName())));
            return;
        }
        Context c = a.getApplicationContext();
        // Ask the hub first: what the phone remembers may be old (a version it has since installed).
        state = "checking"; error = ""; done = 0; total = 0; attempt = 0; via = "";
        new Thread(() -> {
            state = "idle";
            JSONObject m = check(c);
            if (m == null) return;  // nothing newer (or the check failed: error says why)
            state = "downloading"; error = ""; total = m.optLong("size"); attempt = 1;
            File dir = new File(c.getCacheDir(), "updates");
            File apk = new File(dir, m.optString("file"));
            try {
                state = "downloading";
                error = "";
                dir.mkdirs();
                File[] old = dir.listFiles();
                if (old != null) for (File f : old) f.delete();
                download(c, m, apk);
                progress(c, -1);

                state = "installing";
                PackageInstaller pi = c.getPackageManager().getPackageInstaller();
                PackageInstaller.SessionParams p = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
                p.setAppPackageName(c.getPackageName());
                if (Build.VERSION.SDK_INT >= 31) p.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_REQUIRED);
                int id = pi.createSession(p);
                try (PackageInstaller.Session s = pi.openSession(id)) {
                    try (InputStream in = new FileInputStream(apk); OutputStream out = s.openWrite("alfred.apk", 0, apk.length())) {
                        byte[] buf = new byte[65536];
                        for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
                        s.fsync(out);
                    }
                    Intent done = new Intent(c, InstallReceiver.class).setAction(ACTION_DONE);
                    int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
                    s.commit(PendingIntent.getBroadcast(c, id, done, flags).getIntentSender());
                }
            } catch (Exception e) {
                state = "error";
                error = "Update failed: " + e.getMessage();
                apk.delete();
                progress(c, -1);
            }
        }).start();
    }

    /**
     * Fetches the APK into apk, resuming where a dropped or stalled connection left off
     * (up to TRIES tries, a short pause between), then checks size and sha256.
     */
    private static void download(Context c, JSONObject m, File apk) throws Exception {
        long want = m.optLong("size");
        String file = m.optString("file");
        total = want; done = 0; attempt = 0;
        // Where to get it, in order: each paired computer first (it fetches the file from the hub for the
        // phone, /api/phone-update: a phone's own path to the hub can stall on big files while small
        // requests work), then the hub itself. Two tries per computer, three for the hub; resumes across them.
        java.util.List<Object[]> sources = new java.util.ArrayList<>();
        for (JSONObject pc : AlfredoService.computers(c)) sources.add(new Object[] { pc, 2 });
        sources.add(new Object[] { null, 3 });
        int planned = 0;
        for (Object[] src : sources) planned += (int) src[1];
        tries = planned;
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        IOException last = null;
        long lastNote = 0;
        for (Object[] src : sources) {
            JSONObject pc = (JSONObject) src[0];
            via = pc == null ? "the download site" : pc.optString("name", "your computer");
            for (int t = 0; t < (int) src[1] && done < want; t++) {
                attempt++;
                if (t > 0) { try { Thread.sleep(2000L * t); } catch (InterruptedException ignored) {} }
                HttpURLConnection con = null;
                try {
                    con = pc == null ? get(c, "/api/release/file/" + file, done) : fromComputer(c, pc, file, done);
                    boolean resumed = done > 0 && con.getResponseCode() == 206;
                    if (!resumed) { done = 0; sha.reset(); }  // the whole file came: start over
                    try (InputStream in = con.getInputStream(); OutputStream out = new FileOutputStream(apk, resumed)) {
                        byte[] buf = new byte[65536];
                        for (int n; (n = in.read(buf)) > 0; ) {
                            out.write(buf, 0, n); sha.update(buf, 0, n); done += n;
                            if (done > want) throw new IOException("the download is bigger than the release");
                            long now = System.currentTimeMillis();
                            if (now - lastNote > 1000) { lastNote = now; progress(c, (int) (done * 100 / want)); }
                        }
                    }
                    last = null;
                } catch (IOException e) {
                    last = e;
                    if (pc == null && e.getMessage() != null && e.getMessage().contains("update key")) throw e;
                    if (pc != null && e.getMessage() != null && e.getMessage().startsWith("answered")) break;  // this computer can't: next
                } finally {
                    if (con != null) con.disconnect();
                }
            }
            if (done >= want) break;
        }
        if (done < want) throw new IOException("the connection kept dropping (" + (done * 100 / Math.max(1, want)) + "% after "
                + attempt + " tries" + (last != null && last.getMessage() != null ? ": " + last.getMessage() : "") + ")");
        if (done != want || !hex(sha.digest()).equals(m.optString("sha256")))
            throw new IOException("the download doesn't match the release");
    }

    /** The update file through a paired computer (server.py /api/phone-update), resuming at from. */
    private static HttpURLConnection fromComputer(Context c, JSONObject pc, String file, long from) throws IOException {
        String server = pc.optString("server").replaceAll("/+$", "");
        HttpURLConnection con = (HttpURLConnection) new URL(server + "/api/phone-update/" + file).openConnection();
        con.setConnectTimeout(8000);
        con.setReadTimeout(STALL_MS + 15000);  // the computer may first fetch it from the hub
        con.setRequestProperty("Authorization", "Bearer " + pc.optString("token"));
        con.setRequestProperty("X-Update-Key", key(c));
        con.setRequestProperty("User-Agent", "Alfred-Android-updater");
        con.setRequestProperty("Accept-Encoding", "identity");
        if (from > 0) con.setRequestProperty("Range", "bytes=" + from + "-");
        int code = con.getResponseCode();
        if (code >= 400) throw new IOException("answered " + code);
        return con;
    }

    /** A quiet progress notification while downloading; pct < 0 removes it. */
    private static void progress(Context c, int pct) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (pct < 0) { nm.cancel(NOTIFY_ID + 1); return; }
        NotificationChannel ch = new NotificationChannel(CHANNEL + "_progress", "Update download", NotificationManager.IMPORTANCE_LOW);
        ch.setSound(null, null);
        nm.createNotificationChannel(ch);
        nm.notify(NOTIFY_ID + 1, new Notification.Builder(c, CHANNEL + "_progress")
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle("Downloading Alfred update")
                .setContentText(pct + "%" + (via.isEmpty() ? "" : " · via " + via) + (attempt > 1 ? " · try " + attempt + " of " + tries : ""))
                .setProgress(100, pct, false)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setContentIntent(AlfredoService.openApp(c, false))
                .build());
    }

    /** Android reports back here: either it needs the person's OK (show its screen) or it's done. */
    static volatile Intent confirm;  // Android's install screen, waiting to be opened (state "confirm")

    /** The app's window while it's in front (MainActivity onResume/onPause), so the receiver can open the screen through it. */
    static volatile Activity front;

    /**
     * Opens the waiting install screen from the app's own window, once: the same screen opened a second
     * time for one session (e.g. again on onResume after the person tapped Install) makes Android drop the
     * session ("INSTALL_FAILED_INTERNAL_ERROR: Session destroyed"). True if it opened.
     */
    static synchronized boolean openConfirm(Activity a) {
        Intent ask = confirm;
        if (ask == null || !"confirm".equals(state)) return false;
        confirm = null;
        state = "installing";
        a.getSystemService(NotificationManager.class).cancel(NOTIFY_ID + 2);
        try { a.startActivity(ask); return true; }
        catch (Exception e) { state = "error"; error = "Couldn't open Android's install screen: " + e.getMessage(); return false; }
    }

    /** "Tap to install": opens Alfred's window, which opens the install screen (once) in onResume. */
    private static void askNotification(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel(CHANNEL, "Updates", NotificationManager.IMPORTANCE_DEFAULT));
        PendingIntent pi = AlfredoService.openApp(c, false);
        nm.notify(NOTIFY_ID + 2, new Notification.Builder(c, CHANNEL)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle("Alfred update downloaded")
                .setContentText("Tap to install it.")
                .setContentIntent(pi)
                .setAutoCancel(true)
                .build());
    }

    public static class InstallReceiver extends BroadcastReceiver {
        @Override public void onReceive(Context c, Intent i) {
            int status = i.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
            if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                // Android's "Install?" screen. Newer Android (Samsung, 16) blocks opening it from here, a
                // broadcast, so it's only ever opened by the app's window, exactly once (openConfirm): now if
                // the window is in front, else on its next onResume, which the notification leads to.
                Intent ask = i.getParcelableExtra(Intent.EXTRA_INTENT);
                if (ask == null) { state = "error"; error = "Android didn't offer to install it."; return; }
                ask.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                confirm = ask;
                state = "confirm";
                Activity a = front;
                if (a != null) a.runOnUiThread(() -> openConfirm(a));
                else askNotification(c);
                return;
            }
            confirm = null;
            c.getSystemService(NotificationManager.class).cancel(NOTIFY_ID + 2);
            if (status == PackageInstaller.STATUS_SUCCESS) { state = "idle"; error = ""; return; }
            state = "error";
            String msg = i.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
            error = status == PackageInstaller.STATUS_FAILURE_ABORTED ? "Update cancelled."
                    : "Update failed" + (msg == null ? "." : ": " + msg);
        }
    }

    private static String read(InputStream in) throws IOException {
        java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
        return out.toString("UTF-8");
    }

    private static String hex(byte[] b) {
        StringBuilder s = new StringBuilder();
        for (byte x : b) s.append(String.format("%02x", x));
        return s.toString();
    }
}
