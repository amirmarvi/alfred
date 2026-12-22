package app.alfredo;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.media.AudioAttributes;
import android.media.RingtoneManager;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;

/**
 * Reminders on the phone. The computers ring them and the phone hears it through /api/events;
 * the phone also sets its own alarm for each reminder's next time (from /api/reminders), so a
 * reminder still rings when no computer can be reached.
 *
 * One notification per occurrence, whichever computer (or the phone's own alarm) brings it first:
 * "shown" (SharedPreferences "alfredo_rem") remembers the last occurrence shown per reminder.
 * Done / Snooze go to the computer it came from, or any other paired computer if that one is out
 * of reach (they share one list, so any of them will do).
 */
public final class Reminders {
    static final String CH = "reminders";
    private static final String PREFS = "alfredo_rem";

    private Reminders() { }

    static void channel(Context ctx) {
        NotificationChannel ch = new NotificationChannel(CH, "Reminders", NotificationManager.IMPORTANCE_HIGH);
        ch.setDescription("Reminders you set with Alfred, on time even when the computer is off");
        ch.enableVibration(true);
        ch.setVibrationPattern(new long[]{0, 400, 200, 400, 200, 400});
        ch.setSound(RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION),
                new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build());
        ch.setBypassDnd(false);
        ctx.getSystemService(NotificationManager.class).createNotificationChannel(ch);
    }

    private static SharedPreferences prefs(Context ctx) { return ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE); }

    static int notifId(String rid) { return ("rem-" + rid).hashCode(); }

    /** True (and remembered) if this occurrence hasn't been shown yet. */
    static synchronized boolean claim(Context ctx, String rid, long occurrence) {
        SharedPreferences p = prefs(ctx);
        if (p.getLong("shown." + rid, 0) >= occurrence) return false;
        p.edit().putLong("shown." + rid, occurrence).apply();
        return true;
    }

    /**
     * Show a ringing reminder. ev: {"id", "text", "occurrence" (epoch s), "missed", "when", "repeat", "from"}.
     * pcId: the computer it came from (null when the phone's own alarm rang it).
     */
    static void show(Context ctx, String pcId, JSONObject ev, boolean silentClaim) {
        String rid = ev.optString("id");
        long occ = (long) ev.optDouble("occurrence", 0);
        if (!ev.optBoolean("phone", true)) return; // set to ring only on computers
        if (rid.isEmpty() || occ <= 0 || !claim(ctx, rid, occ)) return;
        prefs(ctx).edit().putString("text." + rid, ev.optString("text", "")).apply();
        if (silentClaim) return; // the app is on screen and shows it itself
        channel(ctx);
        boolean missed = ev.optBoolean("missed", false);
        String when = ev.optString("when", "");
        String repeat = ev.optString("repeat", "");
        String title = (missed ? "Missed reminder" : "Reminder") + (when.isEmpty() ? "" : ", " + when);
        String text = ev.optString("text", "");
        Notification.Builder b = new Notification.Builder(ctx, CH)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle(title)
                .setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text + (repeat.isEmpty() ? "" : "\n" + repeat)))
                .setCategory(Notification.CATEGORY_REMINDER)
                .setWhen(occ * 1000).setShowWhen(true)
                .setAutoCancel(true)
                .setVisibility(Notification.VISIBILITY_PRIVATE)
                .setContentIntent(AlfredoService.openApp(ctx, false, pcId))
                .addAction(action(ctx, pcId, rid, occ, "done", "Done"))
                .addAction(action(ctx, pcId, rid, occ, "10", "Snooze 10 min"))
                .addAction(action(ctx, pcId, rid, occ, "60", "1 hour"));
        String from = ev.optString("from", "");
        if (!from.isEmpty() && AlfredoService.computers(ctx).size() > 1) b.setSubText(from);
        ctx.getSystemService(NotificationManager.class).notify(notifId(rid), b.build());
    }

    private static Notification.Action action(Context ctx, String pcId, String rid, long occ, String what, String label) {
        Intent i = new Intent(ctx, ActionReceiver.class).putExtra("computer", pcId).putExtra("id", rid)
                .putExtra("occurrence", occ).putExtra("what", what);
        PendingIntent pi = PendingIntent.getBroadcast(ctx, (rid + what).hashCode(), i,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        return new Notification.Action.Builder(null, label, pi).build();
    }

    /** Computers to try for a change: the one it came from first, then the rest. */
    static List<JSONObject> order(Context ctx, String pcId) {
        List<JSONObject> all = AlfredoService.computers(ctx), out = new ArrayList<>();
        for (JSONObject pc : all) if (pc.optString("id").equals(pcId)) out.add(pc);
        for (JSONObject pc : all) if (!pc.optString("id").equals(pcId)) out.add(pc);
        return out;
    }

    // ---------------------------------------------------------------- the phone's own alarms

    /** Set an alarm for each reminder's next time; drop alarms for ones that are gone. items: /api/reminders "items". */
    static synchronized void schedule(Context ctx, String pcId, JSONArray items) {
        AlarmManager am = ctx.getSystemService(AlarmManager.class);
        SharedPreferences p = prefs(ctx);
        JSONObject old;
        try { old = new JSONObject(p.getString("alarms", "{}")); } catch (Exception e) { old = new JSONObject(); }
        JSONObject now = new JSONObject();
        long nowS = System.currentTimeMillis() / 1000;
        for (int i = 0; items != null && i < items.length(); i++) {
            JSONObject r = items.optJSONObject(i);
            if (r == null || r.isNull("next")) continue;
            String state = r.optString("state");
            if (state.equals("done") || state.equals("paused")) continue;
            JSONArray where = r.optJSONArray("where");
            if (where != null && !where.toString().contains("\"phone\"")) continue; // not for the phone
            long next = (long) r.optDouble("next", 0);
            if (next <= nowS) continue;
            String rid = r.optString("id");
            try {
                now.put(rid, next);
                JSONObject ev = new JSONObject().put("id", rid).put("text", r.optString("text")).put("occurrence", next)
                        .put("repeat", r.optString("repeat_label")).put("from", r.optString("from"))
                        .put("when", new java.text.SimpleDateFormat("HH:mm", java.util.Locale.ROOT).format(new java.util.Date(next * 1000)));
                PendingIntent pi = alarmIntent(ctx, rid, ev, pcId);
                if (old.optLong(rid, 0) == next) continue; // already set for that time
                setAlarm(am, next * 1000, pi);
            } catch (Exception ignored) { }
        }
        for (Iterator<String> it = old.keys(); it.hasNext(); ) {
            String rid = it.next();
            if (!now.has(rid)) am.cancel(alarmIntent(ctx, rid, null, pcId));
        }
        p.edit().putString("alarms", now.toString()).apply();
    }

    /** No computer answered a Snooze: the phone rings it again by itself (the computers learn later or not at all). */
    static void snoozeHere(Context ctx, String pcId, String rid, int minutes) {
        long at = System.currentTimeMillis() / 1000 + minutes * 60L;
        try {
            JSONObject ev = new JSONObject().put("id", rid).put("text", prefs(ctx).getString("text." + rid, "Reminder"))
                    .put("occurrence", at).put("when", new java.text.SimpleDateFormat("HH:mm", java.util.Locale.ROOT).format(new java.util.Date(at * 1000)));
            AlarmManager am = ctx.getSystemService(AlarmManager.class);
            PendingIntent pi = alarmIntent(ctx, rid, ev, pcId);
            setAlarm(am, at * 1000, pi);
        } catch (Exception ignored) { }
    }

    private static void setAlarm(AlarmManager am, long atMs, PendingIntent pi) {
        if (android.os.Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms()) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, atMs, pi);
        else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, atMs, pi); // a few minutes late at worst
    }

    private static PendingIntent alarmIntent(Context ctx, String rid, JSONObject ev, String pcId) {
        Intent i = new Intent(ctx, AlarmReceiver.class).setAction("app.alfredo.REMINDER." + rid);
        if (ev != null) i.putExtra("ev", ev.toString()).putExtra("computer", pcId);
        return PendingIntent.getBroadcast(ctx, notifId(rid), i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    /** The phone's own alarm went off. If a computer already rang it, nothing more happens. */
    public static class AlarmReceiver extends BroadcastReceiver {
        @Override
        public void onReceive(Context ctx, Intent intent) {
            try {
                JSONObject ev = new JSONObject(intent.getStringExtra("ev"));
                // give the computers a moment (a receiver gets ~10 s): if one rings it first, that one is shown
                PendingResult pending = goAsync();
                new Thread(() -> {
                    try { Thread.sleep(6000); } catch (InterruptedException ignored) { }
                    show(ctx, intent.getStringExtra("computer"), ev, false);
                    try {
                        JSONObject a = new JSONObject(prefs(ctx).getString("alarms", "{}"));
                        a.remove(ev.optString("id"));
                        prefs(ctx).edit().putString("alarms", a.toString()).apply();
                    } catch (Exception ignored) { }
                    pending.finish();
                }).start();
            } catch (Exception ignored) { }
        }
    }

    /** Done / Snooze from the notification. */
    public static class ActionReceiver extends BroadcastReceiver {
        @Override
        public void onReceive(Context ctx, Intent intent) {
            String pcId = intent.getStringExtra("computer"), rid = intent.getStringExtra("id"), what = intent.getStringExtra("what");
            long occ = intent.getLongExtra("occurrence", 0);
            ctx.getSystemService(NotificationManager.class).cancel(notifId(rid));
            PendingResult pending = goAsync();
            new Thread(() -> {
                try {
                    boolean done = "done".equals(what);
                    String path = "/api/reminders/" + rid + (done ? "/done" : "/snooze");
                    String body = done ? new JSONObject().put("occurrence", occ).toString()
                            : new JSONObject().put("minutes", Integer.parseInt(what)).toString();
                    boolean reached = false;
                    for (JSONObject pc : order(ctx, pcId)) {
                        try { AlfredoService.http(pc, "POST", path, body, 8000); reached = true; break; }
                        catch (Exception ignored) { }
                    }
                    if (!reached && !done) snoozeHere(ctx, pcId, rid, Integer.parseInt(what));
                } catch (Exception ignored) { }
                pending.finish();
            }).start();
        }
    }
}
