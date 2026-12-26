// Alfred's launch splash (motion-effects 16, particle logo, in hold mode). One clock: draw(t) works out
// every frame from the time alone, window.seek(t) draws any moment. Seeded, so every launch is identical.
// Motes of light gather into a line, the silver dome settles over it and lifts, light spills out of the
// gap (the A's crossbar), the amber knob springs on, a glint crosses the metal, "Alfred" rises.
(function () {
  var S = document.getElementById("splash");
  if (!S) return;
  var render = /[?&]render\b/.test(location.search);
  var seen = false;
  try { seen = sessionStorage.getItem("alfred-splash") === "1"; sessionStorage.setItem("alfred-splash", "1"); } catch (e) {}
  if (seen && !render) { S.remove(); return; }
  var NS = "http://www.w3.org/2000/svg";
  var svg = S.querySelector("svg"), word = S.querySelector(".sp-word");
  function q(c) { return S.querySelector(c); }
  var dome = q(".sp-dome"), legs = q(".sp-legs"), beam = q(".sp-beam"), spill = q(".sp-spill"), knob = q(".sp-knob"),
      halo = q(".sp-halo"), ghost = q(".sp-ghost"), glint = q(".sp-glint"), motesG = q(".sp-motes"), dustG = q(".sp-dust");
  var letters = [].slice.call(word.children);

  var seed = 20261226;
  function rnd() { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; }
  function clamp(x) { return x < 0 ? 0 : x > 1 ? 1 : x; }
  function span(t, a, b) { return clamp((t - a) / (b - a)); }
  function out3(x) { return 1 - Math.pow(1 - x, 3); }
  function io3(x) { return x < .5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2; }
  function el(tag, attrs, parent) { var e = document.createElementNS(NS, tag); for (var k in attrs) e.setAttribute(k, attrs[k]); parent.appendChild(e); return e; }

  // Motes: each lands on the line just as the light reaches it, from the centre outwards.
  var motes = [];
  for (var i = 0; i < 72; i++) {
    var tx = 100 + (i + .5) / 72 * 312, land = .32 + .58 * Math.abs(tx - 256) / 156 + rnd() * .05, dur = .5 + rnd() * .3;
    var m = { a: rnd() * Math.PI * 2, r: .62 + rnd() * .5, tx: tx, ty: 324 + (rnd() - .5) * 4, t0: land - dur, t1: land,
              bend: (rnd() - .5) * .9, size: 1.4 + rnd() * 2.2, tw: rnd() * 6.28 };
    m.trail = el("line", { stroke: "#4FD8FF", "stroke-linecap": "round", "stroke-width": m.size * .9 }, motesG);
    m.dot = el("circle", { r: m.size, fill: "#CFF6FF" }, motesG);
    motes.push(m);
  }
  // Dust: drifts up through the spilled light for as long as the splash is open.
  var dust = [];
  for (var j = 0; j < 22; j++) {
    dust.push({ x: 140 + rnd() * 232, ph: rnd(), sp: .22 + rnd() * .18, sw: rnd() * 6.28, r: .8 + rnd() * 1.6,
                dot: el("circle", { fill: "#BFF2FF" }, dustG) });
  }

  var k = 1, vb = { x: 0, y: 0, w: 512, h: 512 };
  function layout() {
    var vw = innerWidth, vh = innerHeight, markPx = Math.max(180, Math.min(290, Math.min(vw, vh) * .5));
    k = markPx / 328; vb.w = vw / k; vb.h = vh / k; vb.x = 256 - vb.w / 2; vb.y = 326 - vb.h / 2;
    svg.setAttribute("viewBox", vb.x + " " + vb.y + " " + vb.w + " " + vb.h);
    word.style.top = ((468 - vb.y) * k) + "px"; word.style.fontSize = (52 * k) + "px";
  }

  function moteAt(m, p) {               // a gentle arc from outside the screen to its place on the line
    var R = Math.hypot(vb.w, vb.h) / 2 * m.r, sx = 256 + Math.cos(m.a) * R, sy = 318 + Math.sin(m.a) * R;
    var cx = (sx + m.tx) / 2 - (m.ty - sy) * m.bend, cy = (sy + m.ty) / 2 + (m.tx - sx) * m.bend, u = 1 - p;
    return [u * u * sx + 2 * u * p * cx + p * p * m.tx, u * u * sy + 2 * u * p * cy + p * p * m.ty];
  }

  function draw(t) {
    // 1. motes fly in (0 to 0.9 s) and fade into the line as they land
    for (var i = 0; i < motes.length; i++) {
      var m = motes[i], p = out3(span(t, m.t0, m.t1)), a = t < m.t0 ? 0 : t < m.t1 ? .35 + .65 * p : 1 - span(t, m.t1, m.t1 + .18);
      var now = moteAt(m, p), back = moteAt(m, out3(span(t - .07, m.t0, m.t1)));
      m.dot.setAttribute("cx", now[0]); m.dot.setAttribute("cy", now[1]); m.dot.setAttribute("opacity", a * (.75 + .25 * Math.sin(m.tw + t * 9)));
      m.trail.setAttribute("x1", back[0]); m.trail.setAttribute("y1", back[1]); m.trail.setAttribute("x2", now[0]); m.trail.setAttribute("y2", now[1]);
      m.trail.setAttribute("opacity", t < m.t1 ? a * .45 : 0);
    }
    // 2. the line of light grows from the centre as the motes reach it
    var bw = out3(span(t, .3, .92)), landed = span(t, 1.02, 1.2), lifted = io3(span(t, 1.2, 1.5));
    beam.setAttribute("transform", "translate(256 0) scale(" + Math.max(bw, .001) + " 1) translate(-256 0)");
    beam.setAttribute("opacity", (1 - .6 * landed + .6 * lifted) * Math.min(1, bw * 3));
    // 3. the ghost of the mark shows where it is going, then gives way
    ghost.setAttribute("opacity", .4 * span(t, 0, .25) * (1 - span(t, .95, 1.25)));
    // 4. the dome settles over the light (0.7 to 1.2 s), then lifts a hair: the light spills out
    var drop = out3(span(t, .68, 1.18)), y = -96 * (1 - drop) + 9 * (1 - lifted);
    dome.setAttribute("transform", "translate(0 " + y + ")"); dome.setAttribute("opacity", span(t, .68, .92));
    var lg = out3(span(t, .8, 1.2));
    legs.setAttribute("transform", "translate(0 " + 44 * (1 - lg) + ")"); legs.setAttribute("opacity", lg);
    var sp = out3(span(t, 1.22, 1.7));
    spill.setAttribute("opacity", sp * (.92 + .08 * Math.sin(t * 2.2)));
    spill.setAttribute("transform", "translate(256 320) scale(" + (.55 + .45 * sp) + ") translate(-256 -320)");
    // 5. the amber knob springs on (the one bouncy thing: it is the decision)
    var x = span(t, 1.42, 1.9), s = x >= 1 ? 1 : 1 - Math.exp(-5 * x) * Math.cos(9 * x);
    knob.setAttribute("transform", "translate(256 148) scale(" + Math.max(s, .001) + ") translate(-256 -148)");
    halo.setAttribute("opacity", span(t, 1.5, 1.9) * (.82 + .18 * Math.sin(t * 2.6)));
    // 6. one glint crosses the metal
    var g = span(t, 1.55, 2.05);
    glint.setAttribute("transform", "translate(" + (-150 + 470 * io3(g)) + " 0) skewX(-18)");
    glint.setAttribute("opacity", Math.sin(Math.PI * g));
    // 7. the name rises, a beat per letter
    for (var l = 0; l < letters.length; l++) {
      var w = out3(span(t, 1.62 + l * .06, 2.02 + l * .06));
      letters[l].style.opacity = w; letters[l].style.transform = "translateY(" + (1 - w) * .32 + "em)";
    }
    // hold: dust keeps drifting up through the light
    for (var d = 0; d < dust.length; d++) {
      var u = dust[d], f = (u.ph + t * u.sp) % 1;
      u.dot.setAttribute("cx", u.x + Math.sin(u.sw + t * 1.3) * 6); u.dot.setAttribute("cy", 318 - f * 170);
      u.dot.setAttribute("r", u.r); u.dot.setAttribute("opacity", sp * .7 * Math.sin(Math.PI * f));
    }
  }

  var last = 0;
  layout(); addEventListener("resize", function () { layout(); draw(last); });
  window.seek = function (t) { last = t; draw(t); };
  if (render) { draw(0); window.__ready = true; return; }

  var still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  // Inside the Android app the system splash has just played the mark: carry on from the knob.
  var offset = window.AlfredoNative ? 1.5 : 0, least = still ? .7 : 2.25 - offset, start = performance.now(), raf = 0, gone = false;
  function frame(now) { last = offset + (now - start) / 1000; draw(last); if (!gone) raf = requestAnimationFrame(frame); }
  if (still) draw(2.4); else raf = requestAnimationFrame(frame);
  function leave() {
    if (gone) return;
    S.classList.add("out");
    setTimeout(function () { gone = true; cancelAnimationFrame(raf); S.remove(); }, 520);
  }
  function ready() { setTimeout(leave, Math.max(0, least * 1000 - (performance.now() - start))); }
  if (document.readyState === "complete") ready(); else addEventListener("load", ready);
  setTimeout(leave, 5000);
})();
