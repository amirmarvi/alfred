// Alfred in GNOME: desk mode as the screensaver, and Alfred's live slides on the lock screen.
//
// Screensaver: after `after_min` minutes without mouse or keyboard, this asks the Alfred app (D-Bus action
// "screensaver" on app.alfredo.Alfred) to open its desk-mode window, full screen, and brings it to the
// front (only the shell may raise a window on Wayland). The first touch closes it. After `lock_after_min`
// minutes idle (0: never) the session is locked with GNOME's own lock screen.
// Lock screen: while locked, a panel of Alfred's live slides (cluster, this computer, projects, Alfred's
// day) is drawn beside GNOME's unlock dialog. It is not reactive: every click and key still goes to GNOME,
// which checks the password as always. Nothing here handles a password.
// Settings: ~/.config/alfredo/screensaver.json, written by Alfred (menu: Screensaver and lock screen) and
// watched here. Data: GET /api/overview on Alfred's core with the desktop token, only while shown.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Graphene from 'gi://Graphene';
import Soup from 'gi://Soup?version=3.0';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Layout from 'resource:///org/gnome/shell/ui/layout.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const APP_ID = 'app.alfredo.Alfred';
const APP_PATH = '/app/alfredo/Alfred';

// Which program has the keyboard (its class, never the window's title), so that Alfred, while he uses the mouse and
// keyboard (linux/alfred-hands), doesn't type into a terminal or into his own window.
const FOCUS = `<node><interface name="app.alfredo.Shell"><method name="Focus"><arg type="s" direction="out"/></method></interface></node>`;
const CONF = GLib.build_filenamev([GLib.get_user_config_dir(), 'alfredo']);
const SETTINGS_FILE = GLib.build_filenamev([CONF, 'screensaver.json']);
const TOKEN_FILE = GLib.build_filenamev([CONF, 'desktop.token']);
const DEFAULTS = {enabled: true, after_min: 5, lock_after_min: 10, lock_screen: true, port: 47900};
const HOLD_S = 7;
const POLL_S = 5;

const hasOrientation = 'orientation' in new St.BoxLayout();
const box = (vertical, props = {}) => new St.BoxLayout(hasOrientation
    ? {orientation: vertical ? Clutter.Orientation.VERTICAL : Clutter.Orientation.HORIZONTAL, ...props}
    : {vertical, ...props});
const label = (text, style_class, props = {}) => new St.Label({text: String(text ?? ''), style_class, ...props});

function readText(path) {
    try {
        const [ok, bytes] = GLib.file_get_contents(path);
        return ok ? new TextDecoder().decode(bytes) : '';
    } catch {
        return '';
    }
}

function bytes(n) {
    if (n === null || n === undefined)
        return '—';
    const u = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    while (n >= 1000 && i < u.length - 1) {
        n /= 1024;
        i++;
    }
    return `${n.toFixed(n >= 100 || i === 0 ? 0 : 1)} ${u[i]}`;
}

const pct = (used, total) => (total ? Math.round(used / total * 100) : 0);

export default class AlfredExtension extends Extension {
    enable() {
        this._focus = Gio.DBusExportedObject.wrapJSObject(FOCUS, {Focus: () => global.display.focus_window?.get_wm_class() ?? ''});
        this._focus.export(Gio.DBus.session, '/app/alfredo/Shell');
        this._focusName = Gio.bus_own_name_on_connection(Gio.DBus.session, 'app.alfredo.Shell', Gio.BusNameOwnerFlags.NONE, null, null);
        this._settings = this._readSettings();
        this._idle = global.backend.get_core_idle_monitor();
        this._watches = [];
        this._saverOn = false;
        this._data = null;
        this._slide = 0;

        // settings change while running: watch the file and set the idle timers again
        const file = Gio.File.new_for_path(SETTINGS_FILE);
        this._fileMonitor = file.monitor_file(Gio.FileMonitorFlags.NONE, null);
        this._fileMonitorId = this._fileMonitor.connect('changed', () => {
            this._settings = this._readSettings();
            this._arm();
        });

        this._lockedId = Main.screenShield.connect('locked-changed', () => this._syncLock());
        this._modeId = Main.sessionMode.connect('updated', () => {
            this._arm();
            this._syncLock();
        });
        this._arm();
        this._syncLock();
    }

