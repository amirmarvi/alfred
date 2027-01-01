// The vault (core/alfredo/vault.py): passwords, tokens and keys. This page holds a key of its own (`session`), given for
// the master password and kept only in this variable; a value is asked for when it's shown or copied, and forgotten again.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const day = (at) => new Date(at * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const LOCK = { 15: "15 minutes", 60: "1 hour", 240: "4 hours", 720: "12 hours", 0: "Until Alfred restarts" };
const USE = { ask: "He asks me first", free: "He uses it without asking", never: "He never uses or sees it" };
const STRONG = ["Very weak", "Weak", "Fair", "Good", "Strong"];
const SHOW_S = 20, CLIP_S = 30;
const nativeBio = () => (window.AlfredoNative && typeof window.AlfredoNative.bioStatus === "function" ? window.AlfredoNative : null);
const isApple = () => /iPhone|iPad|iPod|Macintosh/i.test(navigator.userAgent || "");
const isIpHost = (h) => /^(\d{1,3}\.){3}\d{1,3}$/.test(h) || h.includes(":");
const b64Enc = (buf) => {
  const bytes = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
  let s = ""; for (let i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
  return btoa(s);
};
const b64Dec = (str) => {
  const bin = atob(str.replace(/-/g, "+").replace(/_/g, "/"));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
};
const bioStoreKey = () => `alfred-vault-bio:${location.origin}`;

async function sealWebEnvelope(serverPubB64, challengeB64, plainObj) {
  const srvRaw = b64Dec(serverPubB64);
  const chBytes = b64Dec(challengeB64);
  const srvKey = await crypto.subtle.importKey("raw", srvRaw, { name: "ECDH", namedCurve: "P-256" }, false, []);
  const cli = await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"]);
  const shared = await crypto.subtle.deriveBits({ name: "ECDH", public: srvKey }, cli.privateKey, 256);
  const hkdfKey = await crypto.subtle.importKey("raw", shared, "HKDF", false, ["deriveKey"]);
  const aesKey = await crypto.subtle.deriveKey(
    { name: "HKDF", hash: "SHA-256", salt: chBytes, info: new TextEncoder().encode("alfred-vault-bio-v1") },
    hkdfKey, { name: "AES-GCM", length: 256 }, false, ["encrypt"]
  );
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv, additionalData: chBytes },
    aesKey, new TextEncoder().encode(JSON.stringify(plainObj))
  );
  const cliRaw = await crypto.subtle.exportKey("raw", cli.publicKey);
  return { challenge: challengeB64, pub: b64Enc(cliRaw), iv: b64Enc(iv), ct: b64Enc(ct) };
}

