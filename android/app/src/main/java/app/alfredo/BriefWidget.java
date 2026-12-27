package app.alfredo;

import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.view.View;
import android.widget.RemoteViews;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * The brief as a widget, built for Samsung's lock screen and Always On Display as well as the home
 * screen (widgetCategory home_screen|keyguard): black, thin light text, no big bright areas, so it
 * costs little on an OLED that stays lit. One line per computer (online, load, issues), then the
 * city and the next reminder. Fed by Brief; tapping it opens Alfred.
 */
public class BriefWidget extends AppWidgetProvider {
    private static final int OK = 0xFF7FB89A, BAD = 0xFFE0736B, OFF = 0xFF55606B, WARN = 0xFFF4C430;
    private static final int MAX_ROWS = 5;

    @Override
    public void onUpdate(Context ctx, AppWidgetManager mgr, int[] ids) {
        draw(ctx, mgr, ids);
        Brief.refreshIfOlder(ctx, 60_000L);
        AlfredoService.start(ctx); // the service keeps the brief fresh while the screen is off
    }

    static void updateAll(Context ctx) {
        AppWidgetManager mgr = AppWidgetManager.getInstance(ctx);
        if (mgr == null) return;
        int[] ids = mgr.getAppWidgetIds(new ComponentName(ctx, BriefWidget.class));
        if (ids.length > 0) draw(ctx, mgr, ids);
    }

    private static void draw(Context ctx, AppWidgetManager mgr, int[] ids) {
        RemoteViews v = render(ctx, Brief.load(ctx));
        for (int id : ids) mgr.updateAppWidget(id, v);
    }

    static RemoteViews render(Context ctx, JSONObject b) {
        RemoteViews v = new RemoteViews(ctx.getPackageName(), R.layout.widget_brief);
        v.setOnClickPendingIntent(R.id.brief_root, AlfredoService.openApp(ctx, false));
        v.removeAllViews(R.id.brief_rows);
        long at = b.optLong("at");
        JSONArray pcs = b.optJSONArray("computers");
        int bad = 0;
        if (pcs == null || pcs.length() == 0) {
            v.addView(R.id.brief_rows, row(ctx, OFF, "Alfred", AlfredoService.computers(ctx).isEmpty() ? "pair a computer first" : "gathering the brief…"));
        } else {
            for (int i = 0; i < pcs.length() && i < MAX_ROWS; i++) {
                JSONObject p = pcs.optJSONObject(i);
                boolean on = p.optBoolean("online");
                int issues = p.optInt("issues");
                boolean ok = "ok".equals(p.optString("health", "ok")) && issues == 0;
                if (!on || !ok) bad++;
                v.addView(R.id.brief_rows, row(ctx, !on ? OFF : ok ? OK : BAD, p.optString("name", "Computer"), detail(p)));
            }
            JSONArray others = b.optJSONArray("others");
            for (int i = 0; others != null && i < others.length() && pcs.length() + i < MAX_ROWS; i++) {
                JSONObject o = others.optJSONObject(i);
                v.addView(R.id.brief_rows, row(ctx, o.optBoolean("online") ? OK : OFF, o.optString("name"), o.optBoolean("online") ? "linked · online" : "linked · out of reach"));
            }
        }
        String time = at > 0 ? new SimpleDateFormat("HH:mm", Locale.getDefault()).format(new Date(at)) : "";
        boolean stale = at > 0 && System.currentTimeMillis() - at > 30 * 60_000L;
        v.setTextViewText(R.id.brief_head, bad == 0 ? "ALL WELL IN THE CAVE" : bad == 1 ? "ONE THING WANTS A LOOK" : bad + " THINGS WANT A LOOK");
        v.setTextColor(R.id.brief_head, bad == 0 ? 0xFF4FD8FF : WARN);
        v.setTextViewText(R.id.brief_time, time.isEmpty() ? "" : (stale ? "as of " : "") + time);

        JSONObject c = b.optJSONObject("cluster");
        if (c != null && c.optInt("nodes") > 0) {
            String s = "City  " + c.optInt("ready") + "/" + c.optInt("nodes") + " nodes";
            if (c.optInt("pods") > 0) s += " · " + c.optInt("run") + "/" + c.optInt("pods") + " pods";
            if (c.optInt("warnings") > 0) s += " · " + c.optInt("warnings") + " warn";
            v.setTextViewText(R.id.brief_city, s);
            v.setTextColor(R.id.brief_city, c.optInt("ready") < c.optInt("nodes") ? BAD : 0xFFB8C7D3);
            v.setViewVisibility(R.id.brief_city, View.VISIBLE);
        } else v.setViewVisibility(R.id.brief_city, View.GONE);

        JSONArray r = b.optJSONArray("reminders");
        JSONObject next = r == null ? null : r.optJSONObject(0);
        if (next != null) {
            String when = "ringing".equals(next.optString("state")) || next.optLong("next") <= 0 ? "now"
                    : new SimpleDateFormat("EEE HH:mm", Locale.getDefault()).format(new Date(next.optLong("next") * 1000));
            v.setTextViewText(R.id.brief_next, "Next  " + when + " · " + next.optString("text"));
            v.setViewVisibility(R.id.brief_next, View.VISIBLE);
        } else v.setViewVisibility(R.id.brief_next, View.GONE);
        return v;
    }

    private static String detail(JSONObject p) {
        if (!p.optBoolean("online")) {
            long seen = p.optLong("seen");
            return seen > 0 ? "out of reach · seen " + ago(seen) : "out of reach";
        }
        StringBuilder s = new StringBuilder();
        if (p.has("cpu")) s.append("cpu ").append(p.optInt("cpu")).append('%');
        if (p.has("mem")) s.append(s.length() > 0 ? " · " : "").append("ram ").append(p.optInt("mem")).append('%');
        if (p.has("disk")) s.append(" · disk ").append(p.optInt("disk")).append('%');
        if (p.has("battery")) s.append(" · bat ").append(p.optInt("battery")).append('%');
        int n = p.optInt("issues");
        if (n > 0) s.append(" · ").append(n).append(n == 1 ? " issue" : " issues");
        return s.length() == 0 ? "online" : s.toString();
    }

    private static String ago(long ms) {
        long m = Math.max(1, (System.currentTimeMillis() - ms) / 60_000L);
        return m < 60 ? m + "m ago" : m < 1440 ? (m / 60) + "h ago" : (m / 1440) + "d ago";
    }

    private static RemoteViews row(Context ctx, int color, String name, String detail) {
        RemoteViews r = new RemoteViews(ctx.getPackageName(), R.layout.widget_brief_row);
        r.setTextColor(R.id.row_dot, color);
        r.setTextViewText(R.id.row_name, name);
        r.setTextViewText(R.id.row_detail, detail);
        return r;
    }
}
