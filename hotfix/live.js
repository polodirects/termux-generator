/* The edited preview drawn on the phone's graphics chip: zoom, punch-in, B&W, color tints, bulge, mini frame, shrinks,
   fade, captions and one-word captions, with the render's numbers (review/live.py). draw() is false when it can't. */
(function(){
"use strict";
var VS = "attribute vec2 a; varying vec2 p; void main(){ p = vec2((a.x + 1.0) / 2.0, (1.0 - a.y) / 2.0); gl_Position = vec4(a, 0.0, 1.0); }";
var FS = "precision highp float; varying vec2 p; uniform sampler2D video, under, over;" +
  "uniform vec2 size, aim, bc; uniform float zoom, sc, bright, fade, gray, br, bm; uniform vec3 r0, r1, r2;" +
  "void main(){ vec2 q = (p - 0.5) / sc + 0.5; float inside = step(0.0, q.x) * step(q.x, 1.0) * step(0.0, q.y) * step(q.y, 1.0);" +
  " if(br > 0.0){ vec2 d = q * size - bc; float r = length(d); if(r < br){ float k = 1.0 - (r / br) * (r / br); q = (bc + d / (1.0 + (bm - 1.0) * k * k)) / size; } }" +
  " vec3 c = texture2D(video, aim + (q - aim) / zoom).rgb; vec4 u = texture2D(under, q); c = mix(c, u.rgb, u.a);" +
  " if(gray > 0.5) c = vec3(dot(c, vec3(0.299, 0.587, 0.114)));" +
  " c = clamp(vec3(dot(r0, c), dot(r1, c), dot(r2, c)), 0.0, 1.0) * bright * inside;" +
  " vec4 o = texture2D(over, p); c = mix(c, o.rgb, o.a); gl_FragColor = vec4(c * fade, 1.0); }";
var L = null, fonts = {}, losses = 0, bad = "", seen = 0, blanks = 0, gaps = [], costs = [], last = 0, played = 0;
function wanted(){ try{ return localStorage.getItem("pd-live") !== "off"; }catch(e){ return true; } }
function hide(){ if(L && L.cv) L.cv.style.display = "none"; }
/* it can't draw, or draws too slowly: the simple preview takes over and the editor says so once ("fail" or "slow") */
function fail(why){
  if(bad) return false;
  bad = why; hide();
  setTimeout(function(){ if(window.PELive.changed) window.PELive.changed(why); }, 0);
  return false;
}
function ready(){ if(bad) return false; if(L === null){ try{ L = setup() || false; }catch(e){ L = false; } } if(!L) fail("fail"); return !!L; }
function reset(){ if(L && L.cv && L.cv.parentNode) L.cv.parentNode.removeChild(L.cv); L = null; bad = ""; losses = seen = blanks = played = last = 0; gaps = []; costs = []; }
function middle(a){ return a.slice().sort(function(x, y){ return x - y; })[a.length >> 1]; }
/* under about 15 pictures a second while playing, or a very slow single picture, is too slow */
function pace(v, cost){
  var now = performance.now();
  costs.push(cost); if(costs.length > 12) costs.shift();
  if(costs.length === 12 && middle(costs) > 120) return fail("slow");
  if(v.paused || v.seeking){ last = 0; return true; }
  if(last && ++played > 15) gaps.push(now - last);
  last = now;
  if(gaps.length >= 40){ var slow = middle(gaps) > 66 || middle(costs) > 50; gaps = []; if(slow) return fail("slow"); }
  return true;
}
/* some phones give an all-black picture without any error: look at the first few against the video itself */
function blank(v){
  var gl = L.gl, c = document.createElement("canvas"), g = c.getContext("2d"), px = new Uint8Array(4), lit = 0, sum = 0, i, j;
  c.width = c.height = 16; g.drawImage(v, 0, 0, 16, 16); var d = g.getImageData(0, 0, 16, 16).data;
  for(i = 0; i < d.length; i += 4) sum += d[i] + d[i + 1] + d[i + 2];
  if(sum / 768 < 25) return false;                        /* a dark moment tells nothing */
  for(i = 1; i < 5; i++) for(j = 1; j < 5; j++){ gl.readPixels(Math.floor(L.cv.width * i / 5), Math.floor(L.cv.height * j / 5), 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px); if(px[0] + px[1] + px[2] > 9) lit++; }
  if(lit){ seen++; return false; }
  return true;
}
function setup(){
  var cv = document.createElement("canvas"); cv.id = "elive"; cv.style.cssText = "position: absolute; pointer-events: none;";
  var gl = cv.getContext("webgl", {preserveDrawingBuffer: true, antialias: false});
  if(!gl) return null;
  var prog = gl.createProgram();
  [[gl.VERTEX_SHADER, VS], [gl.FRAGMENT_SHADER, FS]].forEach(function(s){ var sh = gl.createShader(s[0]); gl.shaderSource(sh, s[1]); gl.compileShader(sh); gl.attachShader(prog, sh); });
  gl.linkProgram(prog);
  if(!gl.getProgramParameter(prog, gl.LINK_STATUS)) return null;
  gl.useProgram(prog);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1, 1,-1, -1,1, 1,1]), gl.STATIC_DRAW);
  var a = gl.getAttribLocation(prog, "a"); gl.enableVertexAttribArray(a); gl.vertexAttribPointer(a, 2, gl.FLOAT, false, 0, 0);
  var tex = ["video", "under", "over"].map(function(name, i){
    var t = gl.createTexture(); gl.activeTexture(gl.TEXTURE0 + i); gl.bindTexture(gl.TEXTURE_2D, t);
    [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T].forEach(function(k){ gl.texParameteri(gl.TEXTURE_2D, k, gl.CLAMP_TO_EDGE); });
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.uniform1i(gl.getUniformLocation(prog, name), i); return t;
  });
  var u = {}; ["size","aim","bc","zoom","sc","bright","fade","gray","br","bm","r0","r1","r2"].forEach(function(n){ u[n] = gl.getUniformLocation(prog, n); });
  return {cv: cv, gl: gl, prog: prog, tex: tex, u: u, under: document.createElement("canvas"), over: document.createElement("canvas"), keys: {}};
}
function font(E, video, role){
  var id = E.live.fonts[role]; if(!id) return "sans-serif";
  var name = "pe-" + id;
  if(!fonts[name] && window.FontFace){
    var f = new FontFace(name, "url(/pfont/" + encodeURIComponent(video) + "/" + role + "?" + id + ")", {weight: "100 900"});
    fonts[name] = "wait";
    f.load().then(function(x){ document.fonts.add(x); fonts[name] = "ok"; if(L) L.keys = {}; if(window.PELive.redraw) window.PELive.redraw(); }, function(){ fonts[name] = "no"; });
  }
  return "'" + name + "', sans-serif";
}
function words(g, lines, look, family, size, y, W, k, step){
  g.font = (look.weight ? "700 " : "") + size * k + "px " + family; g.textAlign = "center"; g.textBaseline = "middle"; g.lineJoin = "round";
  lines.forEach(function(line, i){
    var at = (y + (i - (lines.length - 1) / 2) * step) * k;
    if(look.stroke){ g.lineWidth = look.stroke * 2 * k; g.strokeStyle = look.edge; g.strokeText(line, W / 2, at); }
    g.fillStyle = look.color; g.fillText(line, W / 2, at);
  });
}
function layer(i, canvas, key, paint){
  var gl = L.gl, full = key + "|" + canvas.width + "x" + canvas.height;
  gl.activeTexture(gl.TEXTURE0 + i); gl.bindTexture(gl.TEXTURE_2D, L.tex[i]);
  if(L.keys[i] === full) return;
  var g = canvas.getContext("2d"); g.clearRect(0, 0, canvas.width, canvas.height); paint(g);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, canvas); L.keys[i] = full;
}
function clamp(x){ return Math.max(0, Math.min(1, x)); }
function smooth(x){ return x * x * (3 - 2 * x); }
function draw(v, box, E, t, video){
  if(!wanted() || bad){ hide(); return false; }
  try{
    if(L && L.gl.isContextLost()){                           /* the graphics chip let go: one new try */
      if(L.cv.parentNode) L.cv.parentNode.removeChild(L.cv);
      L = null; if(++losses > 1) return fail("fail");
    }
    if(!ready()) return false;
    var D = E && E.live;
    if(!D){ hide(); return false; }
    if(!v.videoWidth || v.readyState < 2){                   /* between two frames while seeking: keep the last picture */
      if(L.cv.parentNode === box && L.cv.style.display !== "none") return true;
      hide(); return false;
    }
    var began = performance.now();
    if(!paint(v, box, D, E, t, video)){ hide(); return fail("fail"); }
    if(seen < 3 && L.plain){ if(blank(v) && ++blanks > 2) return fail("fail"); }
    return pace(v, performance.now() - began);
  }catch(e){ if(window.console) console.warn("live effects:", e); return fail("fail"); }
}
function paint(v, box, D, E, t, video){
  if(L.cv.parentNode !== box) box.insertBefore(L.cv, v.nextSibling);
  var bw = box.clientWidth, bh = box.clientHeight, fit = Math.min(bw / v.videoWidth, bh / v.videoHeight), cw = v.videoWidth * fit, ch = v.videoHeight * fit;
  var px = Math.min(720, Math.round(cw * (window.devicePixelRatio || 1))), py = Math.round(px * ch / cw), gl = L.gl, u = L.u;
  L.cv.style.display = ""; L.cv.style.left = (bw - cw) / 2 + "px"; L.cv.style.top = (bh - ch) / 2 + "px"; L.cv.style.width = cw + "px"; L.cv.style.height = ch + "px";
  if(L.cv.width !== px || L.cv.height !== py){ L.cv.width = L.under.width = L.over.width = px; L.cv.height = L.under.height = L.over.height = py; L.keys = {}; }
  var now = D.items.filter(function(x){ return t >= x.a && t < x.b; }), of = function(k){ return now.filter(function(x){ return x.k === k; }); };
  var zoom = 1, aim = [0.5, 0.5], sc = 1, bright = 1, fade = 1, m = [1,0,0, 0,1,0, 0,0,1], bulge = null;
  of("punch").forEach(function(x){ zoom = x.z; aim = [x.ax, x.ay]; });
  of("zoom").forEach(function(x){
    var p1 = clamp((t - x.a) / x.ramp), p2 = x.out > 0 ? clamp((t - (x.b - x.out)) / x.out) : 0;
    var e = x.smooth ? smooth(p1) - smooth(p2) : 1 - (1 - p1) * (1 - p1) - smooth(p2);
    zoom *= 1 + x.amp * e; aim = [x.ax, x.ay];
  });
  of("tint").forEach(function(x){ m = x.m; });
  of("bulge").forEach(function(x){ bulge = x; });
  of("mini").forEach(function(x){ if(t < x.s){ bright = 0; } else { sc *= x.start + (1 - x.start) * (t - x.s) / (x.b - x.s); bright *= Math.min(1, x.bright + x.rate * (t - x.s)); } });
  D.items.forEach(function(x){
    if(x.k === "shrink" && t >= x.a){
      var k = clamp((t - x.a) / (x.b - x.a));
      if(x.steps) sc *= x.steps[Math.min(x.steps.length - 1, Math.floor(k * x.steps.length + 1e-6))];
      else { sc *= 1 - (1 - x.scale) * k; bright *= 1 - x.darken * k; }
    }
    if(x.k === "fade" && t >= x.a) fade = Math.max(0, 1 - (t - x.a) / (x.b - x.a));
  });
  var caps = capsAt(E, t), boxes = of("reaction"), said = of("word"), k = px / D.w;
  var capFont = font(E, video, "captions"), oneFont = font(E, video, "one_word");
  var moving = caps.concat(of("text")).map(function(x){ return (x.parts || []).map(function(p){ return t >= p.at && t < p.to ? Math.round(popped(p, x.look || {}, t) * 50) + (x.look && x.look.anim === "fade" ? Math.min(10, Math.round((t - p.at) * 66)) : 0) : 0; }); });
  var cards = of("namecard");
  layer(1, L.under, JSON.stringify([caps, of("text"), boxes.length && boxes[0].a, capFont, fonts, moving, cards.map(function(x){ var p = cardAt(x, t); return [x.text, x.size, Math.round(p[0] * 1000), Math.round(p[1] * 1000), Math.round(p[2] * 20)]; })]), function(g){
    boxes.forEach(function(b){
      g.fillStyle = "rgba(30,32,36,0.88)"; g.fillRect(b.x * px, b.y * py, b.w * px, b.h * py);
      g.fillStyle = "#C9CBD0"; g.font = "600 " + 34 * k + "px sans-serif"; g.textAlign = "center"; g.fillText("Reaction", (b.x + b.w / 2) * px, (b.y + b.h / 2) * py);
    });
    written(g, of("text"), caps, D, capFont, px, py, k, t);
    cards.forEach(function(x){ drawCard(g, x, t, D, px, py, k); });
  });
  layer(2, L.over, JSON.stringify([said.map(function(x){ return x.text; }), oneFont, fonts]), function(g){
    said.forEach(function(x){ words(g, [x.text], D.word, oneFont, D.word.size, D.word.y * D.h, px, k, D.word.size); });
  });
  gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, L.tex[0]);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, v);
  gl.viewport(0, 0, px, py);
  gl.uniform2f(u.size, D.w, D.h); gl.uniform2f(u.aim, aim[0], aim[1]); gl.uniform1f(u.zoom, zoom); gl.uniform1f(u.sc, sc);
  gl.uniform1f(u.bright, bright); gl.uniform1f(u.fade, fade); gl.uniform1f(u.gray, of("gray").length ? 1 : 0);
  gl.uniform1f(u.br, bulge ? bulge.R : 0); gl.uniform1f(u.bm, bulge ? bulge.M : 1); gl.uniform2f(u.bc, bulge ? bulge.cx : 0, bulge ? bulge.cy : 0);
  gl.uniform3f(u.r0, m[0], m[1], m[2]); gl.uniform3f(u.r1, m[3], m[4], m[5]); gl.uniform3f(u.r2, m[6], m[7], m[8]);
  gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  of("custom").forEach(function(x){ custom(x, t, D, px, py); });
  L.plain = fade === 1 && bright === 1 && sc === 1;
  return !gl.isContextLost();
}
/* a name card: where it is at time t (a moving one follows its path) and how much of it shows (fades in and out) */
function cardAt(x, t){
  var s = t - x.a, cx = x.cx, cy = x.cy, p = x.path;
  if(p && p.length){
    cx = p[p.length - 1][1]; cy = p[p.length - 1][2];
    if(s <= p[0][0]){ cx = p[0][1]; cy = p[0][2]; }
    else for(var i = 1; i < p.length; i++) if(s <= p[i][0]){ var u = (s - p[i - 1][0]) / Math.max(1e-6, p[i][0] - p[i - 1][0]); cx = p[i - 1][1] + (p[i][1] - p[i - 1][1]) * u; cy = p[i - 1][2] + (p[i][2] - p[i - 1][2]) * u; break; }
  }
  var a = Math.min(1, s / 0.25, Math.max(0, (x.b - t) / 0.25));
  return [cx, cy, 1 - Math.pow(1 - Math.max(0, a), 3)];
}
function drawCard(g, x, t, D, px, py, k){
  var p = cardAt(x, t), e = p[2]; if(e <= 0 || !x.text) return;
  var size = 0.034 * D.h * (x.size || 1) * k, padx = size * 0.55, pady = size * 0.38, bar = size * 0.14;
  g.font = "700 " + size + "px sans-serif"; g.textAlign = "left"; g.textBaseline = "alphabetic";
  var tw = g.measureText(x.text).width;
  while(tw + 2 * padx + bar > 0.8 * px && size > 10){ size -= 3; padx = size * 0.55; pady = size * 0.38; bar = size * 0.14; g.font = "700 " + size + "px sans-serif"; tw = g.measureText(x.text).width; }
  var w = tw + 2 * padx + bar, h = size * 1.2 + 2 * pady, r = h / 3;
  var cx = Math.min(Math.max(p[0] * px - w / 2, 8 * k), px - w - 8 * k), cy = Math.min(Math.max(p[1] * py - h / 2 + (1 - e) * size * 0.4, 8 * k), py - h - 8 * k);
  g.save(); g.globalAlpha = e;
  g.fillStyle = "rgba(8,9,10,0.84)"; g.beginPath(); if(g.roundRect) g.roundRect(cx, cy, w, h, r); else g.rect(cx, cy, w, h); g.fill();
  g.save(); g.beginPath(); g.rect(cx, cy, bar, h); g.clip();            /* the green bar is the left edge of the same rounded shape */
  g.fillStyle = "#2FB58A"; g.beginPath(); if(g.roundRect) g.roundRect(cx, cy, w, h, r); else g.rect(cx, cy, w, h); g.fill(); g.restore();
  g.fillStyle = x.color || "#F2F3F5"; g.fillText(x.text, cx + bar + padx, cy + pady + size * 0.95);
  g.restore();
}
function capsAt(E, t){ return E.captions.filter(function(c){ return t >= c.start && t < c.end; }); }
var NO_LIVE = {w: 1080, h: 1920, items: [], fonts: {}, captions: {size: 81, y: 0.5, stroke: 3, color: "#FFFFFF", edge: "#000000"}};
/* lines wider than the picture are broken again, by the same rule as the export (captions.py fit) */
function broken(g, lines, size, weight, family, D, k){
  g.font = weight + size * (D.captions.real || 1) * k + "px " + family; var room = D.w * 0.92 * k;
  if(lines.every(function(x){ return g.measureText(x).width <= room; })) return lines;
  var out = [""];
  lines.join(" ").split(/\s+/).filter(Boolean).forEach(function(w){
    var longer = (out[out.length - 1] + " " + w).trim();
    if(out[out.length - 1] && g.measureText(longer).width > room) out.push(w); else out[out.length - 1] = longer;
  });
  return out;
}
/* the texts and captions of one moment: the live and the simple preview both draw them here */
function written(g, texts, caps, D, family, px, py, k, t){
  texts.concat(caps).forEach(function(x){ if(x.parts) stack(g, x, D, family, px, k, t); });
  texts = texts.filter(function(x){ return !x.parts; }); caps = caps.filter(function(x){ return !x.parts; });
  texts.forEach(function(x){ var size = x.em || D.captions.size; styled(g, broken(g, x.lines, size, "700 ", family, D, k), x.look, size, D, family, px, py, k); });
  caps.forEach(function(cap){
    var size = cap.em || D.captions.size * (cap.scale || 1), c = D.captions, lines = broken(g, cap.lines, size, "700 ", family, D, k);
    if(cap.look) styled(g, lines, cap.look, size, D, family, px, py, k, cap.color);
    else words(g, lines, {weight: "700", stroke: c.stroke, edge: c.edge, color: cap.color || c.color}, family, size * (c.real || 1), c.y * D.h, px, k, size * 1.2);
  });
}
/* a font of their own, loaded the first time a text asks for it */
function own(name, usual){
  var D = {id: "pe-own-" + name.replace(/[^A-Za-z0-9]/g, "-")};
  if(!fonts[D.id] && window.FontFace){
    var f = new FontFace(D.id, "url(/ufont/" + encodeURIComponent(name) + ")", {weight: "100 900"});
    fonts[D.id] = "wait";
    f.load().then(function(x){ document.fonts.add(x); fonts[D.id] = "ok"; if(L) L.keys = {}; if(window.PELive.redraw) window.PELive.redraw(); }, function(){ fonts[D.id] = "no"; });
  }
  return "'" + D.id + "', " + usual;
}
/* how big a stacked word is, t seconds into the video (the export's pop) */
function popped(p, l, t){
  var s = t - p.at;
  if(l.anim !== "pop" || s >= 0.18) return 1;
  return s < 0.11 ? 0.55 + 0.53 * Math.max(0, s) / 0.11 : 1.08 - 0.08 * (s - 0.11) / 0.07;
}
function stack(g, x, D, usual, px, k, t){
  var l = x.look || {}, s = Math.min(D.w, D.h) / 1080, family = l.font && (D.userfonts || []).indexOf(l.font) >= 0 ? own(l.font, usual) : usual;
  x.parts.forEach(function(p){
    if(t < p.at || t >= p.to) return;
    var z = popped(p, l, t), mid = p.y - p.em * 0.35;
    g.save(); g.translate(p.x * k, mid * k); g.scale(z, z); g.translate(-p.x * k, -mid * k);
    g.globalAlpha = (l.opacity === undefined ? 1 : l.opacity) * (l.anim === "fade" ? Math.min(1, (t - p.at) / 0.15) : 1);
    g.font = (family === usual ? "700 " : "") + p.em * k + "px " + family; g.textAlign = "center"; g.textBaseline = "alphabetic"; g.lineJoin = "round";
    if("letterSpacing" in g) g.letterSpacing = (l.tracking || 0) * p.em * k + "px";
    if(l.shadow){ g.shadowColor = "rgba(0,0,0,0.8)"; g.shadowOffsetX = g.shadowOffsetY = l.shadow * s * k; }
    if(l.outline){ g.lineWidth = l.outline * s * 2 * k; g.strokeStyle = l.outline_color || D.captions.edge; g.strokeText(p.text, p.x * k, p.y * k); }
    g.fillStyle = p.color; g.fillText(p.text, p.x * k, p.y * k);
    g.restore();
  });
}
/* where the picture sits inside the preview box */
function frameIn(v, box){
  var bw = box.clientWidth, bh = box.clientHeight, vw = v.videoWidth || bw, vh = v.videoHeight || bh, fit = Math.min(bw / vw, bh / vh), w = vw * fit, h = vh * fit;
  return {x: (bw - w) / 2, y: (bh - h) / 2, w: w, h: h};
}
function sheet(box, id, f){
  var c = document.getElementById(id), r = window.devicePixelRatio || 1;
  if(!c || c.parentNode !== box){ if(c) c.parentNode.removeChild(c); c = document.createElement("canvas"); c.id = id; c.style.cssText = "position: absolute; pointer-events: none; z-index: 1;"; box.appendChild(c); }
  var w = Math.max(1, Math.round(f.w * r)), h = Math.max(1, Math.round(f.h * r));
  if(c.width !== w || c.height !== h){ c.width = w; c.height = h; } else c.getContext("2d").clearRect(0, 0, w, h);
  c.style.left = f.x + "px"; c.style.top = f.y + "px"; c.style.width = f.w + "px"; c.style.height = f.h + "px"; c.style.display = "";
  return c;
}
/* the simple preview's captions and styled texts (also when the live drawing can't run) */
function simple(v, box, E, t, video){
  var D = E.live || NO_LIVE, c = sheet(box, "ecap", frameIn(v, box));
  var texts = D.items.filter(function(x){ return x.k === "text" && t >= x.a && t < x.b; });
  written(c.getContext("2d"), texts, capsAt(E, t), D, font({live: D}, video, "captions"), c.width, c.height, c.width / D.w, t);
  D.items.filter(function(x){ return x.k === "namecard" && t >= x.a && t < x.b; }).forEach(function(x){ drawCard(c.getContext("2d"), x, t, D, c.width, c.height, c.width / D.w); });
}
/* a box around the picked caption */
function outline(v, box, E, t, video, cap){
  var D = E.live || NO_LIVE, c = sheet(box, "ecapbox", frameIn(v, box)), g = c.getContext("2d"), k = c.width / D.w, l = cap.look || {};
  c.style.zIndex = 3;
  if(cap.parts){                                              /* stacked words: one box round the ones showing */
    var on = cap.parts.filter(function(p){ return t >= p.at && t < p.to; }); if(!on.length) return;
    var x0 = Math.min.apply(null, on.map(function(p){ return p.x - p.em * p.text.length * 0.3; })), x1 = Math.max.apply(null, on.map(function(p){ return p.x + p.em * p.text.length * 0.3; }));
    var y0 = Math.min.apply(null, on.map(function(p){ return p.y - p.em * 0.8; })), y1 = Math.max.apply(null, on.map(function(p){ return p.y + p.em * 0.25; }));
    g.lineWidth = 3; g.setLineDash([10, 5]); g.strokeStyle = "#2FF5B0"; g.strokeRect(Math.max(1, x0 * k), Math.max(1, y0 * k), (x1 - x0) * k, (y1 - y0) * k); g.setLineDash([]); return;
  }
  var at = typeof l.pos === "string" ? {top:[0.5,0.15], center:[0.5,0.5], bottom:[0.5,0.82]}[l.pos] : l.pos || [0.5, null];
  var size = cap.em || D.captions.size, family = font({live: D}, video, "captions"), lines = broken(g, cap.lines, size, "700 ", family, D, k), y = (at[1] === null ? D.captions.y : at[1]) * D.h * k, tall = lines.length * size * 1.2 * k;
  g.font = "700 " + size * (D.captions.real || 1) * k + "px " + family;
  var wide = Math.max.apply(null, lines.map(function(x){ return g.measureText(x).width; })), pad = 8 * (window.devicePixelRatio || 1);
  var x = Math.max(1, at[0] * c.width - wide / 2 - pad), top = Math.max(1, y - tall / 2 - pad / 2), w = Math.min(c.width - x - 1, wide + 2 * pad), h = Math.min(c.height - top - 1, tall + pad);
  g.lineWidth = Math.max(2, pad / 3); g.strokeStyle = "#000000"; g.strokeRect(x, top, w, h);
  g.setLineDash([pad, pad / 2]); g.strokeStyle = "#2FF5B0"; g.strokeRect(x, top, w, h); g.setLineDash([]);
}
/* a caption or text with its own look */
function styled(g, lines, l, size, D, family, px, py, k, color){
  var at = typeof l.pos === "string" ? {top:[0.5,0.15], center:[0.5,0.5], bottom:[0.5,0.82]}[l.pos] : l.pos || [0.5, null];
  var y = (at[1] === null ? D.captions.y : at[1]) * D.h, s = Math.min(D.w, D.h) / 1080;
  var look = {weight: l.bold === false ? "400" : l.bold ? "900" : "700", stroke: l.outline === undefined ? D.captions.stroke : l.outline * s, edge: l.outline_color || D.captions.edge, color: l.color || color || D.captions.color};
  var off = document.createElement("canvas"); off.width = g.canvas.width; off.height = g.canvas.height; var o = off.getContext("2d");
  if(l.shadow){ o.shadowColor = "rgba(0,0,0,0.8)"; o.shadowOffsetX = o.shadowOffsetY = l.shadow * s * k; }
  if(l.bold && "letterSpacing" in o) o.letterSpacing = k + "px";
  words(o, lines, {weight: look.weight, stroke: look.stroke, edge: look.edge, color: look.color}, family, size * (D.captions.real || 1), y, px, k, size * 1.2);
  g.save(); g.globalAlpha = l.opacity === undefined ? 1 : l.opacity; g.drawImage(off, (at[0] - 0.5) * px, 0); g.restore();
}
/* the effects the editor made: each one's own shader, drawn over the picture */
function custom(x, t, D, px, py){
  var gl = L.gl; L.fx = L.fx || {};
  var key = x.id + "|" + x.glsl + "|" + Object.keys(x.p).join(",");
  if(L.fx[key] === undefined){
    var head = "precision highp float; varying vec2 p; uniform sampler2D video; uniform vec2 size; uniform float pe_t, pe_d;" +
      Object.keys(x.p).map(function(n){ return " uniform " + (x.p[n].length ? "vec3" : "float") + " p_" + n + ";"; }).join("");
    var prog = gl.createProgram(), ok = true;
    [[gl.VERTEX_SHADER, VS], [gl.FRAGMENT_SHADER, head + "\n" + x.glsl + "\nvoid main(){ gl_FragColor = effect(p, pe_t, pe_d); }"]].forEach(function(s){
      var sh = gl.createShader(s[0]); gl.shaderSource(sh, s[1]); gl.compileShader(sh); if(!gl.getShaderParameter(sh, gl.COMPILE_STATUS)){ ok = false; console.warn("effect " + x.id + ": " + gl.getShaderInfoLog(sh)); } gl.attachShader(prog, sh); });
    gl.bindAttribLocation(prog, 0, "a"); if(ok){ gl.linkProgram(prog); ok = gl.getProgramParameter(prog, gl.LINK_STATUS); }
    L.fx[key] = ok ? prog : null;
    if(!ok && window.PELive.broken) window.PELive.broken(x.id);
  }
  var pr = L.fx[key]; if(!pr) return;
  gl.useProgram(pr); var a = gl.getAttribLocation(pr, "a"); gl.enableVertexAttribArray(a); gl.vertexAttribPointer(a, 2, gl.FLOAT, false, 0, 0);
  var U = function(n){ return gl.getUniformLocation(pr, n); };
  gl.uniform1i(U("video"), 0); gl.uniform2f(U("size"), px, py); gl.uniform1f(U("pe_t"), t - x.a); gl.uniform1f(U("pe_d"), x.b - x.a);
  Object.keys(x.p).forEach(function(n){ var v = x.p[n]; if(v.length) gl.uniform3f(U("p_" + n), v[0], v[1], v[2]); else gl.uniform1f(U("p_" + n), v); });
  gl.enable(gl.BLEND); gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4); gl.disable(gl.BLEND); gl.useProgram(L.prog);
}
window.PELive = {draw: draw, simple: simple, outline: outline, redraw: null, changed: null, bad: function(){ return bad; }, wanted: wanted,
  ok: function(){ return wanted() && ready(); },
  set: function(on){ try{ localStorage.setItem("pd-live", on ? "on" : "off"); }catch(e){} reset(); }};
})();