    disable() {
        Gio.bus_unown_name(this._focusName);
        this._focus?.unexport();
        this._focus = null;
        this._disarm();
        this._stopSaver();
        this._hidePanel();
        this._keepAwake(false);
        if (this._fileMonitor) {
            this._fileMonitor.disconnect(this._fileMonitorId);
            this._fileMonitor.cancel();
            this._fileMonitor = null;
        }
        if (this._lockedId)
            Main.screenShield.disconnect(this._lockedId);
        if (this._modeId)
            Main.sessionMode.disconnect(this._modeId);
        this._lockedId = this._modeId = 0;
        this._http?.abort();
        this._http = null;
        this._idle = null;
    }

    _readSettings() {
        let s = {};
        try {
            s = JSON.parse(readText(SETTINGS_FILE) || '{}');
        } catch {}
        return {...DEFAULTS, ...s};
    }

    // ---------- screensaver ----------
    _arm() {
        this._disarm();
        const s = this._settings;
        if (Main.sessionMode.isLocked || Main.sessionMode.currentMode !== 'user')
            return;
        if (s.enabled && s.after_min > 0)
            this._watches.push(this._idle.add_idle_watch(s.after_min * 60000, () => this._startSaver()));
        if (s.lock_after_min > 0)
            this._watches.push(this._idle.add_idle_watch(s.lock_after_min * 60000, () => this._lock()));
    }

    _disarm() {
        for (const id of this._watches ?? [])
            this._idle?.remove_watch(id);
        this._watches = [];
        if (this._activeWatch) {
            this._idle?.remove_watch(this._activeWatch);
            this._activeWatch = 0;
        }
        if (this._raiseId) {
            GLib.source_remove(this._raiseId);
            this._raiseId = 0;
        }
    }

