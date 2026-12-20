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

/**
 * Keeps one quiet line open to the PC while the app is closed and turns what arrives into
 * notifications: approvals (Run it / Don't run, phone must be unlocked), finished answers,
 * and things the watchdog noticed. It only long-polls /api/events.
 */
public class AlfredoService extends Service {
    static final String CH_SERVICE = "service", CH_APPROVALS = "approvals", CH_REPLIES = "replies", CH_WATCH = "watch";
    private static final int ONGOING_ID = 1;
    private volatile boolean running;
    private Thread loop;

    public static void start(Context ctx) {
        if (config(ctx).optString("token").isEmpty()) return;
        try { ctx.startForegroundService(new Intent(ctx, AlfredoService.class)); } catch (Exception ignored) { }
    }

    static JSONObject config(Context ctx) {
        try { return new JSONObject(ctx.getSharedPreferences("alfredo", MODE_PRIVATE).getString("config", "{}")); }
        catch (Exception e) { return new JSONObject(); }
    }

    static String http(Context ctx, String method, String path, String body, int timeoutMs) throws Exception {
        JSONObject c = config(ctx);
        String server = c.optString("server", ""), token = c.optString("token", "");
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
    }

    static PendingIntent openApp(Context ctx, boolean listen) {
        Intent i = new Intent(ctx, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP)
                .putExtra("listen", listen);
        return PendingIntent.getActivity(ctx, listen ? 2 : 1, i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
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
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (!running) {
            running = true;
            loop = new Thread(this::run, "alfredo-events");
            loop.start();
        }
        return START_STICKY;
    }

    private void run() {
        long since = -1;
        int backoff = 2000;
        while (running) {
            try {
                if (since < 0) { // first contact: don't replay what already happened
                    since = new JSONObject(http(this, "GET", "/api/events?since=999999999&wait=0", null, 15000)).optLong("seq", 0);
                }
                JSONObject r = new JSONObject(http(this, "GET", "/api/events?since=" + since + "&wait=25", null, 40000));
                long seq = r.optLong("seq", since);
                if (seq < since) since = 0; // the core restarted
                JSONArray evs = r.optJSONArray("events");
                for (int i = 0; evs != null && i < evs.length(); i++) {
                    JSONObject ev = evs.getJSONObject(i);
                    since = Math.max(since, ev.optLong("seq"));
                    handle(ev);
                }
                since = Math.max(since, seq);
                backoff = 2000;
            } catch (SecurityException unpaired) {
                stopSelf();
                return;
            } catch (Exception e) {
                try { Thread.sleep(backoff); } catch (InterruptedException ie) { return; }
                backoff = Math.min(backoff * 2, 60000);
            }
        }
    }

    private void handle(JSONObject ev) {
        NotificationManager nm = getSystemService(NotificationManager.class);
        String type = ev.optString("type");
        String id = ev.optString("id");
        if (type.equals("approval_closed")) { nm.cancel(id.hashCode()); return; }
        if (MainActivity.visible) return; // the app is on screen and shows it itself
        Notification.Builder b;
        switch (type) {
            case "approval": {
                boolean high = "high".equals(ev.optString("risk"));
                String ctx = ev.isNull("context") ? "" : ev.optString("context", "");
                b = new Notification.Builder(this, CH_APPROVALS)
                        .setContentTitle(ev.optString("title", "Alfred needs your go-ahead"))
                        .setContentText(ev.optString("detail"))
                        .setStyle(new Notification.BigTextStyle().bigText((ctx.isEmpty() ? "" : "Changes " + ctx + "\n") + ev.optString("detail")))
                        .setCategory(Notification.CATEGORY_REMINDER);
                if (high) b.setSubText("Open Alfred and hold to run"); // risky ones need the press-and-hold
                else {
                    b.addAction(action("Run it", id, true));
                    b.addAction(action("Don't run", id, false));
                }
                break;
            }
            case "turn_end": {
                String text = ev.optString("text", "").trim();
                if (text.isEmpty()) return;
                b = new Notification.Builder(this, CH_REPLIES)
                        .setContentTitle("Alfred")
                        .setContentText(text)
                        .setStyle(new Notification.BigTextStyle().bigText(text.length() > 1200 ? text.substring(0, 1200) + "…" : text));
                id = "reply";
                break;
            }
            case "file": {
                b = new Notification.Builder(this, CH_REPLIES)
                        .setContentTitle("Alfred sent you a file")
                        .setContentText(ev.optString("name") + " · tap to open Alfred and save it");
                id = "file-" + ev.optString("id");
                break;
            }
            case "alert": {
                String level = ev.optString("level");
                boolean briefing = "briefing".equals(ev.optString("kind"));
                b = new Notification.Builder(this, CH_WATCH)
                        .setContentTitle(briefing ? "Your briefing" : level.equals("ok") ? "Sorted" : level.equals("bad") ? "Something's wrong" : "Worth a look")
                        .setContentText(ev.optString("text"))
                        .setStyle(new Notification.BigTextStyle().bigText(ev.optString("text")));
                id = "alert-" + ev.optLong("seq");
                break;
            }
            default:
                return;
        }
        b.setSmallIcon(R.drawable.ic_stat).setAutoCancel(true).setContentIntent(openApp(this, false))
                .setVisibility(Notification.VISIBILITY_PRIVATE);
        nm.notify(id.hashCode(), b.build());
    }

    private Notification.Action action(String label, String id, boolean allow) {
        Intent i = new Intent(this, ActionReceiver.class).putExtra("id", id).putExtra("allow", allow);
        PendingIntent pi = PendingIntent.getBroadcast(this, (id + allow).hashCode(), i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        Notification.Action.Builder a = new Notification.Action.Builder(null, label, pi);
        if (Build.VERSION.SDK_INT >= 31) a.setAuthenticationRequired(true); // never from a locked phone
        return a.build();
    }

    @Override public IBinder onBind(Intent i) { return null; }

    @Override
    public void onDestroy() {
        running = false;
        if (loop != null) loop.interrupt();
        super.onDestroy();
    }

    /** "Run it" / "Don't run" pressed on a notification. */
    public static class ActionReceiver extends BroadcastReceiver {
        @Override
        public void onReceive(Context ctx, Intent intent) {
            String id = intent.getStringExtra("id");
            boolean allow = intent.getBooleanExtra("allow", false);
            PendingResult pending = goAsync();
            new Thread(() -> {
                try { http(ctx, "POST", "/api/approve", new JSONObject().put("id", id).put("allow", allow).toString(), 15000); }
                catch (Exception ignored) { }
                ctx.getSystemService(NotificationManager.class).cancel(id.hashCode());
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
