/* The landing page's night sky: thousands of motes of light (the same light as Alfred's logo and launch
   splash) that flow from one shape to the next as you scroll. One shape per section, set by its data-form.
   Plain WebGL, no libraries. Also: words that rise into place, the scroll line and the demo conversation. */
(function () {
  "use strict";
  var doc = document.documentElement, calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  var rtl = doc.dir === "rtl";

  /* ---------- words rise, blocks arrive ---------- */
  [].forEach.call(document.querySelectorAll("[data-split]"), function (el) {
    var words = el.textContent.trim().split(/\s+/);
    el.textContent = "";
    el.setAttribute("aria-label", words.join(" "));
    words.forEach(function (w, i) {
      var outer = document.createElement("span"), inner = document.createElement("span");
      outer.className = "w"; outer.setAttribute("aria-hidden", "true");
      inner.textContent = w; inner.style.setProperty("--i", i);
      outer.appendChild(inner); el.appendChild(outer);
      if (i < words.length - 1) el.appendChild(document.createTextNode(" "));
    });
  });
  var seen = document.querySelectorAll("[data-split],.rv");
  if ("IntersectionObserver" in window && !calm) {
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } });
    }, { rootMargin: "0px 0px -10% 0px" });
    [].forEach.call(seen, function (el) { io.observe(el); });
  } else {
    [].forEach.call(seen, function (el) { el.classList.add("in"); });
  }

  /* ---------- the demo conversation ---------- */
  var demo = document.getElementById("demo");
  if (demo) {
    var steps = [].slice.call(demo.querySelectorAll("[data-step]")), started = false;
    var play = function () {
      if (started) return; started = true;
      steps.forEach(function (el, i) { calm ? el.classList.add("show") : setTimeout(function () { el.classList.add("show"); }, 300 + i * 1000); });
    };
    if ("IntersectionObserver" in window) {
      var dio = new IntersectionObserver(function (es) { if (es[0].isIntersecting) { play(); dio.disconnect(); } }, { threshold: .35 });
      dio.observe(demo);
    } else play();
    demo.addEventListener("click", function (e) {
      var b = e.target.closest("[data-answer]"); if (!b) return;
      var ask = b.closest(".ask"), out = document.getElementById(b.dataset.answer === "yes" ? "demo-yes" : "demo-no");
      ask.querySelectorAll("button").forEach(function (x) { x.disabled = true; });
      b.setAttribute("aria-pressed", "true"); out.hidden = false;
      requestAnimationFrame(function () { out.classList.add("show"); });
    });
  }

  /* ---------- header and scroll line ---------- */
  var top = document.querySelector(".top"), line = document.querySelector(".scroll-line");
  function onScroll() {
    var y = scrollY, max = doc.scrollHeight - innerHeight;
    if (top) top.classList.toggle("scrolled", y > 24);
    if (line) line.style.transform = "scaleX(" + (max > 0 ? y / max : 0) + ")";
  }
  addEventListener("scroll", onScroll, { passive: true }); onScroll();

  /* ---------- the sky ---------- */
  var cv = document.getElementById("sky");
  if (!cv) return;
  var gl = cv.getContext("webgl", { antialias: false, alpha: true, powerPreference: "high-performance" });
  if (!gl) { doc.classList.add("no-sky"); return; }

  var small = Math.min(innerWidth, innerHeight) < 700 || innerWidth < 860;
  var N = small ? 7000 : 16000, STARS = Math.floor(N * .16);
  var seed = 1912;
  function rnd() { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; }

  // Shapes are drawn on a 512 canvas in code colours (the red channel says which light: 1 cyan, 2 amber,
  // 3 silver, 5 white) and sampled into points.
  var TAG = { cyan: "rgb(40,0,0)", amber: "rgb(110,0,0)", silver: "rgb(180,0,0)", white: "rgb(240,0,0)" };
  function sample(draw) {
    var c = document.createElement("canvas"); c.width = c.height = 256;
    var x = c.getContext("2d", { willReadFrequently: true }); x.scale(.5, .5); x.lineCap = "round"; x.lineJoin = "round";
    draw(x);
    var d = x.getImageData(0, 0, 256, 256).data, pts = [];
    for (var y = 0; y < 256; y++) for (var i = 0; i < 256; i++) {
      var o = (y * 256 + i) * 4;
      if (d[o + 3] > 140) { var r = d[o]; pts.push(i * 2, y * 2, r < 75 ? 1 : r < 145 ? 2 : r < 210 ? 3 : 5); }
    }
    return pts;
  }
  function rr(x, X, Y, W, H, R) { x.beginPath(); x.moveTo(X + R, Y); x.arcTo(X + W, Y, X + W, Y + H, R); x.arcTo(X + W, Y + H, X, Y + H, R); x.arcTo(X, Y + H, X, Y, R); x.arcTo(X, Y, X + W, Y, R); x.closePath(); }
  var DOME = "M124 300A132 132 0 0 1 388 300L388 304Q388 310 382 310L332 310Q326 310 326 304L326 300A70 70 0 0 0 186 300L186 304Q186 310 180 310L130 310Q124 310 124 304Z";
  var LEGS = "M124 340h62v52a31 31 0 0 1-62 0zM326 340h62v52a31 31 0 0 1-62 0z";
  var shapes = [
    function mark(x) {               // Alfred's mark: the dome lifted off its plate, light in the gap, the amber knob
      x.fillStyle = TAG.silver; x.fill(new Path2D(DOME)); x.fill(new Path2D(LEGS));
      x.fillStyle = TAG.cyan; rr(x, 84, 312, 344, 24, 12); x.fill(); x.fillStyle = TAG.white; rr(x, 140, 320, 232, 8, 4); x.fill();
      x.fillStyle = TAG.amber; x.beginPath(); x.arc(256, 148, 27, 0, 7); x.fill();
    },
    function speech(x) {             // a conversation: your words, Alfred thinking
      x.strokeStyle = TAG.cyan; x.lineWidth = 16; rr(x, 56, 96, 330, 210, 64); x.stroke();
      x.beginPath(); x.moveTo(126, 300); x.lineTo(104, 360); x.lineTo(176, 306); x.stroke();
      x.fillStyle = TAG.white; [150, 221, 292].forEach(function (cx) { x.beginPath(); x.arc(cx, 201, 20, 0, 7); x.fill(); });
      x.strokeStyle = TAG.silver; x.lineWidth = 12; rr(x, 286, 330, 170, 96, 44); x.stroke();
      x.fillStyle = TAG.silver; rr(x, 322, 368, 98, 18, 9); x.fill();
    },
    function approve(x) {            // you stay in charge: the ring of light and the amber yes
      x.strokeStyle = TAG.cyan; x.lineWidth = 16; x.beginPath(); x.arc(256, 256, 176, 0, 7); x.stroke();
      x.strokeStyle = TAG.silver; x.lineWidth = 4; x.setLineDash([3, 16]); x.beginPath(); x.arc(256, 256, 222, 0, 7); x.stroke(); x.setLineDash([]);
      x.strokeStyle = TAG.amber; x.lineWidth = 38; x.beginPath(); x.moveTo(168, 262); x.lineTo(230, 324); x.lineTo(352, 192); x.stroke();
    },
    function devices(x) {            // every screen you own, joined by light
      x.strokeStyle = TAG.silver; x.lineWidth = 12; rr(x, 30, 178, 300, 196, 16); x.stroke();
      x.fillStyle = TAG.silver; x.beginPath(); x.moveTo(6, 392); x.lineTo(354, 392); x.lineTo(332, 418); x.lineTo(28, 418); x.closePath(); x.fill();
      x.fillStyle = TAG.cyan; [[66, 222, 150], [66, 256, 210], [66, 290, 120], [66, 324, 180]].forEach(function (r) { rr(x, r[0], r[1], r[2], 12, 6); x.fill(); });
      x.strokeStyle = TAG.silver; x.lineWidth = 10; rr(x, 388, 200, 104, 200, 20); x.stroke();
      x.fillStyle = TAG.cyan; rr(x, 408, 300, 54, 22, 11); x.fill(); rr(x, 424, 334, 52, 22, 11); x.fill();
      x.strokeStyle = TAG.white; x.lineWidth = 7; x.setLineDash([2, 13]); x.beginPath(); x.moveTo(250, 166); x.quadraticCurveTo(350, 40, 440, 186); x.stroke(); x.setLineDash([]);
      x.fillStyle = TAG.amber; x.beginPath(); x.arc(348, 104, 13, 0, 7); x.fill();
    }
  ];

  // Five formations, each a vec4 per point (x, y, z, light). The first STARS points stay a field of stars.
  var F = 5, data = [], stars = new Float32Array(STARS * 4), i, k;
  for (i = 0; i < STARS; i++) {
    var th = rnd() * 6.283, ph = Math.acos(2 * rnd() - 1), rad = 3 + rnd() * 5;
    stars[i * 4] = Math.sin(ph) * Math.cos(th) * rad * 1.6; stars[i * 4 + 1] = Math.cos(ph) * rad;
    stars[i * 4 + 2] = Math.sin(ph) * Math.sin(th) * rad - 2; stars[i * 4 + 3] = 4;
  }
  for (k = 0; k < F; k++) {
    var a = new Float32Array(N * 4);
    a.set(stars);
    if (k < 4) {
      var pts = sample(shapes[k]), n = pts.length / 3;
      for (i = STARS; i < N; i++) {
        var j = Math.floor(rnd() * n) * 3;
        a[i * 4] = (pts[j] + rnd() * 2 - 256) / 256 * 1.6;
        a[i * 4 + 1] = -(pts[j + 1] + rnd() * 2 - (k === 0 ? 272 : 256)) / 256 * 1.6;
        a[i * 4 + 2] = (rnd() - .5) * .16;
        a[i * 4 + 3] = pts[j + 2];
      }
    } else {                         // a slow galaxy for the prices and questions
      for (i = STARS; i < N; i++) {
        var r = Math.pow(rnd(), .62) * 2.5, arm = Math.floor(rnd() * 3), ang = arm * 2.094 + r * 2.1 + (rnd() - .5) * .55 / (r + .35);
        var gx = Math.cos(ang) * r, gz = Math.sin(ang) * r, gy = (rnd() - .5) * .22 * (1.3 - r / 2.5);
        a[i * 4] = gx; a[i * 4 + 1] = gy * .5 + gz * .42; a[i * 4 + 2] = gz * .9 - gy;
        a[i * 4 + 3] = r < .45 ? 5 : rnd() < .78 ? 1 : 3;
      }
    }
    data.push(a);
  }
  var seeds = new Float32Array(N * 4);
  for (i = 0; i < N * 4; i++) seeds[i] = rnd();

  var VS = [
    "attribute vec4 a0,a1,a2,a3,a4,aR;",
    "uniform float uA[5],uB[5];uniform float uF,uT,uPR,uDim,uSwirl;uniform vec2 uRes,uRot;uniform vec3 uCam;",
    "varying vec3 vC;varying float vA;",
    "vec3 tint(float g){return g<1.5?vec3(.31,.85,1.):g<2.5?vec3(1.,.74,.16):g<3.5?vec3(.78,.88,1.):g<4.5?vec3(.62,.72,.95):vec3(.92,.98,1.);}",
    "void main(){",
    " vec4 A=a0*uA[0]+a1*uA[1]+a2*uA[2]+a3*uA[3]+a4*uA[4];",
    " vec4 B=a0*uB[0]+a1*uB[1]+a2*uB[2]+a3*uB[3]+a4*uB[4];",
    " float star=step(3.5,A.w)*step(A.w,4.5);",
    " float f=clamp((uF-aR.x*.42)/.58,0.,1.);f=f*f*(3.-2.*f);",
    " vec3 p=mix(A.xyz,B.xyz,f);",
    " float sw=sin(f*3.14159)*uSwirl*(1.-star);",
    " float an=sw*(aR.y-.5)*3.;float c=cos(an),s=sin(an);p.xz=vec2(c*p.x-s*p.z,s*p.x+c*p.z);",
    " p+=sw*vec3(sin(aR.z*40.+uT*1.3),cos(aR.w*40.+uT),sin(aR.y*30.+uT*.7))*.45;",
    " p+=.018*vec3(sin(uT*.7+aR.z*20.),cos(uT*.6+aR.w*20.),sin(uT*.5+aR.y*9.));",
    " c=cos(uRot.x);s=sin(uRot.x);p.xz=vec2(c*p.x-s*p.z,s*p.x+c*p.z);",
    " c=cos(uRot.y);s=sin(uRot.y);p.yz=vec2(c*p.y-s*p.z,s*p.y+c*p.z);",
    " if(star<.5){p.xy=p.xy*uCam.z+uCam.xy;p.z*=uCam.z;}",
    " float z=4.4-p.z;if(z<.2){gl_Position=vec4(9.);return;}",
    " vec2 q=p.xy/z*3.4;q.x*=uRes.y/uRes.x;gl_Position=vec4(q,0.,1.);",
    " float tw=.7+.3*sin(uT*(1.5+aR.y*2.)+aR.w*60.);",
    " gl_PointSize=(1.7+aR.z*2.8)*uPR*(4.4/z)*clamp(uRes.y/uPR/900.,.7,1.3)*(star>.5?.8:(.85+.4*uCam.z));",
    " vC=mix(tint(A.w),tint(B.w),f);vA=tw*(star>.5?.7:uDim*(.75+.45*aR.w));",
    "}"].join("\n");
  var FS = "precision mediump float;varying vec3 vC;varying float vA;void main(){vec2 d=gl_PointCoord-.5;float r=dot(d,d)*4.;float a=exp(-r*3.2)*(1.-r);if(a<=0.)discard;gl_FragColor=vec4(vC*a*vA,a*vA);}";
  function sh(type, src) { var s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); return s; }
  var prog = gl.createProgram();
  try { gl.attachShader(prog, sh(gl.VERTEX_SHADER, VS)); gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, FS)); }
  catch (e) { doc.classList.add("no-sky"); return; }
  gl.linkProgram(prog); gl.useProgram(prog);
  function attr(name, arr) {
    var b = gl.createBuffer(), loc = gl.getAttribLocation(prog, name);
    gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, arr, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 4, gl.FLOAT, false, 0, 0);
  }
  for (k = 0; k < F; k++) attr("a" + k, data[k]);
  attr("aR", seeds);
  var U = {}; ["uA", "uB", "uF", "uT", "uPR", "uDim", "uSwirl", "uRes", "uRot", "uCam"].forEach(function (n) { U[n] = gl.getUniformLocation(prog, n); });
  gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE); gl.disable(gl.DEPTH_TEST);

  // Where each section puts its shape: data-form, and on wide screens data-x (toward the copy's far side),
  // data-y, data-s (size) and data-dim (how bright).
  var scenes = [].slice.call(document.querySelectorAll("[data-form]"));
  function cfg(el) {
    var d = el.dataset, x = parseFloat(d.x || 0), y = parseFloat(d.y || 0), s = parseFloat(d.s || 1), dim = parseFloat(d.dim || 1);
    if (small) { x = 0; y = parseFloat(d.my || .55); s *= .62; dim = parseFloat(d.mdim || .42); }
    return { form: +d.form, x: rtl ? -x : x, y: y, s: s, dim: dim };
  }
  var conf = scenes.map(cfg), anchors = [];
  function measure() {
    anchors = scenes.map(function (el) { return el.getBoundingClientRect().top + scrollY - innerHeight * .25; });
  }
  function progress() {
    var y = scrollY;
    if (!anchors.length || y <= anchors[0]) return 0;
    for (var i = 0; i < anchors.length - 1; i++) {
      if (y < anchors[i + 1]) return i + (y - anchors[i]) / (anchors[i + 1] - anchors[i]);
    }
    return anchors.length - 1;
  }
  var W = 0, H = 0, PR = 1;
  function resize() {
    PR = Math.min(devicePixelRatio || 1, small ? 1.5 : 2);
    W = Math.floor(innerWidth * PR); H = Math.floor(innerHeight * PR);
    cv.width = W; cv.height = H; gl.viewport(0, 0, W, H); measure();
  }
  resize(); addEventListener("resize", resize);
  addEventListener("load", measure);

  var mx = 0, my = 0, rx = 0, ry = 0, pCur = progress(), t0 = performance.now(), last = t0, running = true, raf = 0;
  addEventListener("pointermove", function (e) { mx = e.clientX / innerWidth - .5; my = e.clientY / innerHeight - .5; }, { passive: true });
  var oneHot = function (f) { var v = [0, 0, 0, 0, 0]; v[f] = 1; return v; };
  function ease(x) { return x * x * (3 - 2 * x); }
  function frame(now) {
    var dt = Math.min(.05, (now - last) / 1000); last = now;
    var t = calm ? 0 : (now - t0) / 1000;
    var target = progress();
    pCur = calm ? target : pCur + (target - pCur) * Math.min(1, dt * 4.5);
    var i0 = Math.min(Math.floor(pCur), conf.length - 1), i1 = Math.min(i0 + 1, conf.length - 1), f = pCur - i0;
    var A = conf[i0], B = conf[i1], e = ease(Math.min(1, Math.max(0, f)));
    gl.uniform1fv(U.uA, oneHot(A.form)); gl.uniform1fv(U.uB, oneHot(B.form));
    gl.uniform1f(U.uF, A.form === B.form ? 0 : f);
    gl.uniform1f(U.uSwirl, calm ? 0 : 1);
    gl.uniform1f(U.uT, t); gl.uniform1f(U.uPR, PR);
    gl.uniform1f(U.uDim, A.dim + (B.dim - A.dim) * e);
    gl.uniform2f(U.uRes, W, H);
    gl.uniform3f(U.uCam, A.x + (B.x - A.x) * e, A.y + (B.y - A.y) * e, A.s + (B.s - A.s) * e);
    rx += ((calm ? 0 : mx * .5 + Math.sin(t * .23) * .16) - rx) * Math.min(1, dt * 3);
    ry += ((calm ? 0 : my * .3 + Math.sin(t * .17) * .06) - ry) * Math.min(1, dt * 3);
    gl.uniform2f(U.uRot, rx, ry);
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    gl.drawArrays(gl.POINTS, 0, N);
    raf = running && !calm ? requestAnimationFrame(frame) : 0;
  }
  document.addEventListener("visibilitychange", function () {
    running = !document.hidden;
    if (running && !raf && !calm) { last = performance.now(); raf = requestAnimationFrame(frame); }
  });
  if (calm) addEventListener("scroll", function () { requestAnimationFrame(frame); }, { passive: true });
  raf = requestAnimationFrame(frame);
  doc.classList.add("sky-on");
})();