    _action(on, retry = true) {
        const params = new GLib.Variant('(sava{sv})', ['screensaver', [new GLib.Variant('b', on)], {}]);
        Gio.DBus.session.call(APP_ID, APP_PATH, 'org.gtk.Actions', 'Activate', params, null,
            Gio.DBusCallFlags.NO_AUTO_START, 3000, null, (conn, res) => {
                try {
                    conn.call_finish(res);
                } catch {
                    // the app isn't running: start it, then ask again once it is up
                    if (on && retry && this._saverOn) {
                        try {
                            Gio.DesktopAppInfo.new('alfredo.desktop')?.launch([], global.create_app_launch_context(0, -1));
                        } catch {}
                        this._retryId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 4, () => {
                            this._retryId = 0;
                            if (this._saverOn)
                                this._action(true, false);
                            return GLib.SOURCE_REMOVE;
                        });
                    }
                }
            });
    }

    _startSaver() {
        if (this._saverOn || Main.screenShield.locked)
            return;
        this._saverOn = true;
        this._action(true);
        // bring the window to the front once it exists: only the shell may do that on Wayland
        let tries = 0;
        this._raiseId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 400, () => {
            const w = global.get_window_actors().map(a => a.meta_window)
                .find(win => win.get_gtk_application_id?.() === APP_ID && win.get_title() === 'Alfred screensaver');
            if (w) {
                Main.activateWindow(w);
                if (!w.is_fullscreen())
                    w.make_fullscreen();
            }
            if (w || ++tries > 30 || !this._saverOn) {
                this._raiseId = 0;
                return GLib.SOURCE_REMOVE;
            }
            return GLib.SOURCE_CONTINUE;
        });
        this._activeWatch = this._idle.add_user_active_watch(() => {
            this._activeWatch = 0;
            this._stopSaver();
        });
    }

    _stopSaver() {
        if (this._retryId) {
            GLib.source_remove(this._retryId);
            this._retryId = 0;
        }
        if (!this._saverOn)
            return;
        this._saverOn = false;
        this._action(false, false);
    }

    _lock() {
        if (!Main.screenShield.locked)
            Main.screenShield.lock(true);
    }

    // ---------- the lock screen panel ----------
    _syncLock() {
        const locked = Main.screenShield.locked;
        if (locked && this._settings.lock_screen) {
            this._showPanel();
            this._keepAwake(true);
        } else {
            this._hidePanel();
            this._keepAwake(false);
        }
        if (!locked)
            this._arm();
    }

    // Alfred on the lock screen is only worth it if the screen stays on. GNOME fades a fresh lock screen to
    // black and its power service then turns the monitor off; so wake the lock screen once the fade is done,
    // and hold an idle inhibitor (the one a video player takes) while locked. The lock itself is untouched:
    // GNOME still owns every key and checks the password.
    _keepAwake(on) {
        if (this._wakeId) {
            GLib.source_remove(this._wakeId);
            this._wakeId = 0;
        }
        if (on) {
            this._wakeId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 1800, () => {
                this._wakeId = 0;
                if (Main.screenShield.locked)
                    Main.screenShield._wakeUpScreen?.();
                return GLib.SOURCE_REMOVE;
            });
            if (!this._inhibit) {
                this._inhibit = -1; // asking
                Gio.DBus.session.call('org.gnome.SessionManager', '/org/gnome/SessionManager', 'org.gnome.SessionManager',
                    'Inhibit', new GLib.Variant('(susu)', ['alfredo', 0, 'Alfred is showing on the lock screen', 8]),
                    new GLib.VariantType('(u)'), Gio.DBusCallFlags.NONE, -1, null, (conn, res) => {
                        let cookie = 0;
                        try {
                            [cookie] = conn.call_finish(res).deep_unpack();
                        } catch {}
                        if (this._inhibit === -1 && cookie) {
                            this._inhibit = cookie;
                        } else {
                            if (cookie)
                                this._uninhibit(cookie); // unlocked while asking
                            if (this._inhibit === -1)
                                this._inhibit = 0;
                        }
                    });
            }
        } else if (this._inhibit) {
            if (this._inhibit > 0)
                this._uninhibit(this._inhibit);
            this._inhibit = 0;
        }
    }

    _uninhibit(cookie) {
        Gio.DBus.session.call('org.gnome.SessionManager', '/org/gnome/SessionManager', 'org.gnome.SessionManager',
            'Uninhibit', new GLib.Variant('(u)', [cookie]), null, Gio.DBusCallFlags.NONE, -1, null, null);
    }

    _showPanel() {
        const group = Main.screenShield._lockDialogGroup;
        if (!group)
            return;
        if (!this._root) {
            this._root = new St.Widget({layout_manager: new Clutter.BinLayout(), reactive: false, style_class: 'alfred-lock-root'});
            this._root.add_constraint(new Layout.MonitorConstraint({primary: true}));
            this._panel = box(true, {style_class: 'alfred-lock-panel', x_align: Clutter.ActorAlign.START,
                y_align: Clutter.ActorAlign.CENTER, x_expand: true, y_expand: true, reactive: false});
            const head = box(false, {style_class: 'alfred-lock-head'});
            const drop = Gio.File.new_for_path(GLib.build_filenamev([this.path, 'drop.png']));
            this._drop = new St.Icon({gicon: new Gio.FileIcon({file: drop}), icon_size: 64, style_class: 'alfred-lock-drop'});
            const names = box(true, {y_align: Clutter.ActorAlign.CENTER});
            names.add_child(label('ALFRED', 'alfred-lock-word'));
            this._status = label('Watching the cave', 'alfred-lock-status');
            names.add_child(this._status);
            head.add_child(this._drop);
            head.add_child(names);
            this._panel.add_child(head);
            this._where = label('', 'alfred-lock-chapter');
            this._title = label('', 'alfred-lock-title');
            this._panel.add_child(this._where);
            this._panel.add_child(this._title);
            this._body = box(true, {style_class: 'alfred-lock-body'});
            this._panel.add_child(this._body);
            this._rail = box(false, {style_class: 'alfred-lock-rail'});
            this._panel.add_child(this._rail);
            this._root.add_child(this._panel);
            this._breathe(); // the drop breathes slowly while the computer is locked
        }
        if (this._root.get_parent() !== group) {
            this._root.get_parent()?.remove_child(this._root);
            group.add_child(this._root);
        }
        group.set_child_above_sibling(this._root, null); // above GNOME's dialog, but never reactive
        const w = Main.layoutManager.primaryMonitor?.width ?? 1920;
        this._panel.width = Math.max(360, Math.min(520, Math.round(w * 0.28)));
        this._poll();
        if (!this._pollId) {
            this._pollId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, POLL_S, () => {
                this._poll();
                return GLib.SOURCE_CONTINUE;
            });
        }
        if (!this._turnId) {
            this._turnId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, HOLD_S, () => {
                this._slide++;
                this._render(true);
                return GLib.SOURCE_CONTINUE;
            });
        }
    }

    _hidePanel() {
        for (const k of ['_pollId', '_turnId']) {
            if (this[k]) {
                GLib.source_remove(this[k]);
                this[k] = 0;
            }
        }
        this._drop?.remove_all_transitions();
        this._root?.destroy();
        this._root = this._panel = this._body = this._rail = this._drop = null;
    }

    _breathe() {
        // one easing that repeats itself back and forth: no callbacks, so nothing can recurse when the
        // screen is off and animations finish at once
        this._drop?.set_pivot_point(0.5, 0.5);
        this._drop?.ease({scale_x: 1.07, scale_y: 1.07, opacity: 255, duration: 2600, repeatCount: -1, autoReverse: true,
            mode: Clutter.AnimationMode.EASE_IN_OUT_SINE});
    }

    _poll() {
        const token = readText(TOKEN_FILE).trim();
        if (!token) {
            this._data = null;
            this._render(false);
            return;
        }
        this._http ??= new Soup.Session({timeout: 8});
        const msg = Soup.Message.new('GET', `http://127.0.0.1:${this._settings.port}/api/overview`);
        msg.request_headers.append('Authorization', `Bearer ${token}`);
        this._http.send_and_read_async(msg, GLib.PRIORITY_DEFAULT, null, (session, res) => {
            const first = !this._data;
            try {
                const out = session.send_and_read_finish(res);
                if (msg.get_status() !== Soup.Status.OK)
                    throw new Error(String(msg.get_status()));
                this._data = JSON.parse(new TextDecoder().decode(out.get_data()));
            } catch {
                this._data = null;
            }
            this._render(first); // the first reading arrives with motion, later ones only change the numbers
        });
    }

    _slides() {
        const d = this._data;
        if (!d)
            return [];
        const c = d.cluster, m = d.computer, out = [];
        if (c?.reachable) {
            out.push(['Cluster', 'Nodes', () => {
                const ready = c.nodes.filter(n => n.ready).length;
                const rows = [...c.nodes].sort((a, b) => (b.mem ?? 0) - (a.mem ?? 0)).slice(0, 6);
                return [this._big(`${ready}/${c.nodes.length}`, `nodes ready, ${c.pods} pods`),
                    ...rows.map(n => this._row(n.name, (n.mem ?? 0) / 100, `${n.mem ?? '—'}%`, !n.ready))];
            }]);
            const kinds = [['Deployments', c.deployments], ['StatefulSets', c.statefulsets], ['DaemonSets', c.daemonsets]].filter(k => k[1]);
            if (kinds.length) {
                const w = c.warnings, first = w?.items?.[0];
                out.push(['Cluster', 'Workloads', () => [
                    ...kinds.map(([k, x]) => this._row(k, x.total ? x.ready / x.total : 1, `${x.ready}/${x.total}`, x.ready < x.total)),
                    this._line(w?.total ? `${w.total} warning${w.total > 1 ? 's' : ''}, latest: ${first?.reason} on ${first?.object}` : 'No warnings in the cluster.', w?.total > 0),
                ]]);
            }
            if (c.restarts?.length) {
                const top = c.restarts[0].restarts || 1;
                out.push(['Cluster', 'Restarted most', () => c.restarts.slice(0, 5).map(r =>
                    this._row(r.name.split('/').pop(), r.restarts / top, String(r.restarts), r.restarts >= 20))]);
            }
        }
        if (m) {
            const mem = m.memory, disk = m.disks?.[0];
            out.push(['This computer', m.host, () => [
                this._row('Processor', (m.cpu ?? 0) / 100, `${Math.round(m.cpu ?? 0)}%`),
                mem ? this._row('Memory', mem.used / mem.total, `${pct(mem.used, mem.total)}%`, pct(mem.used, mem.total) >= 90) : null,
                disk ? this._row(`Disk ${disk.mount}`, disk.used / disk.total, `${pct(disk.used, disk.total)}%`, pct(disk.used, disk.total) >= 90) : null,
                this._line([m.uptime ? `Up ${Math.floor(m.uptime / 86400)} days` : '', m.temp ? `${Math.round(m.temp)}°C` : '',
                    m.net ? `↓ ${bytes(m.net.down)}/s   ↑ ${bytes(m.net.up)}/s` : ''].filter(Boolean).join('     ')),
            ].filter(Boolean)]);
            if (m.top_mem?.length) {
                const top = m.top_mem[0].rss || 1;
                out.push(['This computer', 'Using the most memory', () => m.top_mem.slice(0, 5).map(p => this._row(p.name, p.rss / top, bytes(p.rss)))]);
            }
        }
        if (d.docker?.total) {
            out.push(['This computer', 'Containers', () => [this._big(`${d.docker.running}/${d.docker.total}`, 'running'),
                ...d.docker.items.slice(0, 5).map(x => this._line(`${x.state === 'running' ? '●' : '○'}  ${x.name}`, false, x.state !== 'running'))]]);
        }
        if (d.projects?.length) {
            out.push(['Projects', `${d.projects.length} projects`, () => d.projects.slice(0, 6).map(p =>
                this._line(`${p.name}   ${p.branch}   ${p.changed ? `${p.changed} unsaved` : 'clean'}`, p.changed > 0))]);
        }
        const a = d.alfred, t = a?.today ?? {};
        if (a) {
            const k = v => (v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(1)}k` : String(v ?? 0));
            out.push(['Alfred', 'Today', () => [this._big(String(t.turns ?? 0), 'requests today'),
                this._line(`${k(t.input)} tokens read, ${k(t.output)} written`),
                this._line(a.issues?.length ? a.issues[0] : 'Everything I watch is fine.', a.health !== 'ok')]]);
        }
        if (d.reminders?.length) {
            out.push(['Alfred', 'Next reminders', () => d.reminders.slice(0, 4).map(r =>
                this._line(`${r.next ? GLib.DateTime.new_from_unix_local(Math.floor(r.next)).format('%a %H:%M') : 'now'}   ${r.text}`))]);
        }
        return out;
    }

    // draw the current slide; `move` slides the old one out and the new one in, its rows a beat apart
    _render(move = true) {
        if (!this._body)
            return;
        const slides = this._slides();
        if (!slides.length) {
            this._where.text = '';
            this._title.text = 'Alfred isn\'t answering';
            this._status.text = 'Start Alfred to see the cave here';
            this._body.destroy_all_children();
            this._rail.destroy_all_children();
            return;
        }
        const i = this._slide % slides.length;
        const [ch, title, build] = slides[i];
        this._status.text = this._data?.alfred?.health === 'ok' ? 'The cave is in order' : 'Something needs a look';
        this._rail.destroy_all_children();
        slides.forEach((_s, j) => this._rail.add_child(new St.Widget({style_class: `alfred-lock-step${j === i ? ' on' : ''}`})));
        const fill = () => {
            if (!this._body)
                return;
            this._body.destroy_all_children();
            this._where.text = ch;
            this._title.text = title;
            build().forEach((row, j) => {
                this._body.add_child(row);
                if (move) {
                    row.opacity = 0;
                    row.translation_x = 36;
                    row.ease({opacity: 255, translation_x: 0, duration: 520, delay: 60 * j, mode: Clutter.AnimationMode.EASE_OUT_CUBIC});
                }
            });
            this._grow(move);
        };
        if (!move) {
            fill();
            return;
        }
        // the old slide leaves to the left, then the new one comes in from the right
        for (const a of [this._where, this._title]) {
            a.ease({opacity: 0, translation_x: -24, duration: 220, mode: Clutter.AnimationMode.EASE_IN_CUBIC,
                onComplete: () => {
                    a.translation_x = 24;
                    a.ease({opacity: 255, translation_x: 0, duration: 420, mode: Clutter.AnimationMode.EASE_OUT_CUBIC});
                }});
        }
        this._body.ease({opacity: 0, translation_x: -36, duration: 240, mode: Clutter.AnimationMode.EASE_IN_CUBIC,
            onComplete: () => {
                if (!this._body)
                    return;
                this._body.opacity = 255;
                this._body.translation_x = 0;
                fill();
            }});
    }

    // bars fill from empty when a slide arrives: they scale, so they never wait for the layout
    _grow(move) {
        for (const row of this._body?.get_children() ?? []) {
            const bar = row._fill;
            if (!bar)
                continue;
            const v = Math.max(0.015, Math.min(1, row._v || 0));
            if (move) {
                bar.scale_x = 0;
                bar.ease({scale_x: v, duration: 900, delay: 200, mode: Clutter.AnimationMode.EASE_OUT_CUBIC});
            } else {
                bar.ease({scale_x: v, duration: 600, mode: Clutter.AnimationMode.EASE_OUT_CUBIC});
            }
        }
    }

    _big(n, what) {
        const b = box(false, {style_class: 'alfred-lock-big'});
        b.add_child(label(n, 'alfred-lock-big-n'));
        b.add_child(label(what, 'alfred-lock-big-w', {y_align: Clutter.ActorAlign.END}));
        return b;
    }

    _row(name, v, value, hot = false) {
        const r = box(false, {style_class: 'alfred-lock-row'});
        r.add_child(label(name, 'alfred-lock-name'));
        const track = new St.Widget({style_class: 'alfred-lock-track', x_expand: true, y_align: Clutter.ActorAlign.CENTER,
            layout_manager: new Clutter.BinLayout()});
        const fill = new St.Widget({style_class: `alfred-lock-fill${hot ? ' hot' : ''}`, x_expand: true, y_expand: true,
            x_align: Clutter.ActorAlign.FILL, pivot_point: new Graphene.Point({x: 0, y: 0.5}), scale_x: 0});
        track.add_child(fill);
        r.add_child(track);
        r.add_child(label(value, `alfred-lock-value${hot ? ' hot' : ''}`));
        r._fill = fill;
        r._track = track;
        r._v = v;
        return r;
    }

    _line(text, warn = false, dim = false) {
        return label(text, `alfred-lock-line${warn ? ' warn' : ''}${dim ? ' dim' : ''}`);
    }
}