function webBioCapable() {
  return Boolean(window.PublicKeyCredential && window.crypto?.subtle && window.isSecureContext && location.hostname && !isIpHost(location.hostname));
}
function loadWebBio() {
  try { const raw = JSON.parse(localStorage.getItem(bioStoreKey()) || "null"); return raw && raw.credId && raw.ct ? raw : null; }
  catch { return null; }
}
async function webPrfKey(credIdBytes, prfSaltBytes, create = false) {
  let prfOut = null, credId = credIdBytes;
  if (create) {
    const cred = await navigator.credentials.create({
      publicKey: {
        rp: { name: "Alfred Vault", id: location.hostname },
        user: { id: crypto.getRandomValues(new Uint8Array(16)), name: "alfred-vault", displayName: "Alfred Vault" },
        pubKeyCredParams: [{ type: "public-key", alg: -7 }, { type: "public-key", alg: -257 }],
        authenticatorSelection: { authenticatorAttachment: "platform", userVerification: "required", residentKey: "preferred" },
        challenge: crypto.getRandomValues(new Uint8Array(32)),
        extensions: { prf: { eval: { first: prfSaltBytes } } },
      },
    });
    if (!cred) throw new Error("Cancelled.");
    credId = new Uint8Array(cred.rawId);
    const ext = cred.getClientExtensionResults?.()?.prf;
    if (ext?.results?.first) prfOut = new Uint8Array(ext.results.first);
    else if (ext?.enabled) {
      const a = await navigator.credentials.get({
        publicKey: {
          rpId: location.hostname,
          allowCredentials: [{ type: "public-key", id: credId }],
          userVerification: "required",
          challenge: crypto.getRandomValues(new Uint8Array(32)),
          extensions: { prf: { eval: { first: prfSaltBytes } } },
        },
      });
      const r = a?.getClientExtensionResults?.()?.prf?.results?.first;
      if (r) prfOut = new Uint8Array(r);
    }
    if (!prfOut) throw new Error("This browser doesn't support Face ID / Touch ID key derivation (WebAuthn PRF) yet. You can still use iOS Passwords AutoFill.");
  } else {
    const a = await navigator.credentials.get({
      publicKey: {
        rpId: location.hostname,
        allowCredentials: [{ type: "public-key", id: credIdBytes }],
        userVerification: "required",
        challenge: crypto.getRandomValues(new Uint8Array(32)),
        extensions: { prf: { eval: { first: prfSaltBytes } } },
      },
    });
    const r = a?.getClientExtensionResults?.()?.prf?.results?.first;
    if (!r) throw new Error("Biometric check didn't return a key. Try again or unlock with your master password.");
    prfOut = new Uint8Array(r);
  }
  const aes = await crypto.subtle.importKey("raw", prfOut, { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
  return { credId, aes };
}

export function makeVault({ api, toast }) {
  const root = $("vault"), rail = $("vault-rail"), main = $("vault-main"), count = $("vault-count");
  let v = null, bioSrv = null, bioOnly = false, session = "", at = { page: "all" }, q = "", shown = {}, draft = null, recovery = "", timer = 0, clip = 0, busy = false;
  let ops = null, opsQ = "", opsItem = null, opsShown = {}, opsWhy = "";  // OpsVault: names only, until something is shown
  let pendingBio = null;

  function localBioInfo() {
    const nb = nativeBio();
    if (nb) {
      try {
        const j = JSON.parse(nb.bioStatus() || "{}");
        return { kind: "android", supported: !!j.supported, enrolled: !!j.enrolled, label: j.label || "Fingerprint / Face" };
      } catch { return { kind: "android", supported: false, enrolled: false, label: "Fingerprint / Face" }; }
    }
    const sup = webBioCapable();
    return { kind: "web", supported: sup, enrolled: sup && !!loadWebBio(), label: isApple() ? "Face ID / Touch ID" : "Biometric Passkey" };
  }
  function waitNativeBio(fn) {
    return new Promise((resolve, reject) => {
      pendingBio = { resolve, reject };
      fn();
    });
  }
  async function bioEnrollFlow(password = "") {
    const stRes = await api("/api/vault/bio-status").catch(() => null);
    if (!stRes || !stRes.ok) throw new Error("Couldn't reach Alfred for biometric setup.");
    const st = await stRes.json();
    const loc = localBioInfo();
    if (!loc.supported) throw new Error(`${loc.label} isn't available on this connection.`);
    let sealed = null;
    if (loc.kind === "android") {
      const raw = await waitNativeBio(() => nativeBio().bioEnroll(st.transport_pub, st.challenge, password || ""));
      sealed = JSON.parse(raw);
    } else {
      const prfSalt = crypto.getRandomValues(new Uint8Array(32));
      const { credId, aes } = await webPrfKey(null, prfSalt, true);
      const bioKey = crypto.getRandomValues(new Uint8Array(32));
      const iv = crypto.getRandomValues(new Uint8Array(12));
      const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, aes, bioKey);
      localStorage.setItem(bioStoreKey(), JSON.stringify({ credId: b64Enc(credId), prfSalt: b64Enc(prfSalt), iv: b64Enc(iv), ct: b64Enc(ct) }));
      const plain = { bio_key: b64Enc(bioKey), ...(password ? { password } : {}) };
      sealed = await sealWebEnvelope(st.transport_pub, st.challenge, plain);
    }
    const r = await api("/api/vault/bio-enroll", {
      method: "POST",
      headers: session ? { "X-Vault": session } : {},
      body: JSON.stringify({ sealed }),
    }).catch(() => null);
    const j = r ? await r.json().catch(() => ({})) : {};
    if (!r || !r.ok) {
      if (loc.kind === "android") nativeBio()?.bioClear?.(); else localStorage.removeItem(bioStoreKey());
      throw new Error(typeof j.detail === "string" ? j.detail : "Couldn't enable biometric unlock.");
    }
    if (j.session) session = j.session;
    return j;
  }
  async function bioUnlockFlow(reason = "") {
    const stRes = await api("/api/vault/bio-status").catch(() => null);
    if (!stRes || !stRes.ok) throw new Error("Couldn't reach Alfred.");
    const st = await stRes.json();
    if (!st.enrolled) throw new Error("Biometric unlock isn't enrolled for this device yet.");
    const loc = localBioInfo();
    let sealed = null;
    if (loc.kind === "android") {
      const raw = await waitNativeBio(() => nativeBio().bioUnlock(st.transport_pub, st.challenge, reason || st.need || "Unlock Alfred Vault"));
      sealed = JSON.parse(raw);
    } else {
      const saved = loadWebBio();
      if (!saved) throw new Error("Biometric key not found on this phone. Re-enable it in Vault.");
      const { aes } = await webPrfKey(b64Dec(saved.credId), b64Dec(saved.prfSalt), false);
      const bioKey = new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv: b64Dec(saved.iv) }, aes, b64Dec(saved.ct)));
      sealed = await sealWebEnvelope(st.transport_pub, st.challenge, { bio_key: b64Enc(bioKey) });
    }
    const r = await api("/api/vault/bio-unlock", { method: "POST", body: JSON.stringify({ sealed }) }).catch(() => null);
    const j = r ? await r.json().catch(() => ({})) : {};
    if (!r || !r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Biometric unlock failed.");
    if (j.session) session = j.session;
    return j;
  }
  async function bioRevokeFlow(deviceId = "") {
    const r = await api("/api/vault/bio-revoke", {
      method: "POST",
      headers: session ? { "X-Vault": session } : {},
      body: JSON.stringify(deviceId ? { device_id: deviceId } : {}),
    }).catch(() => null);
    const j = r ? await r.json().catch(() => ({})) : {};
    if (!r || !r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Couldn't remove biometric unlock.");
    if (!deviceId) {
      if (nativeBio()) nativeBio().bioClear();
      else localStorage.removeItem(bioStoreKey());
    }
    return j;
  }

  const json = async (path, opt = {}) => {
    const r = await api(path, { ...opt, headers: session ? { "X-Vault": session } : {} }).catch(() => null);
    const j = r ? await r.json().catch(() => ({})) : {};
    if (r?.status === 423) { session = ""; forget(); await load(); throw new Error("The vault is locked."); }
    if (!r || !r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Couldn't reach the computer. Check the connection and try again.");
    return j;
  };
  const post = (what, data = {}) => json(`/api/vault/${what}`, { method: "POST", body: JSON.stringify(data) });
  async function run(fn, done = "") {
    if (busy) return null;
    busy = true;
    try { const r = await fn(); await load(); if (done) toast(done); return r ?? true; } catch (e) { const m = $("vt-msg"); if (m) { m.textContent = e.message; m.classList.add("bad"); } else toast(e.message); return null; } finally { busy = false; }
  }
  async function put(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch { /* no clipboard API here: the old way */ }
    const a = document.createElement("textarea"); a.value = text; a.style.cssText = "position:fixed;opacity:0"; document.body.append(a); a.select();
    const ok = document.execCommand("copy"); a.remove(); return ok;
  }
  const forget = () => { shown = {}; opsShown = {}; opsItem = null; if (!session) ops = null; clearInterval(timer); timer = 0; };
  const item = (id) => [...(v?.items || []), ...(v?.trash || [])].find((i) => i.id === id);

  async function load() {
    bioOnly = false;
    const [vr, br] = await Promise.all([
      api("/api/vault", { headers: session ? { "X-Vault": session } : {} }).catch(() => null),
      api("/api/vault/bio-status").catch(() => null),
    ]);
    bioSrv = br && br.ok ? await br.json().catch(() => null) : null;
    if (vr && vr.status === 423) { session = ""; forget(); }
    if (vr && vr.ok) {
      v = await vr.json();
    } else if (vr && vr.status === 403 && bioSrv) {
      // Phone over LAN/VPN HTTP: full secret browsing stays HTTPS-only, while end-to-end sealed Fingerprint / Face unlock works seamlessly!
      bioOnly = true;
      v = { exists: bioSrv.exists, unlocked: bioSrv.unlocked, session: false, need: bioSrv.need, inbox: [], bio_devices: bioSrv.devices || [] };
    } else {
      const j = vr ? await vr.json().catch(() => ({})) : {};
      throw new Error(typeof j.detail === "string" ? j.detail : "Couldn't reach the computer. Check the connection and try again.");
    }
    count.hidden = !(v.need || v.inbox?.length); count.textContent = v.need ? "!" : v.inbox?.length || "";
    if (!root.hidden) draw();
  }

  // ---------------- locked: make it, open it
  function gate() {
    rail.innerHTML = "";
    root.classList.add("vt-shut");
    if (recovery) {
      main.innerHTML = `<div class="vt-gate"><h2>Write this down</h2>
        <p>If you forget the master password, this code is the only other way in. Nobody can reset it for you. It won't be shown again.</p>
        <p class="vt-code" dir="ltr">${esc(recovery)}</p>
        <label class="vt-check"><input type="checkbox" id="vt-kept"> I've written it down somewhere safe</label>
        <button class="btn amber" id="vt-go" type="button" disabled>Open the vault</button></div>`;
      $("vt-kept").onchange = (e) => ($("vt-go").disabled = !e.target.checked);
      $("vt-go").onclick = () => { recovery = ""; draw(); };
      return;
    }
    const code = at.page === "recover", make = !v.exists;
    const locBio = localBioInfo();
    const bioReady = !make && !code && locBio.supported && locBio.enrolled && bioSrv?.enrolled;
    const bioCanSetup = !make && !code && locBio.supported && !bioReady;
    const isPhone = !!nativeBio() || /iPhone|iPad|Android/i.test(navigator.userAgent || "");

    // Android / phone on plain LAN HTTP: show dedicated end-to-end encrypted Fingerprint / Face unlock & setup!
    if (bioOnly) {
      if (!v.exists) {
        main.innerHTML = `<div class="vt-gate"><h2>Vault</h2><p>Create your vault once on your computer (or over HTTPS), then you can unlock it from this phone with ${esc(locBio.label)}.</p></div>`;
        return;
      }
      if (v.unlocked && !v.need) {
        main.innerHTML = `<div class="vt-gate"><h2>Vault is unlocked</h2>
          <p>Alfred can use your Vault right now (for unlocking your computer and saved logins).${bioReady ? ` ${esc(locBio.label)} is ready on this phone.` : ""}</p>
          <p class="tm-msg" id="vt-msg" role="alert"></p>
          ${bioReady ? `<button class="link danger" type="button" id="vt-biorev">Remove ${esc(locBio.label)} from this phone</button>`
            : locBio.supported ? `<form id="vt-bioform" autocomplete="off"><label>Master password (sent end-to-end encrypted, once)<input id="vt-pw" type="password" dir="ltr" autocomplete="current-password" required></label>
              <button class="btn amber" type="submit">Enable ${esc(locBio.label)}</button></form>` : `<p class="hint">Connect over HTTPS (Relay or iPhone certificate) to manage Vault items from this phone.</p>`}
        </div>`;
        $("vt-biorev")?.addEventListener("click", () => run(() => bioRevokeFlow(), `${locBio.label} removed.`));
        $("vt-bioform")?.addEventListener("submit", (e) => {
          e.preventDefault();
          run(() => bioEnrollFlow($("vt-pw").value), `${locBio.label} enabled!`);
        });
        return;
      }
      main.innerHTML = `<div class="vt-gate"><h2>${v.need ? "Unlock Vault for Alfred" : "Vault"}</h2>
        <p>${v.need ? `Alfred is waiting for you: <b>${esc(v.need)}</b>` : `Unlock Alfred's Vault from your phone using ${esc(locBio.label)}.`}</p>
        <p class="tm-msg" id="vt-msg" role="alert"></p>
        ${bioReady
          ? `<button class="btn amber" type="button" id="vt-biogo">Unlock with ${esc(locBio.label)}</button>
             <button class="link" type="button" id="vt-biorev">Reset ${esc(locBio.label)} on this phone</button>`
          : locBio.supported
            ? `<form id="vt-bioform" autocomplete="off"><p class="hint">Type your master password once (encrypted end-to-end with P-256 ECDH) to enroll ${esc(locBio.label)} and unlock now:</p>
               <label>Master password<input id="vt-pw" type="password" dir="ltr" autocomplete="current-password" required></label>
               <button class="btn amber" type="submit">Enable ${esc(locBio.label)} &amp; Unlock</button></form>`
            : `<p class="hint">Biometrics aren't set up on this phone. Enable Fingerprint/Face in phone settings, or connect over HTTPS (Relay) to unlock with your password.</p>`}
      </div>`;
      $("vt-biogo")?.addEventListener("click", () => run(async () => {
        const waiting = v.need;
        await bioUnlockFlow(v.need || "Unlock Alfred Vault");
        toast(waiting ? "Vault unlocked — Alfred carries on." : "Vault unlocked.");
        if (waiting) close();
      }));
      $("vt-biorev")?.addEventListener("click", () => run(() => bioRevokeFlow(), "Cleared. Enter your master password to re-enable."));
      $("vt-bioform")?.addEventListener("submit", (e) => {
        e.preventDefault();
        run(async () => {
          const waiting = v.need;
          await bioEnrollFlow($("vt-pw").value);
          toast(waiting ? `${locBio.label} enabled — Alfred carries on.` : `${locBio.label} enabled & Vault unlocked.`);
          if (waiting) close();
        });
      });
      return;
    }

    main.innerHTML = `<form class="vt-gate" id="vt-form" autocomplete="on">
      <h2>${make ? "Make your vault" : code ? "Open with the recovery code" : "Vault"}</h2>
      <p>${make ? "Passwords, tokens and keys, encrypted on this computer. Choose one master password for all of them; Alfred never keeps it." : v.need && !code ? `Alfred is waiting for you: ${esc(v.need)}` : code ? "Then choose a new master password." : bioReady ? `Use ${esc(locBio.label)} or type your master password.` : "Type your master password."}</p>
      ${bioReady ? `<button class="btn amber" type="button" id="vt-biogo">Unlock with ${esc(locBio.label)}</button>` : ""}
      ${make ? "" : `<input type="text" name="username" value="Alfred Vault" autocomplete="username" tabindex="-1" aria-hidden="true" style="position:absolute;opacity:0;width:1px;height:1px;pointer-events:none">
        <label>${code ? "Recovery code" : "Master password"}<input id="vt-pw" type="${code ? "text" : "password"}" dir="ltr" autocomplete="${code ? "off" : "current-password"}" required></label>`}
      ${make || code ? `<label>New master password<input id="vt-new" type="password" dir="ltr" autocomplete="new-password" required></label>
        <label>The same again<input id="vt-new2" type="password" dir="ltr" autocomplete="new-password" required></label>
        <p class="hint">At least 10 characters. Four or five unrelated words work well.</p>` : ""}
      ${bioCanSetup ? `<label class="vt-check"><input type="checkbox" id="vt-bio-opt" ${isPhone ? "checked" : ""}> Enable ${esc(locBio.label)} on this device</label>` : ""}
      ${!make && !code && isApple() && isIpHost(location.hostname) ? `<p class="hint">Tip: Save the password in iOS Passwords for 1-tap Face ID AutoFill, or turn on Relay (HTTPS domain) for direct Face ID passkey unlock.</p>` : ""}
      <p class="tm-msg" id="vt-msg" role="alert"></p>
      <button class="btn ${bioReady ? "" : "amber"}" type="submit">${make ? "Make the vault" : "Unlock"}</button>
      ${make ? "" : `<button class="link" type="button" id="vt-alt">${code ? "Use the master password" : "I forgot the master password"}</button>`}</form>`;
    if (!make) $("vt-alt").onclick = () => { at.page = code ? "all" : "recover"; draw(); };
    $("vt-biogo")?.addEventListener("click", () => run(async () => {
      const waiting = v.need;
      await bioUnlockFlow(v.need || "Unlock Alfred Vault");
      at.page = "all";
      if (waiting) { toast("Unlocked — Alfred carries on."); close(); }
    }));
    $("vt-form").onsubmit = (e) => {
      e.preventDefault();
      const pw = $("vt-pw")?.value, fresh = $("vt-new")?.value;
      if (fresh !== undefined && fresh !== $("vt-new2").value) { $("vt-msg").textContent = "The two passwords aren't the same."; $("vt-msg").classList.add("bad"); return; }
      const wantBio = Boolean($("vt-bio-opt")?.checked);
      run(async () => {
        const waiting = v.need;
        const r = make ? await post("create", { password: fresh }) : code ? await post("master", { password: pw, master: fresh, recovery: true }) : await post("unlock", { password: pw });
        session = r.session; recovery = r.recovery || ""; at.page = "all";
        if (wantBio && !make && !code) {
          try { await bioEnrollFlow(""); toast(`${locBio.label} enabled!`); }
          catch (be) { toast(be.message); }
        }
        if (waiting) { toast("Thank you. Alfred carries on."); close(); }
      });
    };
    if (!bioReady) main.querySelector("input:not([aria-hidden])")?.focus();
  }

  // ---------------- the list
  const PAGES = () => [["all", "Everything", v.items.length], ...v.folders.map((f) => [`f:${f}`, f, v.items.filter((i) => i.folder === f || i.folder.startsWith(f + "/")).length])];
  function list() {
    const h = v.health, set = new Set([...h.weak, ...h.reused, ...h.due]);
    const inFolder = at.page.startsWith("f:") ? at.page.slice(2) : "";
    let items = at.page === "trash" ? v.trash : at.page === "care" ? v.items.filter((i) => set.has(i.id)) : inFolder ? v.items.filter((i) => i.folder === inFolder || i.folder.startsWith(inFolder + "/")) : v.items;
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    if (words.length) items = items.filter((i) => { const t = [i.name, i.folder, v.kinds[i.kind].label, ...i.tags, ...i.fields.map((f) => f.value)].join(" ").toLowerCase(); return words.every((w) => t.includes(w)); });
    const why = (i) => [h.weak.includes(i.id) && "weak password", h.reused.includes(i.id) && "used twice", h.due.includes(i.id) && "due for a change"].filter(Boolean).join(", ");
    return items.map((i) => {
      const sub = i.fields.find((f) => !f.secret && f.value && f.name !== "url")?.value || i.fields.find((f) => f.name === "url")?.value || "";
      return `<button class="vt-item" type="button" data-item="${esc(i.id)}" ${at.item === i.id ? "aria-current=true" : ""}>
        <b dir="auto">${esc(i.name)}</b><small>${esc(v.kinds[i.kind].label)}${i.folder && !inFolder ? ` · ${esc(i.folder)}` : ""}</small>
        <span dir="auto">${esc(sub)}</span>${why(i) ? `<em>${esc(why(i))}</em>` : ""}</button>`;
    }).join("") || `<p class="empty">${words.length ? "Nothing matches." : at.page === "trash" ? "The trash is empty." : at.page === "care" ? "Nothing needs attention." : "Nothing here yet."}</p>`;
  }
  function draw() {
    if (!v) return;
    if (!v.session || recovery) return gate();
    root.classList.remove("vt-shut");
    const care = new Set([...v.health.weak, ...v.health.reused, ...v.health.due]).size;
    const tab = (id, words, n, hot) => `<button class="cr-tab" type="button" data-page="${esc(id)}" ${at.page === id && !["new", "log", "settings"].includes(at.view) ? "aria-current=true" : ""}><span dir="auto">${esc(words)}</span>${n ? (hot ? `<b class="cr-hot">${n}</b>` : `<small>${n}</small>`) : ""}</button>`;
    rail.innerHTML = `<button class="btn cr-invite" type="button" data-new>Add an item</button>
      ${v.inbox.length ? tab("inbox", "Sent to you", v.inbox.length, true) : ""}
      ${PAGES().map(([id, w, n]) => tab(id, w, n)).join("")}
      <h3>Company</h3>${tab("ops", "OpsVault", 0)}
      <h3>Care</h3>${tab("care", "Needs attention", care, true)}${tab("trash", "Trash", v.trash.length)}${tab("log", "What was used", 0)}${tab("settings", "Lock and settings", 0)}
      <button class="link vt-lock" type="button" data-lock>Lock now</button>`;
    rail.querySelector("[data-new]").onclick = () => { draft = { kind: "login", name: "", folder: at.page.startsWith("f:") ? at.page.slice(2) : "", alfred: "ask", fields: null }; at.item = ""; draw(); };
    rail.querySelector("[data-lock]").onclick = () => run(async () => { await post("lock"); session = ""; forget(); });
    rail.querySelectorAll("[data-page]").forEach((b) => (b.onclick = () => { at = { page: b.dataset.page }; draft = null; forget(); draw(); }));
    if (draft) return form();
    if (at.page === "inbox") return inbox();
    if (at.page === "ops") return company();
    if (at.page === "log") return log();
    if (at.page === "settings") return settings();
    main.innerHTML = `<div class="vt-split ${at.item ? "has-item" : ""}"><div class="vt-list"><input id="vt-q" type="search" placeholder="Search names, addresses, usernames" aria-label="Search the vault" value="${esc(q)}"><div id="vt-items">${list()}</div></div>
      <div class="vt-detail" id="vt-detail"></div></div>`;
    const bind = () => main.querySelectorAll("[data-item]").forEach((b) => (b.onclick = () => { at.item = b.dataset.item; forget(); draw(); }));
    bind();
    $("vt-q").oninput = (e) => { q = e.target.value; $("vt-items").innerHTML = list(); bind(); };
    detail();
  }

  // ---------------- one item
  const DOTS = "••••••••••";
  function detail() {
    const box = $("vt-detail"), i = item(at.item);
    if (!i) { box.innerHTML = `<p class="empty">${v.items.length ? "Choose an item to see it." : "Add your first login, token or key. Alfred can then use it when you ask him to, without ever seeing it."}</p>`; return; }
    const friends = v.people;
    box.innerHTML = `<header class="vt-head"><button class="link vt-back" type="button" data-back>Back</button><h2 dir="auto">${esc(i.name)}</h2>
        <p>${esc(v.kinds[i.kind].label)}${i.folder ? ` in ${esc(i.folder)}` : ""}${i.from ? `, from ${esc(i.from)}` : ""}</p></header>
      <dl class="vt-fields">${i.fields.map((f) => {
        const val = shown[`${i.id}/${f.name}`], many = (val ?? f.value).includes("\n");
        return `<div><dt>${esc(f.label)}</dt><dd><${many ? "pre" : "span"} class="${f.secret ? "vt-secret" : ""}" dir="ltr">${f.secret ? (val !== undefined ? esc(val) : f.set ? DOTS : "Empty") : esc(f.value) || "Empty"}</${many ? "pre" : "span"}>
          ${f.set ? `<span class="vt-acts">${f.secret ? `<button class="link" type="button" data-show="${esc(f.name)}">${val !== undefined ? "Hide" : "Show"}</button>` : ""}<button class="link" type="button" data-copy="${esc(f.name)}">Copy</button></span>` : ""}
          ${f.secret && f.set && f.strength !== null && /pass|pin|secret/.test(f.name) ? `<small class="vt-s${f.strength}">${STRONG[f.strength]}</small>` : ""}
          ${f.versions.length > 1 ? `<details><summary>${f.versions.length - 1} older</summary>${f.versions.slice(1).map((o) => `<p>${esc(day(o.at))} <button class="link" type="button" data-old="${esc(f.name)}" data-v="${o.v}">Go back to this one</button></p>`).join("")}</details>` : ""}</dd></div>`;
      }).join("")}
        <div><dt>Alfred</dt><dd><span>${USE[i.alfred]}${i.critical ? ". Critical: always asks" : ""}</span></dd></div>
        <div><dt>Last changed</dt><dd><span>${esc(day(i.rotated))}${i.rotate ? `, to be changed every ${i.rotate} days${i.due ? " (due now)" : ""}` : ""}</span></dd></div></dl>
      <p class="tm-msg" id="vt-msg" role="alert"></p>
      <div class="cr-acts">${i.deleted ? `<button class="btn" type="button" data-undelete>Put back</button><button class="link danger" type="button" data-forever>Delete for good</button>`
        : `<button class="btn" type="button" data-edit>Edit</button>${friends.length ? `<select id="vt-to" aria-label="Send to a teammate"><option value="">Send to a teammate…</option>${friends.map((p) => `<option value="${esc(p.pid)}" ${p.vault ? "" : "disabled"}>${esc(p.name)}${p.vault ? "" : " (no vault yet)"}</option>`).join("")}</select>` : ""}<button class="link danger" type="button" data-del>Move to the trash</button>`}</div>`;
    const on = (sel, fn) => box.querySelectorAll(sel).forEach((b) => (b.onclick = () => fn(b)));
    on("[data-back]", () => { at.item = ""; forget(); draw(); });
    on("[data-show]", async (b) => {
      const k = `${i.id}/${b.dataset.show}`;
      if (shown[k] !== undefined) { delete shown[k]; return detail(); }
      try { shown[k] = (await post("reveal", { id: i.id, field: b.dataset.show })).value; } catch (e) { return toast(e.message); }
      detail(); clearInterval(timer); timer = setTimeout(() => { forget(); if (!root.hidden && v?.session && !draft) draw(); }, SHOW_S * 1000);
    });
    on("[data-copy]", async (b) => {
      const f = i.fields.find((x) => x.name === b.dataset.copy);
      try {
        const val = f.secret ? (await post("reveal", { id: i.id, field: f.name, copy: true })).value : f.value;
        if (!(await put(val))) return toast("This window may not use the clipboard. Use Show instead.");
      } catch (e) { return toast(e.message); }
      clearTimeout(clip);
      if (f.secret) clip = setTimeout(() => put(" "), CLIP_S * 1000);
      toast(f.secret ? `Copied. Gone from the clipboard in ${CLIP_S} seconds.` : "Copied");
    });
    on("[data-old]", (b) => run(() => post("restore", { id: i.id, field: b.dataset.old, version: +b.dataset.v }), "The older value is back."));
    on("[data-edit]", () => { draft = JSON.parse(JSON.stringify(i)); forget(); draw(); });
    on("[data-del]", () => run(async () => { await post("delete", { id: i.id }); at.item = ""; }, "Moved to the trash."));
    on("[data-undelete]", () => run(() => post("undelete", { id: i.id }), "It's back."));
    on("[data-forever]", (b) => { if (b.dataset.sure) run(async () => { await post("delete", { id: i.id, forever: true }); at.item = ""; }, "Deleted for good."); else { b.dataset.sure = 1; b.textContent = "Press again: this can't be undone"; } });
    const to = $("vt-to");
    if (to) to.onchange = () => { const p = friends.find((x) => x.pid === to.value); if (p) run(() => post("share", { id: i.id, pid: p.pid }), `Sent to ${p.name}, readable only in their vault.`); };
  }

  // ---------------- add or change
  function form() {
    const d = draft, has = Object.fromEntries((d.fields || []).map((f) => [f.name, f]));
    const base = d.id ? [] : v.kinds[d.kind].fields.map((f) => ({ ...f, value: "" }));
    d.rows ||= (d.id ? d.fields.map((f) => ({ ...f, value: f.secret ? null : f.value })) : base);
    const long = (f) => /key|note|cert/.test(f.name) && f.name !== "api_key";
    main.innerHTML = `<div class="cr-scroll"><form class="cr-form vt-form" id="vt-form" autocomplete="off"><h2>${d.id ? "Edit item" : "Add an item"}</h2>
      ${d.id ? "" : `<label>What is it<select id="vt-kind">${Object.entries(v.kinds).map(([k, x]) => `<option value="${k}" ${k === d.kind ? "selected" : ""}>${esc(x.label)}</option>`).join("")}</select></label>`}
      <label>Name<input id="vt-name" value="${esc(d.name)}" dir="auto" maxlength="200" required placeholder="For example: Jira"></label>
      <label>Folder (optional)<input id="vt-folder" value="${esc(d.folder)}" dir="auto" list="vt-folders" placeholder="For example: Work/Servers"><datalist id="vt-folders">${v.folders.map((f) => `<option value="${esc(f)}">`).join("")}</datalist></label>
      ${d.rows.map((f, n) => `<div class="vt-row"><label>${esc(f.label)}${f.set && f.secret ? " (leave empty to keep it)" : ""}
        ${long(f) ? `<textarea data-f="${n}" dir="ltr" rows="4" spellcheck="false" class="${f.secret ? "vt-mask" : ""}">${esc(f.value || "")}</textarea>` : `<input data-f="${n}" dir="ltr" type="${f.secret ? "password" : "text"}" autocomplete="new-password" spellcheck="false" value="${esc(f.value || "")}">`}</label>
        <span class="vt-acts">${f.secret && !long(f) ? `<button class="link" type="button" data-see="${n}">Show</button><button class="link" type="button" data-make="${n}">Make one up</button>` : ""}<button class="link danger" type="button" data-cut="${n}">Remove</button></span></div>`).join("")}
      <div class="vt-row"><label>One more field<input id="vt-more" placeholder="Its name, for example: PIN" dir="auto"></label><span class="vt-acts"><button class="link" type="button" data-add="1">Add as secret</button><button class="link" type="button" data-add="">Add as plain</button></span></div>
      <label>May Alfred use it<select id="vt-use">${Object.entries(USE).map(([k, w]) => `<option value="${k}" ${k === d.alfred ? "selected" : ""}>${w}</option>`).join("")}</select></label>
      <p class="hint">He never sees the value. He names the item, and it's put into the command or the field for him.</p>
      <label>Change it every (days, 0 for never)<input id="vt-rot" type="number" min="0" max="3650" value="${d.rotate || 0}"></label>
      <label class="vt-check"><input type="checkbox" id="vt-crit" ${d.critical ? "checked" : ""}> Critical: Alfred asks every time, whatever is set above</label>
      <p class="tm-msg" id="vt-msg" role="alert"></p>
      <div class="cr-acts"><button class="btn amber" type="submit">Save</button><button class="btn" type="button" id="vt-no">Cancel</button></div></form></div>`;
    const keep = () => { d.name = $("vt-name").value; d.folder = $("vt-folder").value; d.alfred = $("vt-use").value; d.rotate = +$("vt-rot").value || 0; d.critical = $("vt-crit").checked;
      main.querySelectorAll("[data-f]").forEach((x) => { const f = d.rows[+x.dataset.f]; f.value = x.value || (f.set && f.secret ? null : ""); }); };
    const on = (sel, fn) => main.querySelectorAll(sel).forEach((b) => (b.onclick = () => fn(b)));
    if ($("vt-kind")) $("vt-kind").onchange = (e) => { keep(); d.kind = e.target.value; d.rows = null; form(); };
    on("[data-see]", (b) => { const x = main.querySelector(`[data-f="${b.dataset.see}"]`); x.type = x.type === "password" ? "text" : "password"; b.textContent = x.type === "password" ? "Show" : "Hide"; });
    on("[data-make]", async (b) => { try { const x = main.querySelector(`[data-f="${b.dataset.make}"]`); x.value = (await post("generate", {})).value; x.type = "text"; } catch (e) { toast(e.message); } });
    on("[data-cut]", (b) => { keep(); d.rows.splice(+b.dataset.cut, 1); form(); });
    on("[data-add]", (b) => { const label = $("vt-more").value.trim(); if (!label) return $("vt-more").focus(); keep(); d.rows.push({ name: label, label, secret: !!b.dataset.add, value: "" }); form(); main.querySelector(`[data-f="${d.rows.length - 1}"]`).focus(); });
    $("vt-no").onclick = () => { draft = null; draw(); };
    $("vt-form").onsubmit = (e) => { e.preventDefault(); keep(); run(async () => {
      const r = await post("save", { id: d.id, kind: d.kind, name: d.name, folder: d.folder, alfred: d.alfred, rotate: d.rotate, critical: d.critical,
        fields: d.rows.map((f) => ({ name: f.name, label: f.label, secret: f.secret, ...(f.value === null ? {} : { value: f.value }) })) });
      draft = null; at = { page: at.page.startsWith("f:") || at.page === "all" ? at.page : "all", item: r.id };
    }, "Saved."); };
    if (!d.name) $("vt-name").focus();
  }

  // ---------------- the company's OpsVault (core/alfredo/opsvault.py)
  async function company(force = false) {
    const o = v.ops;
    if (!o.on) {
      ops = null; opsItem = null;
      if (o.off) { main.innerHTML = `<div class="cr-scroll"><p class="hint">${esc(o.off)}</p></div>`; return; }
      main.innerHTML = `<div class="cr-scroll"><form class="cr-form vt-form" id="vt-form"><h2>Connect OpsVault</h2>
        <p class="hint">You sign in with your own account in the browser. Alfred then finds what you may see there and uses it when you ask him to. He can't change anything, and OpsVault logs each secret he uses.</p>
        <label>Address<input id="vt-ops" dir="ltr" placeholder="https://opsvault.example.com" value="${esc(o.preset || "")}" required></label>
        <p class="tm-msg" id="vt-msg" role="alert"></p><button class="btn amber" type="submit">Sign in</button></form></div>`;
      $("vt-form").onsubmit = (e) => { e.preventDefault(); const p = $("vt-msg"); p.classList.remove("bad"); p.textContent = "Sign in on the page that opened in your browser…"; run(() => post("ops-connect", { url: $("vt-ops").value }), "OpsVault is connected."); };
      return;
    }
    const list = () => { const w = opsQ.toLowerCase().split(/\s+/).filter(Boolean);
      return (ops || []).filter((i) => w.every((x) => `${i.name} ${i.folder} ${i.username} ${i.url} ${i.tags.join(" ")}`.toLowerCase().includes(x))).slice(0, 300).map((i) => `<button class="vt-item" type="button" data-ops="${esc(i.id)}" ${opsItem?.id === i.id ? "aria-current=true" : ""}><b dir="auto">${esc(i.name)}</b><small>${esc(v.kinds[i.kind]?.label || i.kind)}</small><span dir="auto">${esc([i.folder, i.username].filter(Boolean).join(", "))}</span>${i.critical ? "<em>critical</em>" : ""}</button>`).join("") || `<p class="empty">${ops ? "Nothing here that you can see." : "Reading OpsVault…"}</p>`; };
    main.innerHTML = `<div class="vt-split ${opsItem ? "has-item" : ""}"><div class="vt-list"><input id="vt-q" type="search" placeholder="Search OpsVault" aria-label="Search OpsVault" value="${esc(opsQ)}"><div id="vt-items">${list()}</div></div><div class="vt-detail" id="vt-detail"></div></div>`;
    const bind = () => main.querySelectorAll("[data-ops]").forEach((b) => (b.onclick = async () => { opsShown = {}; opsWhy = ""; try { opsItem = { ...(await post("ops-item", { id: b.dataset.ops })), folder: ops.find((x) => x.id === b.dataset.ops)?.folder }; } catch (e) { return toast(e.message); } if (at.page === "ops") company(); }));
    bind(); $("vt-q").oninput = (e) => { opsQ = e.target.value; $("vt-items").innerHTML = list(); bind(); };
    opsDetail();
    if (!ops || force) try { ops = (await post("ops-list", { force })).items; if (at.page === "ops" && $("vt-items")) { $("vt-items").innerHTML = list(); bind(); } } catch (e) { if (at.page === "ops" && $("vt-items")) $("vt-items").innerHTML = `<p class="empty">${esc(e.message)}</p>`; }
  }
  function opsDetail() {
    const box = $("vt-detail"), i = opsItem, o = v.ops;
    if (!i) {
      box.innerHTML = `<header class="vt-head"><h2>OpsVault</h2><p><span dir="ltr">${esc(o.url)}</span>${o.name ? `, signed in as ${esc(o.name)}` : ""}</p></header>
        <label class="vt-line">May Alfred use these<select id="vt-opsuse">${Object.entries(USE).map(([k, w]) => `<option value="${k}" ${k === o.use ? "selected" : ""}>${w}</option>`).join("")}</select></label>
        <p class="hint">Critical ones always ask. A secret needs a sign-in from the last 15 minutes; when it's older, the sign-in page opens and he carries on afterwards.</p>
        <div class="cr-acts"><button class="btn" type="button" data-again>Read it again</button><button class="link danger" type="button" data-off>Disconnect</button></div>`;
      $("vt-opsuse").onchange = (e) => run(() => post("ops-use", { use: e.target.value }), "Saved.");
      box.querySelector("[data-again]").onclick = () => company(true);
      box.querySelector("[data-off]").onclick = () => run(() => post("ops-disconnect"), "OpsVault is disconnected.");
      return;
    }
    box.innerHTML = `<header class="vt-head"><button class="link vt-back vt-opsback" type="button" data-back>Back</button><h2 dir="auto">${esc(i.name)}</h2><p>${esc(v.kinds[i.kind]?.label || i.kind)}${i.folder ? ` in ${esc(i.folder)}` : ""}</p></header>
      ${i.critical ? `<label class="vt-line">Why you need it (OpsVault asks for this)<input id="vt-why" dir="auto" value="${esc(opsWhy)}"></label>` : ""}
      <dl class="vt-fields">${i.fields.map((f) => { const val = opsShown[f.name]; return `<div><dt>${esc(f.label || f.name)}</dt><dd><span class="${f.is_secret ? "vt-secret" : ""}" dir="ltr">${f.is_secret ? (val !== undefined ? esc(val) : DOTS) : esc(f.value) || "Empty"}</span><span class="vt-acts">${f.is_secret ? `<button class="link" type="button" data-show="${esc(f.name)}">${val !== undefined ? "Hide" : "Show"}</button>` : ""}${f.is_secret || f.value ? `<button class="link" type="button" data-copy="${esc(f.name)}">Copy</button>` : ""}</span></dd></div>`; }).join("")}</dl>
      <p class="hint">Tell Alfred to use it by name: <span dir="auto">OpsVault/${esc(i.folder ? i.folder + "/" : "")}${esc(i.name)}</span></p>`;
    const ask = (f, copy) => post("ops-reveal", { id: i.id, field: f, copy, reason: (opsWhy = $("vt-why")?.value || "") });
    box.querySelector("[data-back]").onclick = () => { opsItem = null; opsShown = {}; company(); };
    box.querySelectorAll("[data-show]").forEach((b) => (b.onclick = async () => { const k = b.dataset.show; if (opsShown[k] !== undefined) delete opsShown[k]; else { try { opsShown[k] = (await ask(k, false)).value; } catch (e) { return toast(e.message); } clearTimeout(timer); timer = setTimeout(() => { opsShown = {}; if (at.page === "ops" && !root.hidden && $("vt-detail")) opsDetail(); }, SHOW_S * 1000); } if (opsItem === i && $("vt-detail")) opsDetail(); }));
    box.querySelectorAll("[data-copy]").forEach((b) => (b.onclick = async () => { const f = i.fields.find((x) => x.name === b.dataset.copy); try { const val = f.is_secret ? (await ask(f.name, true)).value : f.value; if (!(await put(val))) return toast("This window may not use the clipboard. Use Show instead."); } catch (e) { return toast(e.message); } clearTimeout(clip); if (f.is_secret) clip = setTimeout(() => put(" "), CLIP_S * 1000); toast(f.is_secret ? `Copied. Gone from the clipboard in ${CLIP_S} seconds.` : "Copied"); }));
  }

  function inbox() {
    main.innerHTML = `<div class="cr-scroll"><h2>Sent to you</h2>${v.inbox.map((m) => `<div class="cr-ask"><p><b dir="auto">${esc(m.name)}</b> (${esc(v.kinds[m.kind].label)}) from ${esc(m.who)}, ${esc(day(m.at))}</p>
      <div class="cr-acts"><button class="btn amber" type="button" data-keep="${esc(m.id)}">Keep it</button><button class="btn" type="button" data-throw="${esc(m.id)}">Throw it away</button></div></div>`).join("") || `<p class="empty">Nothing is waiting.</p>`}</div>`;
    main.querySelectorAll("[data-keep]").forEach((b) => (b.onclick = () => run(() => post("answer", { id: b.dataset.keep, keep: true, folder: "From the crew" }), "Kept, in \"From the crew\".")));
    main.querySelectorAll("[data-throw]").forEach((b) => (b.onclick = () => run(() => post("answer", { id: b.dataset.throw, keep: false }), "Thrown away.")));
  }
  function log() {
    main.innerHTML = `<div class="cr-scroll"><h2>What was used</h2><ul class="rows">${v.log.map((e) => `<li class="row"><span class="what" dir="auto">${esc(e.what)}${e.item ? `: ${esc(e.item)}` : ""}${e.field ? ` <small>${esc(e.field)}</small>` : ""}</span><span class="how">${e.by === "Alfred" ? "Alfred" : "You"}, ${esc(day(e.at))}</span></li>`).join("")}</ul></div>`;
  }
  function settings() {
    const locBio = localBioInfo();
    const enrolledHere = locBio.supported && locBio.enrolled && bioSrv?.enrolled;
    const devs = v.bio_devices || bioSrv?.devices || [];
    main.innerHTML = `<div class="cr-scroll"><h2>Lock and settings</h2>
      <label class="vt-line">Lock when unused for<select id="vt-after">${Object.entries(LOCK).sort((a, b) => (+a[0] || 1e9) - (+b[0] || 1e9)).map(([k, w]) => `<option value="${k}" ${+k === v.lock ? "selected" : ""}>${w}</option>`).join("")}</select></label>
      <p class="hint">Alfred can use the vault while it's open. When it's locked, he asks you to open it and carries on by himself.</p>
      <section style="margin:18px 0;padding:12px 14px;border-radius:12px;border:1px solid var(--hair);background:rgba(255,255,255,.025)">
        <h3 style="margin:0 0 6px">Phone biometric unlock (Fingerprint / Face ID)</h3>
        <p class="hint" style="margin:0 0 10px">Unlock Alfred's Vault from your phone with Fingerprint or Face ID when you're away—so Alfred can unlock your computer or use saved passwords without touching the desktop.</p>
        ${locBio.supported
          ? `<div class="cr-acts">${enrolledHere
              ? `<button class="btn" type="button" id="vt-bio-off">Disable ${esc(locBio.label)} on this device</button>`
              : `<button class="btn amber" type="button" id="vt-bio-on">Enable ${esc(locBio.label)} on this device</button>`}</div>`
          : `<p class="hint">${isApple() && isIpHost(location.hostname)
              ? "Direct Face ID passkey unlock requires an HTTPS domain (enable Relay in Devices). On a LAN IP you can still save the master password in iOS Passwords for 1-tap Face ID AutoFill."
              : "Open Alfred on your Android or iPhone to enroll Fingerprint / Face ID."}</p>`}
        ${devs.length ? `<ul class="rows" style="margin-top:10px">${devs.map((d) => `<li class="row"><span class="what" dir="auto">${esc(d.name)}</span><span class="how">${d.created ? esc(day(d.created)) : ""}</span><button class="link danger" type="button" data-biorem="${esc(d.id)}">Remove</button></li>`).join("")}</ul>` : ""}
      </section>
      <form class="cr-form vt-form" id="vt-form"><h3>Change the master password</h3>
        <label>The one you have<input id="vt-pw" type="password" dir="ltr" autocomplete="off" required></label>
        <label>The new one<input id="vt-new" type="password" dir="ltr" autocomplete="new-password" required></label>
        <label>The new one again<input id="vt-new2" type="password" dir="ltr" autocomplete="new-password" required></label>
        <p class="tm-msg" id="vt-msg" role="alert"></p><div class="cr-acts"><button class="btn" type="submit">Change it</button></div></form></div>`;
    $("vt-after").onchange = (e) => run(() => post("settings", { lock: +e.target.value }), "Saved.");
    $("vt-bio-on")?.addEventListener("click", () => run(() => bioEnrollFlow(""), `${locBio.label} enabled on this device.`));
    $("vt-bio-off")?.addEventListener("click", () => run(() => bioRevokeFlow(""), `${locBio.label} disabled on this device.`));
    main.querySelectorAll("[data-biorem]").forEach((b) => (b.onclick = () => run(() => bioRevokeFlow(b.dataset.biorem), "Removed biometric access.")));
    $("vt-form").onsubmit = (e) => { e.preventDefault();
      if ($("vt-new").value !== $("vt-new2").value) { $("vt-msg").textContent = "The two new passwords aren't the same."; $("vt-msg").classList.add("bad"); return; }
      run(async () => { session = (await post("master", { password: $("vt-pw").value, master: $("vt-new").value })).session; }, "The master password is changed."); };
  }

  const close = () => { root.hidden = true; forget(); draft = null; main.innerHTML = rail.innerHTML = ""; };
  $("vault-close").onclick = close;
  addEventListener("keydown", (e) => { if (e.key === "Escape" && !root.hidden && !e.defaultPrevented) close(); });
  return {
    async open() { root.hidden = false; at = { page: "all" }; q = ""; main.innerHTML = `<p class="empty" style="padding:22px">Opening…</p>`; try { await load(); } catch (e) { main.innerHTML = `<p class="empty" style="padding:22px">${esc(e.message)}</p>`; } if (session) $("vault-close").focus({ preventScroll: true }); },
    close,
    onBioDone(_action, ok, sealed, err) {
      const p = pendingBio; pendingBio = null;
      if (!p) return;
      if (ok && sealed) p.resolve(sealed);
      else p.reject(new Error(err || "Biometric cancelled."));
    },
    /** The core says it was locked or opened, or Alfred is waiting for it. */
    async on(ev) {
      count.hidden = !ev.need; count.textContent = "!";
      if (ev.need && root.hidden && document.visibilityState === "visible" && (await load().then(() => true, () => false))) {
        await this.open();
        // On native Android where biometrics are already enrolled, trigger the Fingerprint/Face prompt immediately!
        if (nativeBio() && localBioInfo().enrolled && bioSrv?.enrolled) {
          setTimeout(() => $("vt-biogo")?.click(), 200);
        }
        return;
      }
      if (!root.hidden && !draft && !busy) await load().catch(() => {});
    },
  };
}
