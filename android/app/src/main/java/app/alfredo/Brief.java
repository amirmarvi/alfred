package app.alfredo;

import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * The brief: a short, discreet picture of every computer Alfred runs on, for the phone's lock screen
 * (LockActivity + ui/lock.html#phone=1) and the Always On widget (BriefWidget). Asks each paired
 * computer's /api/overview in parallel and keeps the last answer per computer, so a computer that is
 * out of reach still shows what it last said, marked offline.
 *
 * Stored in prefs "alfredo_brief", key "brief":
 *   {"at": ms, "computers": [{id, name, online, seen, health, issues, cpu, mem, disk_free, battery,
 *     docker_run, docker_all}], "others": [{name, online}], "cluster": {context, ready, nodes, run, pods,
 *     warnings} | null, "reminders": [{text, next, state}]}
 * Deliberately no addresses, costs or commit messages: anyone holding the locked phone can read it.
 */
final class Brief {
    private Brief() { }

    static final long STALE_MS = 5 * 60_000L;
    private static final AtomicBoolean busy = new AtomicBoolean();
    /** Called on a background thread whenever a fresh brief is saved (LockActivity listens). */
    static volatile Runnable listener;

    static SharedPreferences prefs(Context ctx) { return ctx.getSharedPreferences("alfredo_brief", Context.MODE_PRIVATE); }

    static JSONObject load(Context ctx) {
        try { return new JSONObject(prefs(ctx).getString("brief", "{}")); } catch (Exception e) { return new JSONObject(); }
    }

    /** Refresh in the background if the saved brief is older than maxAgeMs. */
    static void refreshIfOlder(Context ctx, long maxAgeMs) {
        if (System.currentTimeMillis() - load(ctx).optLong("at") >= maxAgeMs) refreshAsync(ctx, null);
    }

    static void refreshAsync(Context ctx, Runnable done) {
        Context app = ctx.getApplicationContext();
        new Thread(() -> { try { refresh(app); } finally { if (done != null) done.run(); } }, "alfredo-brief").start();
    }

    /** Asks every computer at once (a few seconds at most) and saves the result. */
    static void refresh(Context ctx) {
        if (!busy.compareAndSet(false, true)) return;
        try {
            List<JSONObject> pcs = AlfredoService.computers(ctx);
            if (pcs.isEmpty()) return;
            JSONObject old = load(ctx);
            JSONObject[] got = new JSONObject[pcs.size()];
            List<Thread> threads = new ArrayList<>();
            for (int i = 0; i < pcs.size(); i++) {
                final int k = i;
                Thread t = new Thread(() -> {
                    try { got[k] = new JSONObject(AlfredoService.http(pcs.get(k), "GET", "/api/overview", null, 12000)); }
                    catch (Exception ignored) { }
                });
                threads.add(t);
                t.start();
            }
            for (Thread t : threads) { try { t.join(15000); } catch (InterruptedException e) { return; } }
            save(ctx, build(pcs, got, old));
        } catch (Exception ignored) {
        } finally {
            busy.set(false);
        }
    }

    static JSONObject build(List<JSONObject> pcs, JSONObject[] got, JSONObject old) throws Exception {
        long now = System.currentTimeMillis();
        JSONObject out = new JSONObject().put("at", now);
        JSONArray comps = new JSONArray(), rems = new JSONArray(), others = new JSONArray();
        Set<String> names = new HashSet<>(), remKeys = new HashSet<>();
        JSONObject cluster = null;
        for (int i = 0; i < pcs.size(); i++) {
            JSONObject pc = pcs.get(i), d = got[i];
            String id = pc.optString("id");
            JSONObject row;
            if (d == null) { // out of reach: keep what it said last time
                row = previous(old, id);
                if (row == null) row = new JSONObject().put("id", id);
                row.put("name", pc.optString("name", "Computer")).put("online", false);
            } else {
                row = summarise(pc, d).put("seen", now);
                JSONObject c = d.optJSONObject("cluster");
                if (cluster == null && c != null && c.optBoolean("reachable")) cluster = city(c);
                JSONArray r = d.optJSONArray("reminders");
                for (int j = 0; r != null && j < r.length(); j++) {
                    JSONObject x = r.optJSONObject(j);
                    if (x == null) continue;
                    String key = x.optString("text") + "|" + x.optLong("next");
                    if (remKeys.add(key)) rems.put(new JSONObject().put("text", x.optString("text")).put("next", x.optLong("next")).put("state", x.optString("state")));
                }
            }
            names.add(row.optString("name").toLowerCase());
            names.add(row.optString("host").toLowerCase());
            comps.put(row);
        }
        // Linked computers the phone itself isn't paired with: just a name and whether it's up.
        for (int i = 0; i < pcs.size(); i++) {
            JSONObject d = got[i];
            JSONArray peers = d == null ? null : d.optJSONObject("alfred") == null ? null : d.optJSONObject("alfred").optJSONArray("peers");
            for (int j = 0; peers != null && j < peers.length(); j++) {
                JSONObject p = peers.optJSONObject(j);
                String n = p == null ? "" : p.optString("name");
                if (n.isEmpty() || !names.add(n.toLowerCase())) continue;
                others.put(new JSONObject().put("name", n).put("online", p.optBoolean("online")));
            }
        }
        if (cluster == null && old.optJSONObject("cluster") != null) cluster = old.optJSONObject("cluster").put("stale", true);
        out.put("computers", comps).put("others", others).put("reminders", sortReminders(rems));
        if (cluster != null) out.put("cluster", cluster);
        return out;
    }

    private static JSONObject previous(JSONObject old, String id) {
        JSONArray a = old.optJSONArray("computers");
        for (int i = 0; a != null && i < a.length(); i++) {
            JSONObject r = a.optJSONObject(i);
            if (r != null && id.equals(r.optString("id"))) {
                try { return new JSONObject(r.toString()); } catch (Exception e) { return null; }
            }
        }
        return null;
    }

    private static JSONObject summarise(JSONObject pc, JSONObject d) throws Exception {
        JSONObject c = d.optJSONObject("computer"), a = d.optJSONObject("alfred"), k = d.optJSONObject("docker");
        JSONObject row = new JSONObject().put("id", pc.optString("id")).put("name", pc.optString("name", "Computer")).put("online", true);
        if (a != null) {
            row.put("health", a.optString("health", "ok"));
            JSONArray iss = a.optJSONArray("issues");
            row.put("issues", iss == null ? 0 : iss.length());
        }
        if (c != null) {
            row.put("host", c.optString("host"));
            if (c.has("cpu") && !c.isNull("cpu")) row.put("cpu", Math.round(c.optDouble("cpu")));
            JSONObject m = c.optJSONObject("memory");
            if (m != null && m.optDouble("total") > 0) row.put("mem", Math.round(100 * m.optDouble("used") / m.optDouble("total")));
            JSONArray disks = c.optJSONArray("disks");
            JSONObject disk = disks == null ? null : disks.optJSONObject(0);
            if (disk != null && disk.optDouble("total") > 0) {
                row.put("disk", Math.round(100 * disk.optDouble("used") / disk.optDouble("total")));
                row.put("disk_free", disk.optDouble("total") - disk.optDouble("used"));
            }
            JSONObject b = c.optJSONObject("battery");
            if (b != null && b.has("percent") && !b.isNull("percent")) row.put("battery", Math.round(b.optDouble("percent")));
        }
        if (k != null && k.optInt("total") > 0) row.put("docker_run", k.optInt("running")).put("docker_all", k.optInt("total"));
        return row;
    }

    private static JSONObject city(JSONObject c) throws Exception {
        JSONArray nodes = c.optJSONArray("nodes");
        int ready = 0, all = nodes == null ? 0 : nodes.length();
        for (int i = 0; i < all; i++) if (nodes.optJSONObject(i) != null && nodes.optJSONObject(i).optBoolean("ready")) ready++;
        JSONObject ph = c.optJSONObject("phases");
        return new JSONObject().put("context", c.optString("context")).put("ready", ready).put("nodes", all)
                .put("run", ph == null ? 0 : ph.optInt("Running")).put("pods", c.optInt("pods")).put("warnings", c.optInt("warnings"));
    }

    private static JSONArray sortReminders(JSONArray in) {
        List<JSONObject> l = new ArrayList<>();
        for (int i = 0; i < in.length(); i++) l.add(in.optJSONObject(i));
        // ringing first, then the soonest
        l.sort((x, y) -> {
            boolean rx = "ringing".equals(x.optString("state")), ry = "ringing".equals(y.optString("state"));
            if (rx != ry) return rx ? -1 : 1;
            return Long.compare(x.optLong("next", Long.MAX_VALUE), y.optLong("next", Long.MAX_VALUE));
        });
        JSONArray out = new JSONArray();
        for (int i = 0; i < l.size() && i < 4; i++) out.put(l.get(i));
        return out;
    }

    private static void save(Context ctx, JSONObject b) {
        prefs(ctx).edit().putString("brief", b.toString()).apply();
        BriefWidget.updateAll(ctx);
        LiveBrief.show(ctx, b);
        Runnable r = listener;
        if (r != null) r.run();
    }

    static boolean anyWidgets(Context ctx) {
        AppWidgetManager m = AppWidgetManager.getInstance(ctx);
        return m != null && m.getAppWidgetIds(new ComponentName(ctx, BriefWidget.class)).length > 0;
    }
}
