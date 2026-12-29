package app.alfredo;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.service.quicksettings.TileService;
import android.widget.RemoteViews;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Keeps one quiet line open to every paired computer while the app is closed and turns what
 * arrives into notifications: approvals (Run it / Don't run, phone must be unlocked), finished
 * answers, and things the watchdog noticed. One thread per computer, each long-polling /api/events.
 *
 * Config (SharedPreferences "alfredo", key "config", written by the page):
 *   {"computers": [{"id", "name", "server", "token"}], "current": id, "server": .., "token": .., ...}
 * "server"/"token" are always the computer in use; older single-computer configs have only those.
 */
public class AlfredoService extends Service {
    static final String CH_SERVICE = "service", CH_APPROVALS = "approvals", CH_REPLIES = "replies", CH_WATCH = "watch", CH_QUIET = "quiet";
    private static final int ONGOING_ID = 1;
    private final Map<String, Watcher> watchers = new ConcurrentHashMap<>();

    public static void start(Context ctx) {
        if (computers(ctx).isEmpty()) return;
        try { ctx.startForegroundService(new Intent(ctx, AlfredoService.class)); } catch (Exception ignored) { }
    }

    /** Every paired computer: {"id", "name", "server", "token"}. */
    static List<JSONObject> computers(Context ctx) {
        JSONObject c = config(ctx);
        List<JSONObject> out = new ArrayList<>();
        JSONArray list = c.optJSONArray("computers");
        if (list != null) {
            for (int i = 0; i < list.length(); i++) {
                JSONObject pc = list.optJSONObject(i);
                if (pc != null && !pc.optString("token").isEmpty() && !pc.optString("server").isEmpty()) out.add(pc);
            }
        } else if (!c.optString("token").isEmpty() && !c.optString("server").isEmpty()) {
            try { out.add(new JSONObject().put("id", "main").put("name", "Computer").put("server", c.optString("server")).put("token", c.optString("token"))); }
            catch (Exception ignored) { }
        }
        return out;
    }

    static JSONObject computer(Context ctx, String id) {
        for (JSONObject pc : computers(ctx)) if (pc.optString("id").equals(id)) return pc;
        return null;
    }

    static String currentId(Context ctx) { return config(ctx).optString("current", "main"); }

    /** Make a computer the one in use (a notification for it was tapped). True if it changed. */
    static boolean useComputer(Context ctx, String id) {
        if (id == null || id.equals(currentId(ctx))) return false;
        JSONObject pc = computer(ctx, id);
        if (pc == null) return false;
        try {
            JSONObject c = config(ctx);
            c.put("current", id).put("server", pc.optString("server")).put("token", pc.optString("token"));
            ctx.getSharedPreferences("alfredo", MODE_PRIVATE).edit().putString("config", c.toString()).commit();
            return true;
        } catch (Exception e) { return false; }
    }

    static JSONObject config(Context ctx) {
        try { return new JSONObject(ctx.getSharedPreferences("alfredo", MODE_PRIVATE).getString("config", "{}")); }
        catch (Exception e) { return new JSONObject(); }
    }

    static String http(Context ctx, String method, String path, String body, int timeoutMs) throws Exception {
        return http(config(ctx), method, path, body, timeoutMs);
    }

    static String http(JSONObject pc, String method, String path, String body, int timeoutMs) throws Exception {
        String server = pc.optString("server", ""), token = pc.optString("token", "");
        if (server.isEmpty() || token.isEmpty()) throw new SecurityException("not paired");
        HttpURLConnection con = (HttpURLConnection) new URL(server.replaceAll("/$", "") + path).openConnection();
        con.setRequestMethod(method);
        con.setConnectTimeout(8000);
        con.setReadTimeout(timeoutMs);
        con.setRequestProperty("Authorization", "Bearer " + token);
        if (body != null) {
            con.setDoOutput(true);
            con.setRequestProperty("Content-Type", "application/json");
            try (OutputStream o = con.getOutputStream()) { o.write(body.getBytes(StandardCharsets.UTF_8)); }
        }
        int code = con.getResponseCode();
        if (code == 401) throw new SecurityException("unpaired");
        if (code >= 400) throw new IllegalStateException("HTTP " + code);
        try (InputStream in = con.getInputStream()) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
            return out.toString("UTF-8");
        }
    }

    static void channels(Context ctx) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel(CH_SERVICE, "Staying in touch", NotificationManager.IMPORTANCE_MIN));
        nm.createNotificationChannel(new NotificationChannel(CH_APPROVALS, "Needs your go-ahead", NotificationManager.IMPORTANCE_HIGH));
        nm.createNotificationChannel(new NotificationChannel(CH_REPLIES, "Answers", NotificationManager.IMPORTANCE_DEFAULT));
        nm.createNotificationChannel(new NotificationChannel(CH_WATCH, "Things Alfred noticed", NotificationManager.IMPORTANCE_HIGH));
        NotificationChannel quiet = new NotificationChannel(CH_QUIET, "Quiet during Focus", NotificationManager.IMPORTANCE_LOW);
        quiet.setSound(null, null);
        quiet.enableVibration(false);
        nm.createNotificationChannel(quiet);
        Reminders.channel(ctx);
    }

    static PendingIntent openApp(Context ctx, boolean listen) { return openApp(ctx, listen, null); }

    /** Opens Alfred; with a computer id, on that computer. */
    static PendingIntent openApp(Context ctx, boolean listen, String computerId) {
        Intent i = new Intent(ctx, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP)
                .putExtra("listen", listen);
        if (computerId != null) i.putExtra("computer", computerId);
        int code = (listen ? 2 : 1) + (computerId == null ? 0 : 31 * computerId.hashCode());
        return PendingIntent.getActivity(ctx, code, i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    @Override
    public void onCreate() {
        super.onCreate();
        channels(this);
        Notification n = new Notification.Builder(this, CH_SERVICE)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle("Alfred is keeping an eye out")
                .setContentText("You'll hear about approvals, answers and problems.")
                .setContentIntent(openApp(this, false))
                .setOngoing(true)
                .build();
        if (Build.VERSION.SDK_INT >= 34) startForeground(ONGOING_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_REMOTE_MESSAGING);
        else startForeground(ONGOING_ID, n);
        updateTick.run();
        IntentFilter f = new IntentFilter(Intent.ACTION_SCREEN_OFF);
        f.addAction(Intent.ACTION_USER_PRESENT);
        registerReceiver(screen, f, Context.RECEIVER_NOT_EXPORTED);
        updateHandler.postDelayed(briefTick, 5000);
        LiveBrief.show(this, Brief.load(this)); // back after a restart: the Live Update returns at once
    }

    // The lock screen and the Always On widget: Alfred goes above the lock as the screen goes off,
    // and the brief is fetched then, on unlock, and every 15 minutes while a widget wants it.
    private final BroadcastReceiver screen = new BroadcastReceiver() {
        @Override public void onReceive(Context ctx, Intent i) {
            if (Intent.ACTION_SCREEN_OFF.equals(i.getAction())) {
                LockActivity.maybeShow(ctx);
                if (wanted(ctx)) Brief.refreshIfOlder(ctx, 60_000L);
            } else {
                LockActivity.resting = false; // unlocked: the Always On may light again next time
                if (Brief.anyWidgets(ctx)) Brief.refreshIfOlder(ctx, 2 * 60_000L);
            }
        }
    };
    private static boolean wanted(Context c) {
        return Brief.anyWidgets(c) || LockActivity.Lock.enabled(c) || LockActivity.Lock.aod(c) || LiveBrief.enabled(c);
    }
    private final Runnable briefTick = new Runnable() {
        @Override public void run() {
            if (wanted(AlfredoService.this))
                Brief.refreshIfOlder(AlfredoService.this, 10 * 60_000L);
            updateHandler.postDelayed(this, 15 * 60_000L);
        }
    };

    // Looks for a new version of this app every hour; Updates asks the hub at most once an hour.
    private final android.os.Handler updateHandler = new android.os.Handler(android.os.Looper.getMainLooper());
    private final Runnable updateTick = new Runnable() {
        @Override public void run() {
            Updates.maybeCheck(AlfredoService.this, true, Updates.EVERY_MS, null);
            updateHandler.postDelayed(this, 3600_000L);
        }
    };

    /** Called whenever the computers change (the page saved its config): one watcher per computer. */
    @Override
    public synchronized int onStartCommand(Intent intent, int flags, int startId) {
        List<JSONObject> list = computers(this);
        Set<String> keep = new HashSet<>();
        for (JSONObject pc : list) {
            String key = pc.optString("id") + "|" + pc.optString("server") + "|" + pc.optString("token");
            keep.add(key);
            if (!watchers.containsKey(key)) {
                Watcher w = new Watcher(pc);
                watchers.put(key, w);
                w.start();
            }
        }
        for (String key : new ArrayList<>(watchers.keySet())) {
            if (!keep.contains(key)) { Watcher w = watchers.remove(key); if (w != null) w.halt(); }
        }
        if (watchers.isEmpty()) stopSelf();
        return START_STICKY;
    }

    /** One computer's line: long-polls its /api/events and turns them into notifications. */
    private class Watcher extends Thread {
        final JSONObject pc;
        volatile boolean running = true;
        String remRev = "";

        Watcher(JSONObject pc) { super("alfredo-events-" + pc.optString("id")); this.pc = pc; }

        void halt() { running = false; interrupt(); }

        @Override
        public void run() {
            long since = -1;
            int backoff = 2000;
            while (running) {
                try {
                    if (since < 0) { // first contact: don't replay what already happened
                        since = new JSONObject(http(pc, "GET", "/api/events?since=999999999&wait=0", null, 15000)).optLong("seq", 0);
                    }
                    JSONObject r = new JSONObject(http(pc, "GET", "/api/events?since=" + since + "&wait=25", null, 40000));
                    long seq = r.optLong("seq", since);
                    String rev = r.optString("reminders_rev", "");
                    if (!rev.isEmpty() && !rev.equals(remRev)) { // the reminder list changed: re-set the phone's own alarms
                        try {
                            JSONObject list = new JSONObject(http(pc, "GET", "/api/reminders", null, 15000));
                            Reminders.schedule(AlfredoService.this, pc.optString("id"), list.optJSONArray("items"));
                            remRev = rev;
                        } catch (SecurityException e) { throw e; } catch (Exception ignored) { }
                    }
                    if (seq < since) since = 0; // the core restarted
                    JSONObject foc = r.optJSONObject("focus");
                    boolean inFocus = foc != null && foc.optBoolean("active");
                    JSONArray evs = r.optJSONArray("events");
                    for (int i = 0; evs != null && i < evs.length(); i++) {
                        JSONObject ev = evs.getJSONObject(i);
                        since = Math.max(since, ev.optLong("seq"));
                        if (running) handle(pc, ev, inFocus);
                    }
                    since = Math.max(since, seq);
                    backoff = 2000;
                } catch (SecurityException unpaired) {
                    return; // this computer forgot the phone; the others carry on
                } catch (Exception e) {
                    try { Thread.sleep(backoff); } catch (InterruptedException ie) { return; }
                    backoff = Math.min(backoff * 2, 60000);
                }
            }
        }
    }

    private void handle(JSONObject pc, JSONObject ev, boolean inFocus) {
        NotificationManager nm = getSystemService(NotificationManager.class);
        String pcId = pc.optString("id");
        String type = ev.optString("type");
        String id = ev.optString("id");
        if (type.equals("approval_closed")) { nm.cancel((pcId + id).hashCode()); return; }
        if (type.equals("reminder")) { // one notification per ring, whichever computer brings it
            Reminders.show(this, pcId, ev, MainActivity.visible && pcId.equals(currentId(this)));
            return;
        }
        // The app on screen shows its own computer's events itself; the other computers still notify.
        if (MainActivity.visible && pcId.equals(currentId(this))) return;
        boolean several = computers(this).size() > 1;
        Notification.Builder b;
        switch (type) {
            case "approval": {
                boolean high = "high".equals(ev.optString("risk"));
                String ctx = ev.isNull("context") ? "" : ev.optString("context", "");
                String diff = ev.optString("diff", "");
                String body = !diff.isEmpty() ? diff : ev.optString("detail");
                if (body.length() > 1400) body = body.substring(0, 1400) + "…";
                b = new Notification.Builder(this, CH_APPROVALS)
                        .setContentTitle(ev.optString("title", "Alfred needs your go-ahead"))
                        .setContentText(ev.optString("detail"))
                        .setStyle(new Notification.BigTextStyle().bigText((ctx.isEmpty() ? "" : "Changes " + ctx + "\n") + body))
                        .setCategory(Notification.CATEGORY_REMINDER);
                if (high) b.setSubText("Open Alfred and hold to run"); // risky ones need the press-and-hold
                else {
                    b.addAction(action("Run it", pcId, id, true));
                    b.addAction(action("Don't run", pcId, id, false));
                }
                break;
            }
            case "turn_end": {
                String text = ev.optString("text", "").trim();
                if (text.isEmpty()) return;
                b = new Notification.Builder(this, inFocus ? CH_QUIET : CH_REPLIES)
                        .setContentTitle(ev.optString("rule").isEmpty() ? "Alfred" : ev.optString("rule"))
                        .setContentText(text)
                        .setStyle(new Notification.BigTextStyle().bigText(text.length() > 1200 ? text.substring(0, 1200) + "…" : text));
                id = ev.optString("rule").isEmpty() ? "reply" : "rule-" + ev.optLong("seq"); // each daily report stays
                break;
            }
            case "file": {
                b = new Notification.Builder(this, inFocus ? CH_QUIET : CH_REPLIES)
                        .setContentTitle("Alfred sent you a file")
                        .setContentText(ev.optString("name") + " · tap to open Alfred and save it");
                id = "file-" + ev.optString("id");
                break;
            }
            case "crew": { // a teammate's Alfred: a message, a task, an answer
                String text = ev.optString("text");
                boolean ring = ev.optBoolean("ring"); // an alarm: sounds like a reminder. A second key is given in the app, never here.
                boolean isKey = "key".equals(ev.optString("kind"));
                if (ring) Reminders.channel(this);
                String ch = ring ? Reminders.CH : isKey ? CH_APPROVALS : (inFocus ? CH_QUIET : CH_REPLIES);
                b = new Notification.Builder(this, ch)
                        .setContentTitle(ev.optString("title", "Crew"))
                        .setContentText(text)
                        .setStyle(new Notification.BigTextStyle().bigText(text));
                if ("offer".equals(ev.optString("kind"))) {
                    String item = ev.optString("item");
                    b.addAction(crewAction("Accept", pcId, item, "accept"));
                    b.addAction(crewAction("Decline", pcId, item, "decline"));
                    id = "crew-" + item;
                } else id = "crew-" + ev.optString("item", ev.optString("room", ev.optString("skill", ev.optString("alarm", ev.optString("key", ev.optString("ask", ev.optString("pid", "news")))))));
                break;
            }
            case "alert": {
                String level = ev.optString("level");
                boolean briefing = "briefing".equals(ev.optString("kind"));
                String ch = (inFocus && !"bad".equals(level)) ? CH_QUIET : CH_WATCH;
                b = new Notification.Builder(this, ch)
                        .setContentTitle(briefing ? "Your briefing" : level.equals("ok") ? "Sorted" : level.equals("bad") ? "Something's wrong" : "Worth a look")
                        .setContentText(ev.optString("text"))
                        .setStyle(new Notification.BigTextStyle().bigText(ev.optString("text")));
                id = "alert-" + ev.optLong("seq");
                break;
            }
            default:
                return;
        }
        if (several) b.setSubText(pc.optString("name", "Computer")); // which computer it came from
        b.setSmallIcon(R.drawable.ic_stat).setAutoCancel(true).setContentIntent(openApp(this, false, pcId))
                .setVisibility(Notification.VISIBILITY_PRIVATE);
        nm.notify((pcId + id).hashCode(), b.build());
    }

    private Notification.Action action(String label, String pcId, String id, boolean allow) {
        Intent i = new Intent(this, ActionReceiver.class).putExtra("computer", pcId).putExtra("id", id).putExtra("allow", allow);
        PendingIntent pi = PendingIntent.getBroadcast(this, (pcId + id + allow).hashCode(), i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        Notification.Action.Builder a = new Notification.Action.Builder(null, label, pi);
        if (Build.VERSION.SDK_INT >= 31) a.setAuthenticationRequired(true); // never from a locked phone
        return a.build();
    }

    private Notification.Action crewAction(String label, String pcId, String item, String act) {
        Intent i = new Intent(this, ActionReceiver.class).putExtra("computer", pcId).putExtra("item", item).putExtra("act", act);
        PendingIntent pi = PendingIntent.getBroadcast(this, (pcId + item + act).hashCode(), i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        Notification.Action.Builder a = new Notification.Action.Builder(null, label, pi);
        if (Build.VERSION.SDK_INT >= 31) a.setAuthenticationRequired(true); // never from a locked phone
        return a.build();
    }

    @Override public IBinder onBind(Intent i) { return null; }

    @Override
    public void onDestroy() {
        updateHandler.removeCallbacks(updateTick);
        updateHandler.removeCallbacks(briefTick);
        try { unregisterReceiver(screen); } catch (Exception ignored) { }
        for (Watcher w : watchers.values()) w.halt();
        watchers.clear();
        super.onDestroy();
    }

    /** "Run it" / "Don't run" pressed on a notification. */
    public static class ActionReceiver extends BroadcastReceiver {
        @Override
        public void onReceive(Context ctx, Intent intent) {
            String pcId = intent.getStringExtra("computer");
            String item = intent.getStringExtra("item"), act = intent.getStringExtra("act");
            String id = item != null ? "crew-" + item : intent.getStringExtra("id");
            boolean allow = intent.getBooleanExtra("allow", false);
            PendingResult pending = goAsync();
            new Thread(() -> {
                try {
                    JSONObject pc = pcId == null ? null : computer(ctx, pcId);
                    if (item != null) {
                        if (pc != null && item.matches("[A-Za-z0-9_-]{6,40}") && ("accept".equals(act) || "decline".equals(act)))
                            http(pc, "POST", "/api/crew/items/" + item + "/" + act, "{}", 15000);
                    } else {
                    String body = new JSONObject().put("id", id).put("allow", allow).toString();
                    if (pc != null) http(pc, "POST", "/api/approve", body, 15000);
                    }
                }
                catch (Exception ignored) { }
                ctx.getSystemService(NotificationManager.class).cancel(((pcId == null ? "" : pcId) + id).hashCode());
                pending.finish();
            }).start();
        }
    }

    /** Back on duty after the phone restarts or the app updates. */
    public static class BootReceiver extends BroadcastReceiver {
        @Override public void onReceive(Context ctx, Intent intent) { start(ctx); }
    }

    /** Quick Settings tile: pull down, tap, talk. */
    public static class TalkTile extends TileService {
        @Override
        public void onClick() {
            if (Build.VERSION.SDK_INT >= 34) startActivityAndCollapse(openApp(this, true));
            else startActivityAndCollapse(new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK).putExtra("listen", true));
        }
    }

    /** Home-screen widget: the drop. Tap it and Alfred is already listening. */
    public static class DropWidget extends AppWidgetProvider {
        @Override
        public void onUpdate(Context ctx, AppWidgetManager mgr, int[] ids) {
            RemoteViews v = new RemoteViews(ctx.getPackageName(), R.layout.widget);
            v.setOnClickPendingIntent(R.id.widget_root, openApp(ctx, true));
            for (int id : ids) mgr.updateAppWidget(id, v);
        }
    }
}
