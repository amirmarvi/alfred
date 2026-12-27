package app.alfredo;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.content.Context;
import android.os.Build;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * The brief on Samsung's own Always On Display and lock screen: an Android 16 "Live Update"
 * (a promoted ongoing notification). One UI 8 puts Live Updates in the Now Bar, which shows on
 * the AOD and lock screen, drawn by Samsung in its own dark style. Apps get no other way onto
 * Samsung's AOD. Older phones show it as an ordinary quiet notification.
 *
 * Kept up to date by Brief.save. Short and discreet (it's public on the lock screen): a headline,
 * one line per computer, the city, and a status chip like "3/3".
 * Setting: prefs "alfredo_lock", key "live". Users can still switch Live Updates off per app.
 */
final class LiveBrief {
    private LiveBrief() { }

    // High importance like LiveBridge's Live Update channel (One UI's Now Bar wants it), but silent.
    // A new id: Android never changes an existing channel's importance. The old "brief" one is deleted.
    static final String CH = "brief_live";
    private static final int ID = 2;

    static boolean enabled(Context ctx) { return LockActivity.Lock.p(ctx).getBoolean("live", false); }

    static void set(Context ctx, boolean on) {
        LockActivity.Lock.p(ctx).edit().putBoolean("live", on).apply();
        if (on) { show(ctx, Brief.load(ctx)); Brief.refreshAsync(ctx, null); AlfredoService.start(ctx); }
        else { stop(); ctx.getSystemService(NotificationManager.class).cancel(ID); }
    }

    /** Android 16+: whether the system lets this app's Live Updates be promoted (Now Bar / AOD). */
    static boolean promotable(Context ctx) {
        if (Build.VERSION.SDK_INT < 36) return false;
        try { return ctx.getSystemService(NotificationManager.class).canPostPromotedNotifications(); }
        catch (Throwable t) { return false; }
    }

    /** What Android thinks of the brief right now, for the panel's check line. */
    static JSONObject diag(Context ctx) {
        JSONObject d = new JSONObject();
        try {
            NotificationManager nm = ctx.getSystemService(NotificationManager.class);
            d.put("package", ctx.getPackageName()).put("sdk", Build.VERSION.SDK_INT)
             .put("notifications", nm.areNotificationsEnabled()).put("promotable", promotable(ctx));
            NotificationChannel ch = nm.getNotificationChannel(CH);
            d.put("channel", ch == null ? -1 : ch.getImportance());
            JSONArray pcs = Brief.load(ctx).optJSONArray("computers");
            d.put("computers", pcs == null ? 0 : pcs.length());
            boolean posted = false, flagged = false, shaped = false;
            for (android.service.notification.StatusBarNotification sbn : nm.getActiveNotifications()) {
                if (sbn.getId() != ID) continue;
                posted = true;
                Notification n = sbn.getNotification();
                if (Build.VERSION.SDK_INT >= 36) {
                    flagged = (n.flags & Notification.FLAG_PROMOTED_ONGOING) != 0;
                    shaped = n.hasPromotableCharacteristics();
                }
            }
            d.put("posted", posted).put("promoted", flagged).put("shape_ok", shaped);
        } catch (Throwable t) { try { d.put("error", String.valueOf(t)); } catch (Exception ignored) { } }
        return d;
    }

    static void channel(Context ctx) {
        // Default importance (Live Updates can't be on a minimal channel), but silent and without a peek.
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm.getNotificationChannel("brief") != null) nm.deleteNotificationChannel("brief");
        NotificationChannel ch = new NotificationChannel(CH, "Brief on the lock screen and Always On", NotificationManager.IMPORTANCE_HIGH);
        ch.setSound(null, null);
        ch.enableVibration(false);
        ch.setShowBadge(false);
        ch.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        nm.createNotificationChannel(ch);
    }

    // The Now Bar shows one short page at a time; Alfred turns them every ROTATE_MS: the summary, each
    // computer, the city, the next reminder. Changing the text in place is the only motion the Now Bar allows.
    private static final long ROTATE_MS = 5000;
    private static final android.os.Handler H = new android.os.Handler(android.os.Looper.getMainLooper());
    private static Context app;
    private static java.util.List<String[]> pages = new java.util.ArrayList<>();
    private static int page = 0;
    private static Notification.Builder base;
    private static String chipText = "";
    private static boolean allWell = true;
    private static final Runnable ROTATE = new Runnable() {
        @Override public void run() {
            if (app == null || !enabled(app) || pages.size() < 2) return;
            page = (page + 1) % pages.size();
            post(app);
            H.postDelayed(this, ROTATE_MS);
        }
    };

    static void stop() { H.removeCallbacks(ROTATE); }

    private static String pct(JSONObject p, String key, String label) {
        return p.has(key) ? label + " " + p.optInt(key) + "%" : null;
    }

    private static String join(String... parts) {
        StringBuilder sb = new StringBuilder();
        for (String x : parts) if (x != null && !x.isEmpty()) { if (sb.length() > 0) sb.append(" · "); sb.append(x); }
        return sb.toString();
    }

    static void show(Context ctx, JSONObject b) {
        if (!enabled(ctx)) { stop(); return; }
        JSONArray pcs = b.optJSONArray("computers");
        if (pcs == null || pcs.length() == 0) return;
        app = ctx.getApplicationContext();
        channel(app);
        int up = 0, bad = 0;
        StringBuilder lines = new StringBuilder(), shortLine = new StringBuilder();
        String worst = null;
        java.util.List<String[]> pg = new java.util.ArrayList<>();
        for (int i = 0; i < pcs.length(); i++) {
            JSONObject p = pcs.optJSONObject(i);
            String name = p.optString("name");
            boolean on = p.optBoolean("online");
            int issues = p.optInt("issues");
            boolean ok = on && issues == 0 && "ok".equals(p.optString("health", "ok"));
            if (on) up++;
            String iss = issues > 0 ? issues + (issues == 1 ? " issue" : " issues") : null;
            if (!ok) { bad++; if (worst == null) worst = name + (on ? iss != null ? ": " + iss : ": needs a look" : " is out of reach"); }
            String state = !on ? "away" : iss != null ? iss : p.has("cpu") ? "cpu " + p.optInt("cpu") + "%" : "well";
            if (lines.length() > 0) lines.append('\n');
            lines.append(ok ? "● " : "○ ").append(name).append("  ").append(state);
            if (shortLine.length() > 0) shortLine.append(" · ");
            shortLine.append(name).append(' ').append(on ? (issues > 0 ? "!" : "✓") : "–");
            if (!on) {
                long seen = p.optLong("seen");
                long min = seen > 0 ? (System.currentTimeMillis() - seen) / 60000 : -1;
                pg.add(new String[] { name + " · away", min < 0 ? "out of reach" : min < 60 ? "seen " + min + " min ago" : "seen " + (min / 60) + " h ago" });
            } else {
                String dock = p.has("docker_all") ? "docker " + p.optInt("docker_run") + "/" + p.optInt("docker_all") : null;
                pg.add(new String[] { join(name, iss != null ? iss : pct(p, "cpu", "cpu")),
                        join(pct(p, "mem", "ram"), pct(p, "disk", "disk"), pct(p, "battery", "bat"), dock) });
            }
        }
        JSONObject c = b.optJSONObject("cluster");
        if (c != null && c.optInt("nodes") > 0) {
            boolean down = c.optInt("ready") < c.optInt("nodes");
            if (down) { bad++; if (worst == null) worst = "City: " + c.optInt("ready") + "/" + c.optInt("nodes") + " nodes ready"; }
            lines.append('\n').append(down ? "○ " : "● ").append("City  ").append(c.optInt("ready")).append('/').append(c.optInt("nodes")).append(" nodes");
            shortLine.append(" · City ").append(c.optInt("ready")).append('/').append(c.optInt("nodes"));
            int w = c.optInt("warnings");
            pg.add(new String[] { "City · " + c.optInt("ready") + "/" + c.optInt("nodes") + " nodes",
                    join(c.optInt("pods") > 0 ? c.optInt("run") + "/" + c.optInt("pods") + " pods running" : null,
                         w > 0 ? w + (w == 1 ? " warning" : " warnings") : null, c.optBoolean("stale") ? "a while ago" : null) });
        }
        JSONArray r = b.optJSONArray("reminders");
        JSONObject next = r == null ? null : r.optJSONObject(0);
        if (next != null) {
            boolean ringing = "ringing".equals(next.optString("state")) || next.optLong("next") <= 0;
            String when = ringing ? "now" : new java.text.SimpleDateFormat(
                    android.text.format.DateUtils.isToday(next.optLong("next") * 1000) ? "HH:mm" : "EEE HH:mm",
                    java.util.Locale.getDefault()).format(new java.util.Date(next.optLong("next") * 1000));
            String text = next.optString("text");
            if (text.length() > 48) text = text.substring(0, 47) + "…";
            pg.add(new String[] { (ringing ? "Reminder · now" : "Next · " + when), text });
        }
        String title = bad == 0 ? "All well in the cave" : bad == 1 ? worst : bad + " things want a look";
        chipText = bad == 0 ? up + "/" + pcs.length() : "!" + bad;
        allWell = bad == 0;
        pg.add(0, new String[] { bad == 0 ? "All well · " + up + "/" + pcs.length() + " online" : bad == 1 ? worst : bad + " want a look",
                shortLine.toString() });

        Notification.Builder nb = new Notification.Builder(app, CH)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle(title)
                .setContentText(shortLine.toString())
                .setSubText("Alfred")
                .setColor(bad == 0 ? 0xFF4CAF50 : 0xFFFFA000)
                .setStyle(new Notification.BigTextStyle().bigText(lines.toString()))
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setShowWhen(false)
                .setCategory(Notification.CATEGORY_STATUS)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setContentIntent(AlfredoService.openApp(app, false));
        if (Build.VERSION.SDK_INT >= 36) {
            try {
                nb.setRequestPromotedOngoing(true);
                nb.setShortCriticalText(chipText);
            } catch (Throwable ignored) { }
        }
        base = nb;
        pages = pg;
        if (page >= pages.size()) page = 0;
        post(app);
        stop();
        if (pages.size() > 1) H.postDelayed(ROTATE, ROTATE_MS);
    }

    /** Posts the notification with the current page in Samsung's Now Bar fields. */
    private static void post(Context ctx) {
        Notification.Builder nb = base;
        if (nb == null || pages.isEmpty()) return;
        String[] pg = pages.get(page);
        // Samsung's own Live Notification fields (One UI 7+), which its Now Bar and status chip read for
        // allowlisted apps; other phones ignore them. setExtras replaces the last page's set.
        android.os.Bundle sem = new android.os.Bundle();
        String k = "android.ongoingActivityNoti.";
        sem.putInt(k + "style", 1);
        sem.putString(k + "primaryInfo", pg[0]);
        sem.putString(k + "secondaryInfo", pg[1]);
        sem.putString(k + "chipExpandedText", chipText);
        sem.putInt(k + "chipBgColor", allWell ? 0xFF2E7D32 : 0xFFE65100);
        sem.putParcelable(k + "chipIcon", android.graphics.drawable.Icon.createWithResource(ctx, R.drawable.ic_stat));
        sem.putString(k + "nowbarPrimaryInfo", pg[0]);
        sem.putString(k + "nowbarSecondaryInfo", pg[1]);
        nb.setExtras(sem);
        try { ctx.getSystemService(NotificationManager.class).notify(ID, nb.build()); } catch (Exception ignored) { }
    }
}
