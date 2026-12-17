/* THE ONE ENGINE: every effect is written once, here. The preview and the export both draw each frame with
   PEEngine.frame(), so what you see is what you get. To add or change an effect: one PEEngine.define(...) below.
   The numbers (sizes, timings, aims, text pictures) come from the export's own code through /api/engine/model.

   An effect: PEEngine.define(id, {name, row, draw: function(ctx, item, t, env){...}})
     ctx  the frame being drawn (env.W x env.H)       item  one entry of the model ({fx: id, a, end, ...})
     t    seconds on the edited timeline               env   {W, H, fps, tmp (a spare canvas), images {name: img}} */
(function(){
  "use strict";
  var EFFECTS = {};
  function define(id, spec){ EFFECTS[id] = spec; }
  function clamp(x){ return Math.max(0, Math.min(1, x)); }
  function smooth(p){ return p * p * (3 - 2 * p); }
  /* change the frame's pixels directly (black and white, tints): the export does these per pixel too */
  function pixels(ctx, env, fn){ var im = ctx.getImageData(0, 0, env.W, env.H); fn(im.data); ctx.putImageData(im, 0, 0); }
  /* Color math on the whole frame (or a box of it) by the graphics chip: rows = 3 rows of [r, g, b, add 0..255].
     Each new color = r*R + g*G + b*B + add, kept between 0 and 255: the same math as the old per-pixel loops, about
     50 times faster on a phone (the loops took 80 ms a frame, too slow for the preview). Old browsers: the loop. */
  var MATS = {}, svgHost = null;
  function matFilter(rows){
    var key = rows.map(function(r){ return r.map(function(v){ return +v.toFixed(5); }).join(" "); }).join(";");
    if(MATS[key]) return MATS[key];
    if(!svgHost){ svgHost = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svgHost.setAttribute("style", "position: absolute; width: 0; height: 0; overflow: hidden;"); (document.body || document.documentElement).appendChild(svgHost); }
    var id = "pem" + Object.keys(MATS).length, f = document.createElementNS("http://www.w3.org/2000/svg", "filter"), m = document.createElementNS("http://www.w3.org/2000/svg", "feColorMatrix");
    f.setAttribute("id", id); f.setAttribute("color-interpolation-filters", "sRGB"); f.setAttribute("x", "0"); f.setAttribute("y", "0"); f.setAttribute("width", "1"); f.setAttribute("height", "1");
    m.setAttribute("type", "matrix");
    m.setAttribute("values", rows.map(function(r){ return [r[0], r[1], r[2], 0, (r[3] || 0) / 255].join(" "); }).join(" ") + " 0 0 0 1 0");
    f.appendChild(m); svgHost.appendChild(f);
    return (MATS[key] = "url(#" + id + ")");
  }
  function colorMatrix(ctx, env, rows, x, y, w, h){
    x = x || 0; y = y || 0; w = w || env.W; h = h || env.H;
    if(typeof ctx.filter !== "string" || typeof document === "undefined"){
      var im = ctx.getImageData(x, y, w, h), d = im.data;
      for(var p = 0; p < d.length; p += 4){ var r = d[p], g = d[p + 1], b = d[p + 2];
        for(var i = 0; i < 3; i++){ var R = rows[i]; d[p + i] = R[0] * r + R[1] * g + R[2] * b + (R[3] || 0); } }
      ctx.putImageData(im, x, y); return;
    }
    var c = env.tmp, g2 = c.getContext("2d"); g2.clearRect(0, 0, w, h); g2.drawImage(ctx.canvas, x, y, w, h, 0, 0, w, h);
    ctx.save(); ctx.filter = matFilter(rows); ctx.drawImage(c, 0, 0, w, h, x, y, w, h); ctx.restore();
  }
  /* the frame made smaller in the middle of black (tt_pass.py mini) */
  function mini(ctx, env, sc){
    var w = Math.max(2, Math.floor(env.W * sc)), h = Math.max(2, Math.floor(env.H * sc));
    var c = env.tmp, g = c.getContext("2d"); g.clearRect(0, 0, env.W, env.H); g.drawImage(ctx.canvas, 0, 0);
    ctx.fillStyle = "#000"; ctx.fillRect(0, 0, env.W, env.H); ctx.drawImage(c, Math.floor((env.W - w) / 2), Math.floor((env.H - h) / 2), w, h);
  }
  /* a round magnifying bump (tt_pass.py bulge_maps + cv2.remap): each pixel inside the circle takes the color from
     closer to the middle, by 1 + (M - 1) * (1 - (r / R)^2)^2, blended from the 4 nearest pixels. Only the circle's
     square is read and written, so it stays quick. */
  function bulge(ctx, env, cx, cy, R, M){
    var x0 = Math.max(0, Math.floor(cx - R)), y0 = Math.max(0, Math.floor(cy - R)), x1 = Math.min(env.W, Math.ceil(cx + R) + 1), y1 = Math.min(env.H, Math.ceil(cy + R) + 1);
    var w = x1 - x0, h = y1 - y0; if(w < 2 || h < 2) return;
    var im = ctx.getImageData(x0, y0, w, h), s = im.data, o = new Uint8ClampedArray(s), RR = R * R;
    for(var y = y0; y < y1; y++){
      var dy = y - cy;
      for(var x = x0; x < x1; x++){
        var dx = x - cx, r2 = dx * dx + dy * dy; if(r2 >= RR) continue;
        var q = 1 - r2 / RR, m = 1 + (M - 1) * q * q, sx = cx + dx / m - x0, sy = cy + dy / m - y0;
        var ix = Math.floor(sx), iy = Math.floor(sy), fx = sx - ix, fy = sy - iy;
        if(ix < 0){ ix = 0; fx = 0; } if(iy < 0){ iy = 0; fy = 0; } if(ix >= w - 1){ ix = w - 2; fx = 1; } if(iy >= h - 1){ iy = h - 2; fy = 1; }
        var p00 = (iy * w + ix) * 4, p10 = p00 + 4, p01 = p00 + w * 4, p11 = p01 + 4, d = ((y - y0) * w + (x - x0)) * 4;
        for(var c = 0; c < 3; c++){ var top = s[p00 + c] + (s[p10 + c] - s[p00 + c]) * fx, bot = s[p01 + c] + (s[p11 + c] - s[p01 + c]) * fx; o[d + c] = top + (bot - top) * fy; }
      }
    }
    ctx.putImageData(new ImageData(o, w, h), x0, y0);
  }
  /* Effects the editor made (fx.json "custom"): each one's preview.glsl, run on the graphics chip over the frame as it is
     at this step (after the color effects, like the export). The same shader in the preview and the export. */
  var GLX = null;
  function customFx(ctx, env, x, t){
    if(GLX === false) return;
    if(!GLX){
      var c = document.createElement("canvas"), gl = c.getContext("webgl", {premultipliedAlpha: false, preserveDrawingBuffer: true, antialias: false});
      if(!gl){ GLX = false; console.warn("custom effects: no WebGL"); return; }
      var buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
      var tex = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, tex);
      [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T].forEach(function(k){ gl.texParameteri(gl.TEXTURE_2D, k, gl.CLAMP_TO_EDGE); });
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      GLX = {c: c, gl: gl, progs: {}};
    }
    var gl = GLX.gl, W = env.W, H = env.H;
    if(GLX.c.width !== W || GLX.c.height !== H){ GLX.c.width = W; GLX.c.height = H; }
    var names = Object.keys(x.p || {}), key = x.id + "|" + x.glsl + "|" + names.join(",");
    if(GLX.progs[key] === undefined){
      var head = "precision highp float; varying vec2 p; uniform sampler2D video; uniform vec2 size; uniform float pe_t, pe_d;" +
        names.map(function(n){ return " uniform " + (x.p[n].length ? "vec3" : "float") + " p_" + n + ";"; }).join("");
      var VS = "attribute vec2 a; varying vec2 p; void main(){ p = vec2((a.x + 1.0) / 2.0, (1.0 - a.y) / 2.0); gl_Position = vec4(a, 0.0, 1.0); }";
      var FS = head + "\n" + x.glsl + "\nvoid main(){ vec4 e = effect(p, pe_t, pe_d); vec4 v = texture2D(video, p); gl_FragColor = vec4(mix(v.rgb, e.rgb, clamp(e.a, 0.0, 1.0)), 1.0); }";
      var prog = gl.createProgram(), ok = true;
      [[gl.VERTEX_SHADER, VS], [gl.FRAGMENT_SHADER, FS]].forEach(function(z){
        var sh = gl.createShader(z[0]); gl.shaderSource(sh, z[1]); gl.compileShader(sh);
        if(!gl.getShaderParameter(sh, gl.COMPILE_STATUS)){ ok = false; console.warn("effect " + x.id + ": " + gl.getShaderInfoLog(sh)); }
        gl.attachShader(prog, sh);
      });
      gl.bindAttribLocation(prog, 0, "a"); if(ok){ gl.linkProgram(prog); ok = gl.getProgramParameter(prog, gl.LINK_STATUS); }
      GLX.progs[key] = ok ? prog : null;
    }
    var pr = GLX.progs[key]; if(!pr) return;
    gl.viewport(0, 0, W, H); gl.useProgram(pr);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, ctx.canvas);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    var U = function(n){ return gl.getUniformLocation(pr, n); };
    gl.uniform1i(U("video"), 0); gl.uniform2f(U("size"), W, H); gl.uniform1f(U("pe_t"), t - x.a); gl.uniform1f(U("pe_d"), x.b - x.a);
    names.forEach(function(n){ var v = x.p[n]; if(v.length) gl.uniform3f(U("p_" + n), v[0], v[1], v[2]); else gl.uniform1f(U("p_" + n), v); });
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    ctx.drawImage(GLX.c, 0, 0);
  }
  function darken(ctx, env, br){ if(br < 1){ ctx.fillStyle = "rgba(0,0,0," + (1 - br) + ")"; ctx.fillRect(0, 0, env.W, env.H); } }

  /* the picture itself, fitted into the frame with black bars, like the export's base (scale down, pad).
     env.rotate: how the recording is turned (a phone video filmed upright is stored sideways with a turn note). */
  function base(ctx, env, src, sw, sh){
    ctx.fillStyle = "#000"; ctx.fillRect(0, 0, env.W, env.H);
    if(!src || !sw || !sh) return;
    var r = ((env.rotate || 0) % 360 + 360) % 360, side = r === 90 || r === 270;
    var dw = side ? sh : sw, dh = side ? sw : sh, s = Math.min(env.W / dw, env.H / dh), w = sw * s, h = sh * s;
    var K = !r && (env.finish || {}).crop;
    if(K && K.shots && K.shots.length){                       /* vertical video from a wide recording: the part around the speaker fills the frame */
      var bx = K.box[0] * sw, by = K.box[1] * sh, bw = K.box[2] * sw, bh = K.box[3] * sh, k = Math.max(env.W / bw, env.H / bh), cw = env.W / k, ch = env.H / k, rt = env._rt, cx = K._last == null ? 0.5 : K._last;
      if(rt != null){ for(var i = 0; i < K.shots.length; i++){ if(K.shots[i][0] <= rt + 1e-3 && rt < K.shots[i][1]){ cx = K.shots[i][2]; break; } } K._last = cx; }
      var wx = Math.min(bx + bw - cw, Math.max(bx, cx * sw - cw / 2)), wy = by + (bh - ch) / 2;
      ctx.drawImage(src, wx, wy, cw, ch, 0, 0, env.W, env.H); return;
    }
    if(!r){ ctx.drawImage(src, (env.W - w) / 2, (env.H - h) / 2, w, h); return; }
    ctx.save(); ctx.translate(env.W / 2, env.H / 2); ctx.rotate(-r * Math.PI / 180); ctx.drawImage(src, -w / 2, -h / 2, w, h); ctx.restore();
  }

  /* READER: the recording read straight through by the phone's own video decoder (WebCodecs), instead of jumping the
     video to every frame. index (from /api/engine/index): {codec, description, packets: [[time, place, size, key]]}.
     frameAt(seconds) gives the frame shown at that second; it only jumps back to a key frame when the edit jumps. */
  function Reader(index, url){
    this.ix = index; this.url = url; this.dec = null; this.out = []; this.cur = null; this.next = 0; this.err = null;
    this.buf = null; this.bufAt = -1; this.flushed = false;
    this.keys = []; for(var i = 0; i < index.packets.length; i++) if(index.packets[i][3]) this.keys.push(i);
    var bin = atob(index.description), d = new Uint8Array(bin.length); for(var k = 0; k < bin.length; k++) d[k] = bin.charCodeAt(k);
    this.desc = d; this.half = 0.5 / 30;
  }
  Reader.supported = async function(index){
    if(!index || !index.ok || typeof VideoDecoder !== "function") return false;
    try{ return !!(await VideoDecoder.isConfigSupported({codec: index.codec, codedWidth: index.width, codedHeight: index.height})).supported; }catch(e){ return false; }
  };
  Reader.prototype.reset = function(k){
    var me = this;
    if(this.dec){ try{ this.dec.close(); }catch(e){} }
    this.out.forEach(function(f){ f.close(); }); this.out = [];
    if(this.cur){ this.cur.close(); this.cur = null; }
    this.dec = new VideoDecoder({output: function(f){ me.out.push(f); }, error: function(e){ me.err = e.message; }});
    this.dec.configure({codec: this.ix.codec, description: this.desc, codedWidth: this.ix.width, codedHeight: this.ix.height});
    this.next = k; this.flushed = false;
  };
  Reader.prototype.bytes = async function(i){
    var p = this.ix.packets[i], WIN = 8 << 20;
    if(!this.buf || p[1] < this.bufAt || p[1] + p[2] > this.bufAt + this.buf.length){
      var r = await fetch(this.url, {headers: {Range: "bytes=" + p[1] + "-" + (p[1] + Math.max(WIN, p[2]) - 1)}});
      if(!r.ok) throw new Error("the recording could not be read (" + r.status + ")");
      this.buf = new Uint8Array(await r.arrayBuffer()); this.bufAt = r.status === 206 ? p[1] : 0;   /* 200: the whole file came */
    }
    return this.buf.subarray(p[1] - this.bufAt, p[1] - this.bufAt + p[2]);
  };
  Reader.prototype.keyFor = function(t){
    var P = this.ix.packets, best = this.keys[0] || 0;
    for(var i = 0; i < this.keys.length; i++){ if(P[this.keys[i]][0] <= t + 1e-4) best = this.keys[i]; else break; }
    return best;
  };
  Reader.prototype.frameAt = async function(t){
    if(this.err) throw new Error("decoder: " + this.err);
    var us = (t + this.half) * 1e6, P = this.ix.packets;
    var known = this.cur ? this.cur.timestamp / 1e6 : -1, lastOut = this.out.length ? this.out[this.out.length - 1].timestamp / 1e6 : known;
    var k = this.keyFor(t);
    if(!this.dec || (this.cur && t < known - this.half) || (k > this.next && t > lastOut + 1.0)) this.reset(k);
    for(var guard = 0; guard < 100000; guard++){
      while(this.out.length && this.out[0].timestamp <= us){ if(this.cur) this.cur.close(); this.cur = this.out.shift(); }
      if(this.out.length || (this.flushed && this.dec.decodeQueueSize === 0)) return this.cur;
      if(this.err) throw new Error("decoder: " + this.err);
      if(this.next < P.length){
        if(this.dec.decodeQueueSize < 6){
          for(var n = 0; n < 4 && this.next < P.length; n++, this.next++){
            var p = P[this.next], data = await this.bytes(this.next);
            if(this.err || this.dec.state === "closed") throw new Error("decoder: " + (this.err || "closed"));
            this.dec.decode(new EncodedVideoChunk({type: p[3] ? "key" : "delta", timestamp: Math.round(p[0] * 1e6), data: data}));
          }
        } else await new Promise(function(ok){ setTimeout(ok, 1); });
      } else if(!this.flushed){ this.flushed = true; await this.dec.flush(); }
      else return this.cur;
    }
    return this.cur;
  };
  Reader.prototype.close = function(){ try{ this.dec && this.dec.close(); }catch(e){} this.out.forEach(function(f){ f.close(); }); if(this.cur) this.cur.close(); };

  /* ---- ZOOM on the face (gags.py redzoom_filters, "sharpzoom") ---- */
  define("zoom", {name: "Zoom", row: "fx", draw: function(ctx, it, t, env){
    if(t < it.t0 || t >= it.end) return;
    var A = it.a, p1 = clamp((t - A) / it.ramp), z;
    if(it.smooth){ var q = it.out > 0 ? clamp((t - (A + it.ramp + it.hold)) / it.out) : 0; z = 1 + it.z * (smooth(p1) - smooth(q)); }
    else if(it.out > 0){ var q2 = clamp((t - (A + it.ramp + it.hold)) / it.out); z = 1 + it.z * ((1 - Math.pow(1 - p1, 2)) - smooth(q2)); }
    else z = 1 + it.z * (1 - Math.pow(1 - p1, 2));
    if(z <= 1.0001) return;
    var c = env.tmp, g = c.getContext("2d"); g.clearRect(0, 0, env.W, env.H); g.drawImage(ctx.canvas, 0, 0);
    var nw = env.W * z, nh = env.H * z;
    ctx.drawImage(c, -(nw - env.W) * it.ax, -(nh - env.H) * it.ay, nw, nh);
    if(it.tint){                                    /* color zoom: blend toward red (R + add, G x tg, B x tb), fading in and out */
      var k = it.tint * clamp((t - it.t0) / it.tint_fade);
      if(it.out > 0){ var pt = clamp((t - (A + it.ramp + it.hold)) / it.out); k *= 1 - smooth(pt); }
      if(k > 0.001) colorMatrix(ctx, env, [[1, 0, 0, k * it.tr], [0, 1 - k + k * it.tg, 0, 0], [0, 0, 1 - k + k * it.tb, 0]]);   /* red: R + k*add (the export stops very bright reds a hair lower) */
    }
  }});

  /* ---- PUNCH-IN: a hard cut to a closer frame on the face (gags.py punch_filters) ---- */
  define("punch", {name: "Punch-in", row: "fx", draw: function(ctx, it, t, env){
    if(t < it.a || t > it.end) return;
    var c = env.tmp, g = c.getContext("2d"); g.clearRect(0, 0, env.W, env.H); g.drawImage(ctx.canvas, 0, 0);
    ctx.drawImage(c, -(it.zw - env.W) * it.ax, -(it.zh - env.H) * it.ay, it.zw, it.zh);
  }});

  /* ---- NAME CARD: the export's label picture, fading in and out, rising a little, moving along its path ---- */
  define("namecard", {name: "Name card", row: "text", draw: function(ctx, it, t, env){
    if(t < it.a || t >= it.end) return;
    var img = env.images[it.png]; if(!img || !img.complete) return;
    var sec = Math.floor((t - it.a) * env.fps + 1e-6) / env.fps, fade = 0.25;
    var a = Math.min(1, sec / fade, Math.max(0, (it.dur - sec) / fade)), e = 1 - Math.pow(1 - a, 3);
    var cx = it.cx, cy = it.cy, P = it.path;
    if(P && P.length){
      if(sec <= P[0][0]){ cx = P[0][1]; cy = P[0][2]; }
      else { cx = P[P.length - 1][1]; cy = P[P.length - 1][2];
        for(var j = 0; j + 1 < P.length; j++){ if(sec <= P[j + 1][0]){ var u = (sec - P[j][0]) / Math.max(P[j + 1][0] - P[j][0], 1e-6); cx = P[j][1] + (P[j + 1][1] - P[j][1]) * u; cy = P[j][2] + (P[j + 1][2] - P[j][2]) * u; break; } } }
    }
    var x = Math.min(Math.max(Math.round(cx * env.W - it.w / 2), 8), env.W - it.w - 8);
    var y = Math.min(Math.max(Math.round(cy * env.H - it.h / 2 + (1 - e) * it.size * 0.4), 8), env.H - it.h - 8);
    ctx.save(); ctx.globalAlpha = e; ctx.drawImage(img, x, y); ctx.restore();
  }});

  /* ---- TEXT POP and SLAM (gags.py text_pop_frames): the export's own text picture, the export's own scale per frame ---- */
  define("textpop", {name: "Text", row: "text", draw: function(ctx, it, t, env){
    if(t < it.a || t > it.end) return;
    var img = env.images[it.png]; if(!img || !img.complete) return;
    if(it.dim != null){ ctx.fillStyle = "rgba(0,0,0," + (1 - it.dim) + ")"; ctx.fillRect(0, 0, env.W, env.H); }
    var i = Math.max(0, Math.floor((t - it.a) * env.fps + 1e-6)); if(i >= it.scales.length) return;   /* the export's frames end here (the dim lasts to the end second) */
    var sc = it.scales[i];
    var w = Math.max(1, Math.round(it.w * sc)), h = Math.max(1, Math.round(it.h * sc));
    ctx.drawImage(img, it.x != null && it.x !== 0.5 ? Math.round(it.x * env.W - w / 2) : Math.floor((env.W - w) / 2), Math.round(it.y * env.H - h / 2), w, h);
  }});

  /* the frame number inside an item made of frames (the export starts its frames at the item's start), or -1 */
  function nth(it, t, env, n){ var i = Math.round((t - it.a) * env.fps); return i >= 0 && i < n ? i : -1; }

  /* ---- SEQUENCE: name pop and tier board, the export's own frame pictures, one per frame (loaded as they come up,
     only a few kept, so a long board doesn't fill the memory) ---- */
  function seqImage(env, name){
    var im = env.images[name];
    if(!im){
      im = new Image(); env.images[name] = im;
      im.onload = function(){ if(env.onLoaded) env.onLoaded(); };
      im.src = env.pngUrl ? env.pngUrl(name) : name;
      var Q = env.seqKept = env.seqKept || []; Q.push(name);
      while(Q.length > 24){ var old = Q.shift(); if(env.images[old]){ env.images[old].src = ""; delete env.images[old]; } }
    }
    return im;
  }
  define("seq", {name: "Name pop or tier board", row: "photo", draw: function(ctx, it, t, env){
    var i = nth(it, t, env, it.frames.length); if(i < 0) return;
    var im = seqImage(env, it.frames[i]); if(im.complete && im.naturalWidth) ctx.drawImage(im, 0, 0);
    for(var j = 1; j <= 4 && i + j < it.frames.length; j++) seqImage(env, it.frames[i + j]);   /* the next few, ready in time */
  }});

  /* ---- STILL: a picture the export made, a hard cut in and out (text in boxes) ---- */
  define("still", {name: "Text in boxes", row: "text", draw: function(ctx, it, t, env){
    if(t < it.a || t > it.end) return;
    var img = env.images[it.png]; if(img && img.complete) ctx.drawImage(img, it.x, it.y);
  }});

  /* ---- QUOTE CARD: pops in with a bounce, slides off to the right (gags.py quote_state) ---- */
  define("quote", {name: "Quote card", row: "text", draw: function(ctx, it, t, env){
    var i = nth(it, t, env, it.states.length); if(i < 0) return;
    var img = env.images[it.png]; if(!img || !img.complete) return;
    var S = it.states[i], w = Math.max(1, Math.round(it.w * S[0])), h = Math.max(1, Math.round(it.h * S[0]));
    var x = Math.floor((env.W - w) / 2) + S[2], y = it.cy - Math.floor(h / 2);
    if(x >= env.W) return;
    ctx.save(); ctx.globalAlpha = S[1]; ctx.drawImage(img, x, y, w, h); ctx.restore();
  }});

  /* ---- SOURCE CARD: a screenshot card folding open from its top edge, darker while folded, with its soft shadow ---- */
  define("card", {name: "Source card", row: "photo", draw: function(ctx, it, t, env){
    var i = nth(it, t, env, it.folds.length); if(i < 0) return;
    var s = it.folds[i]; if(s <= 0.01) return;
    var img = env.images[it.png], sh = env.images[it.shadow]; if(!img || !img.complete) return;
    var hh = Math.max(2, Math.round(it.h * s));
    if(sh && sh.complete){                                 /* the shadow: margins kept, the middle squeezed with the card */
      var X = it.x - 40, Y = it.top - 40, SW = sh.naturalWidth;
      ctx.drawImage(sh, 0, 0, SW, 46, X, Y, SW, 46);
      ctx.drawImage(sh, 0, 46, SW, it.h, X, Y + 46, SW, hh);
      ctx.drawImage(sh, 0, 46 + it.h, SW, 34, X, Y + 46 + hh, SW, 34);
    }
    if(s < 1){
      var c = env.tmp, g = c.getContext("2d"); g.clearRect(0, 0, it.w, hh); g.drawImage(img, 0, 0, it.w, hh);
      g.globalCompositeOperation = "source-atop"; g.fillStyle = "rgba(0,0,0," + Math.round(110 * (1 - s)) / 255 + ")"; g.fillRect(0, 0, it.w, hh);
      g.globalCompositeOperation = "source-over";
      ctx.drawImage(c, 0, 0, it.w, hh, it.x, it.top, it.w, hh);
    } else ctx.drawImage(img, it.x, it.top);
  }});

  /* ---- PHOTO PAN: a photo full screen, a slow ease-in-out move and zoom (gags.py photopan, ffmpeg zoompan) ---- */
  define("photopan", {name: "Photo pan", row: "photo", draw: function(ctx, it, t, env){
    var i = nth(it, t, env, it.n); if(i < 0) return;
    var m = env.media[it.file]; if(!m || !m.naturalWidth) return;
    var W2 = env.W * 2, H2 = env.H * 2, iw = m.naturalWidth, ih = m.naturalHeight;
    var s0 = Math.max(W2 / iw, H2 / ih), ox = (iw * s0 - W2) / 2, oy = (ih * s0 - H2) / 2;   /* cover, then cut to 2W x 2H */
    var e = (1 - Math.cos(Math.PI * i / (it.n - 1))) / 2, z = 1 + it.zoom * e, ww = W2 / z, wh = H2 / z;
    var x = Math.floor((W2 - ww) * (it.left ? e : 1 - e)), y = Math.floor((H2 - wh) / 2);
    ctx.drawImage(m, (ox + x) / s0, (oy + y) / s0, ww / s0, wh / s0, 0, 0, env.W, env.H);
  }});

  /* ---- PICTURE CARDS: white-bordered pictures pop in one after another around the speaker and float (engine_model.py cards_item).
     Each picture is scaled once to its card size and kept, so a frame costs a few plain drawImage calls and no blur. ---- */
  define("cards", {name: "Picture cards", row: "photo", draw: function(ctx, it, t, env){
    if(t < it.a || t > it.end) return;
    var W = env.W, H = env.H, bord = Math.max(4, Math.round(W * 0.012)), cache = env.cardCache || (env.cardCache = {});
    var out = Math.min(0.28, (it.end - it.a) / 4), outP = (t - (it.end - out)) / out;
    it.cards.forEach(function(c){
      var k = t - it.a - c.delay; if(k < 0) return;
      var q = k / 0.34, pop = q >= 1 ? 1 : (q < 0.75 ? 1.15 * q / 0.75 : 1.15 - 0.15 * (q - 0.75) / 0.25);   /* grows past full size, settles */
      var sc = pop * (outP > 0 ? Math.max(0, 1 - outP * outP) : 1); if(sc <= 0.01) return;
      var m = env.media[c.file]; if(!m || !m.naturalWidth) return;
      var w = Math.round(c.w * W), h = Math.round(c.h * H), key = c.file + "|" + w + "x" + h, cv = cache[key];
      if(!cv){
        cv = document.createElement("canvas"); cv.width = w; cv.height = h;
        var g = cv.getContext("2d"), s0 = Math.max(w / m.naturalWidth, h / m.naturalHeight), cw = w / s0, ch = h / s0;
        g.drawImage(m, (m.naturalWidth - cw) / 2, (m.naturalHeight - ch) / 2, cw, ch, 0, 0, w, h);
        cache[key] = cv;
      }
      var fl = t * 1.3 + c.ph, dx = Math.sin(fl) * W * 0.006, dy = Math.cos(fl * 0.8) * H * 0.004, rot = (c.rot + Math.sin(fl * 0.7) * 1.2) * Math.PI / 180;
      ctx.save(); ctx.translate(c.cx * W + dx, c.cy * H + dy); ctx.rotate(rot); ctx.scale(sc, sc);
      ctx.globalAlpha = Math.min(1, k / 0.12);
      ctx.fillStyle = "rgba(0,0,0,0.30)"; ctx.fillRect(-w / 2 - bord + 6, -h / 2 - bord + 9, w + 2 * bord, h + 2 * bord);   /* a flat shadow: no blur, quick on a phone */
      ctx.fillStyle = "#FFFFFF"; ctx.fillRect(-w / 2 - bord, -h / 2 - bord, w + 2 * bord, h + 2 * bord);
      ctx.drawImage(cv, -w / 2, -h / 2);
      ctx.restore();
    });
  }});

  /* ---- PICTURES AND CLIPS on top (gags.py add_overlays: "media", "broll") ----
     kind cover: fills the frame, the rest cropped. box: an overlay they placed (bx, by, size). fit: inside maxw x maxh,
     centred, at (cx, cy) sliding in from the nearer edge, or sliding across ("slide"). Clips: env.media[file] is a <video>
     that PEEngine.prepare() has put on the right second. */
  define("media", {name: "Picture or clip", row: "photo", draw: function(ctx, it, t, env){
    if(t < it.a || t > it.end) return;
    var m = env.media[it.file]; if(!m) return;
    var iw = it.photo ? m.naturalWidth : m.videoWidth, ih = it.photo ? m.naturalHeight : m.videoHeight; if(!iw || !ih) return;
    var sx = 0, sy = 0, sw = iw, sh = ih;
    if(it.crop){ sw = it.crop[0]; sh = it.crop[1]; sx = it.crop[2]; sy = it.crop[3]; }
    var W = env.W, H = env.H, w, h, x, y, A = it.a, E = it.end, SL = it.slide_s;
    if(it.kind === "cover"){
      var s = Math.max(W / sw, H / sh), cw = W / s, ch = H / s;
      if(!it.words){ ctx.drawImage(m, sx + (sw - cw) / 2, sy + (sh - ch) / 2, cw, ch, 0, 0, W, H); return; }
      sx += (sw - cw) / 2; sy += (sh - ch) / 2; sw = cw; sh = ch;          /* with words under it: placed like any other picture */
    }
    if(it.kind === "react"){                               /* reaction: its corner box, a blurred darker copy behind when asked */
      var bx = Math.round(it.cx * W - it.w / 2), by = Math.round(it.cy * H - it.h / 2), fs = Math.min(it.w / sw, it.h / sh);
      var fw = Math.round(sw * fs), fh = Math.round(sh * fs);
      if(it.blur){
        var bs = Math.max(it.w / sw, it.h / sh), bcw = it.w / bs, bch = it.h / bs, M = Math.ceil(it.blur * 3), bw = it.w + 2 * M, bh = it.h + 2 * M;
        var c = env.tmp, g = c.getContext("2d"); g.clearRect(0, 0, bw, bh);       /* edges stretched out, so the blur does not fade at the sides (like ffmpeg) */
        g.drawImage(m, sx + (sw - bcw) / 2, sy + (sh - bch) / 2, bcw, bch, M, M, it.w, it.h);
        g.drawImage(c, M, M, 1, it.h, 0, M, M, it.h); g.drawImage(c, M + it.w - 1, M, 1, it.h, M + it.w, M, M, it.h);
        g.drawImage(c, 0, M, bw, 1, 0, 0, bw, M); g.drawImage(c, 0, M + it.h - 1, bw, 1, 0, M + it.h, bw, M);
        ctx.save(); ctx.beginPath(); ctx.rect(bx, by, it.w, it.h); ctx.clip(); ctx.filter = "blur(" + it.blur + "px)";
        ctx.drawImage(c, 0, 0, bw, bh, bx - M, by - M, bw, bh); ctx.restore();
        if(it.dim){ var add = it.dim * 320;   /* ffmpeg eq brightness: about 320 per 1.0 added to each color (measured) */
          colorMatrix(ctx, env, [[1, 0, 0, add], [0, 1, 0, add], [0, 0, 1, add]], bx, by, it.w, it.h); }
        ctx.drawImage(m, sx, sy, sw, sh, bx + Math.floor((it.w - fw) / 2), by + Math.floor((it.h - fh) / 2), fw, fh);
      } else ctx.drawImage(m, sx, sy, sw, sh, Math.round(it.cx * W - fw / 2), Math.round(it.cy * H - fh / 2), fw, fh);
      return;
    }
    var pw, ph;                                             /* the picture's own size; w, h = what is placed (with its words, if any) */
    if(it.kind === "cover"){ pw = W; ph = H; }
    else if(it.kind === "box"){ var bw = Math.max(2, Math.round(W * it.box[2] / 2) * 2), s2 = Math.min(bw / sw, H / sh); pw = Math.floor(sw * s2 / 2) * 2; ph = Math.floor(sh * s2 / 2) * 2; }
    else { var s3 = Math.min(it.maxw / sw, it.maxh / sh); pw = Math.round(sw * s3); ph = Math.round(sh * s3); }
    if(it.words){ pw = it.pw; ph = it.ph; }                 /* the export's own sizes, worked out with the words */
    w = it.words ? it.uw : pw; h = it.words ? it.uh : ph;
    if(it.kind === "cover"){ x = (W - w) / 2; y = (H - h) / 2; }
    else if(it.kind === "box"){
      x = it.box[0] * W - w / 2; y = it.box[1] * H - h / 2;
    } else {
      if(it.slide === "edge"){
        var xt = it.cx * W - w / 2, st = it.cx <= 0.5 ? -w : W; y = it.cy * H - h / 2;
        x = t < A + SL ? st + (xt - st) * (1 - Math.pow(1 - (t - A) / SL, 2)) : t > E - SL ? xt + (st - xt) * Math.pow((t - (E - SL)) / SL, 2) : xt;
      } else if(it.slide === "across"){
        var c = (W - w) / 2; y = (H - h) / 2;
        x = t < A + SL ? -w + (c + w) * (1 - Math.pow(1 - (t - A) / SL, 2)) : t > E - SL ? c + (W - c) * Math.pow((t - (E - SL)) / SL, 2) : c;
      } else { x = (W - w) / 2; y = (H - h) / 2; }
    }
    x = Math.round(x); y = Math.round(y);
    ctx.drawImage(m, sx, sy, sw, sh, x + (it.words ? it.ox : 0), y, pw, ph);
    if(it.words){ var wl = env.images[it.words]; if(wl && wl.complete) ctx.drawImage(wl, x, y); }   /* the words under it */
  }});

  /* ---- SOURCE B-ROLL: a picture or clip full screen, a little bigger, drifting sideways, sliding in and out across,
     a source card folding open on top (gags.py fx_filters "sourcebroll") ---- */
  define("sbroll", {name: "Source B-roll", row: "photo", draw: function(ctx, it, t, env){
    if(t < it.a || t > it.end) return;
    var m = env.media[it.file]; if(!m) return;
    var iw0 = it.photo ? m.naturalWidth : m.videoWidth, ih0 = it.photo ? m.naturalHeight : m.videoHeight; if(!iw0 || !ih0) return;
    var sx = 0, sy = 0, sw = iw0, sh = ih0;
    if(it.crop){ sw = it.crop[0]; sh = it.crop[1]; sx = it.crop[2]; sy = it.crop[3]; }
    var W = env.W, H = env.H, A = it.a, E = it.end, D = E - A, SL = it.slide_s, tc = t - A;
    var tw = Math.ceil(W * it.zoom), th = Math.ceil(H * it.zoom), s = Math.max(tw / sw, th / sh), iw = Math.max(tw, Math.round(sw * s)), ih = Math.max(th, Math.round(sh * s));
    s = iw / sw;
    var cx;
    if(it.keys && it.keys.length){                          /* follow the action: keys [[second, 0..1]], straight lines between */
      var K = it.keys, f = K[K.length - 1][1];
      for(var j = 0; j + 1 < K.length; j++){ if(tc < K[j + 1][0]){ f = K[j][1] + (K[j + 1][1] - K[j][1]) * (tc - K[j][0]) / (K[j + 1][0] - K[j][0]); break; } }
      cx = f * (iw - W);
    } else {
      var dr = Math.min(iw - W, it.drift);
      cx = Math.min(Math.max(it.fxpos * (iw - W) - dr / 2, 0), iw - W - dr) + dr * (1 - Math.cos(Math.PI * tc / D)) / 2;
    }
    cx = Math.floor(cx);
    var X = t < A + SL ? -W + W * (1 - Math.pow(1 - (t - A) / SL, 2)) : t > E - SL ? W * Math.pow((t - (E - SL)) / SL, 2) : 0;
    ctx.drawImage(m, sx + cx / s, sy + (ih - H) / 2 / s, W / s, H / s, Math.round(X), 0, W, H);
    EFFECTS.card.draw(ctx, {a: it.a, end: it.end, png: it.card.png, shadow: it.card.shadow, w: it.card.w, h: it.card.h, x: it.card.x, top: it.card.top, folds: it.card.folds}, t, env);
  }});
  /* every picture the export made for the items (load them before drawing) */
  function pngsOf(model){
    var out = [];
    (model.items || []).forEach(function(it){ [it.png, it.shadow, it.words, it.card && it.card.png, it.card && it.card.shadow].forEach(function(n){ if(n && out.indexOf(n) < 0) out.push(n); }); });
    return out;
  }

  /* the clips that show at second t, put on their own right second (a promise: the frame is drawn after it) */
  function prepare(env, t){
    var waits = [], F = env.finish || {};
    (F.flashes || []).forEach(function(f){
      if(!f[3] || t < f[0] || t >= f[0] + f[1] / env.fps) return;
      var v = env.media[f[2]]; if(!v) return;
      var want = Math.floor((t - f[0]) * env.fps + 1e-6) / env.fps;
      if(Math.abs(v.currentTime - want) < 0.001) return;
      waits.push(new Promise(function(ok){ var d = false; v.onseeked = function(){ if(!d){ d = true; ok(); } }; v.currentTime = want; setTimeout(function(){ if(!d){ d = true; ok(); } }, 2000); }));
    });
    (env.items || []).forEach(function(it){
      if(it.fx === "seq"){                                   /* the frame picture this second needs, loaded before drawing */
        var k = Math.round((t - it.a) * env.fps); if(k < 0 || k >= it.frames.length) return;
        var im = seqImage(env, it.frames[k]);
        if(!im.complete) waits.push(new Promise(function(ok){ var was = im.onload; im.onload = function(){ if(was) was(); ok(); }; im.onerror = ok; setTimeout(ok, 5000); }));
        return;
      }
      if((it.fx !== "media" && it.fx !== "sbroll") || it.photo || t < it.a || t > it.end) return;
      var v = env.media[it.file]; if(!v) return;
      var want = it.src + (t - it.a) + 0.001;               /* a hair past the frame's start, so the browser lands on it, not the one before */
      if(Math.abs(v.currentTime - want) < 0.001) return;
      waits.push(new Promise(function(ok){ var d = false; v.onseeked = function(){ if(!d){ d = true; ok(); } }; v.currentTime = want; setTimeout(function(){ if(!d){ d = true; ok(); } }, 2000); }));
    });
    return Promise.all(waits);
  }
  /* load every picture and clip the model uses: urlOf(file) gives the address to load it from */
  function loadMedia(env, urlOf, capUrl){
    env.pngUrl = capUrl;
    var seen = {}, waits = [], F = env.finish || {};
    (F.runwords || []).concat(F.wordcaps || []).forEach(function(c){
      var im = new Image(); env.capImages[c.png] = im;
      waits.push(new Promise(function(ok){ im.onload = im.onerror = ok; setTimeout(ok, 30000); }));
      im.src = capUrl ? capUrl(c.png) : c.png;
    });
    (F.media || []).forEach(function(m0){
      if(seen[m0.file]) return; seen[m0.file] = 1;
      var el = document.createElement(m0.photo ? "img" : "video"); if(!m0.photo){ el.muted = true; el.preload = "auto"; }
      env.media[m0.file] = el;
      waits.push(new Promise(function(ok){ if(m0.photo) el.onload = el.onerror = ok; else el.onloadeddata = el.onerror = ok; setTimeout(ok, 30000); }));
      el.src = urlOf(m0.file);
    });
    (env.captions || []).forEach(function(c){
      var im = new Image(); env.capImages[c.png] = im;
      waits.push(new Promise(function(ok){ im.onload = im.onerror = ok; setTimeout(ok, 30000); }));
      im.src = capUrl ? capUrl(c.png) : c.png;
    });
    (env.items || []).forEach(function(it){
      if(!it.file || seen[it.file]) return; seen[it.file] = 1;
      var m = document.createElement(it.photo ? "img" : "video");
      if(!it.photo){ m.muted = true; m.preload = "auto"; m.playsInline = true; }
      env.media[it.file] = m;
      waits.push(new Promise(function(ok){ if(it.photo){ m.onload = m.onerror = ok; } else { m.onloadeddata = m.onerror = ok; } setTimeout(ok, 30000); }));
      m.src = urlOf(it.file);
    });
    return Promise.all(waits);
  }

  /* ---- CAPTIONS (whole video, clip captions, styled text): the export's own caption pictures, burned in under every
     other effect like the export does. env.capImages[png] are loaded by loadMedia(). ---- */
  function captions(ctx, env, t){
    var L = env.captions || [];
    for(var i = 0; i < L.length; i++){
      var c = L[i]; if(t < c.a || t >= c.b) continue;
      var im = env.capImages[c.png]; if(im && im.complete && im.naturalWidth) ctx.drawImage(im, c.x, c.y, c.w, c.h);
    }
  }

  /* ---- THE LAST STEP (tt_pass.py): shake and fade out, drawn over everything, on the cut-timeline frame ---- */
  /* part: undefined = the whole last step; 1 = up to the custom effects; 2 = the rest (the export runs the effects that
     cut out the person in between, on the server: they are Python, not something a browser can run) */
  function finish(ctx, env, tb, part){
    var F = env.finish || {}, i = Math.round(tb * env.fps), W = env.W, H = env.H;
    if(part !== 2){
    (F.flashes || []).forEach(function(f){                 /* a flash: the whole frame is the picture or clip */
      if(tb < f[0] || tb >= f[0] + f[1] / env.fps) return;
      var m = env.media[f[2]]; if(!m) return;
      var iw = f[3] ? m.videoWidth : m.naturalWidth, ih = f[3] ? m.videoHeight : m.naturalHeight; if(!iw) return;
      var s = Math.max(W / iw, H / ih), cw = W / s, ch = H / s; ctx.drawImage(m, (iw - cw) / 2, (ih - ch) / 2, cw, ch, 0, 0, W, H);
    });
    (F.shakes || []).forEach(function(moves){
      for(var k = 0; k < moves.length; k++){
        if(moves[k][0] !== i) continue;
        var m = moves[k], c = env.tmp, g = c.getContext("2d"); g.clearRect(0, 0, env.W, env.H); g.drawImage(ctx.canvas, 0, 0);
        ctx.save(); ctx.translate(env.W / 2 + m[1], env.H / 2 + m[2]); ctx.rotate(-m[3] * Math.PI / 180);   /* OpenCV's angle turns the other way */
        ctx.scale(F.shake_zoom, F.shake_zoom); ctx.drawImage(c, -env.W / 2, -env.H / 2); ctx.restore(); break;
      }
    });
    var gray = (F.gray || []).some(function(g){ return g[0] <= tb && tb < g[1]; });
    var tints = (F.tint || []).filter(function(g){ return g[0] <= tb && tb < g[1]; });
    if(gray) colorMatrix(ctx, env, [[0.299, 0.587, 0.114], [0.299, 0.587, 0.114], [0.299, 0.587, 0.114]]);   /* OpenCV RGB2GRAY */
    tints.forEach(function(g){ var m = g[2]; colorMatrix(ctx, env, [m[0], m[1], m[2]]); });
    (F.custom || []).forEach(function(x){ if(!x.cutout && x.a <= tb && tb < x.b) customFx(ctx, env, x, tb); });
    }
    if(part === 1) return;
    (F.bulges || []).forEach(function(bl){                 /* bulge: fixed spot, or following the face frame by frame */
      if(tb < bl.a || tb >= bl.b) return;
      var at = bl.at;
      if(bl.frames && bl.frames.length){ var k = Math.round(tb * env.fps) - Math.ceil(bl.a * env.fps - 1e-9); at = bl.frames[Math.max(0, Math.min(bl.frames.length - 1, k))]; }
      bulge(ctx, env, at[0], at[1], at[2], at[3]);
    });
    (F.minis || []).forEach(function(m){                   /* black, then a small frame growing back, getting brighter */
      var ba = m[0], sa = m[1], ea = m[2], M = F.mini;
      if(ba <= tb && tb < sa){ ctx.fillStyle = "#000"; ctx.fillRect(0, 0, W, H); }
      else if(sa <= tb && tb < ea){ mini(ctx, env, M.start_scale + (1 - M.start_scale) * (tb - sa) / (ea - sa)); darken(ctx, env, Math.min(1, M.start_brightness + M.brighten_per_second * (tb - sa))); }
    });
    if(F.endshrink){                                       /* the end: shrink and darken, or hard steps down */
      var ea2 = F.endshrink[0], eb = F.endshrink[1];
      if(tb >= ea2 && F.endshrink[2] === "steps"){ var S = F.steps, sc = S[Math.min(S.length - 1, Math.floor((tb - ea2) / Math.max(1e-3, eb - ea2) * S.length + 1e-6))]; if(sc < 1) mini(ctx, env, sc); }
      else if(tb >= ea2){ var kk = Math.min(1, (tb - ea2) / (eb - ea2)); mini(ctx, env, 1 - (1 - F.ends.scale) * kk); darken(ctx, env, 1 - F.ends.darken * kk); }
    }
    (F.stickers || []).forEach(function(st){               /* stickers pop in with a wobble, shrink out (tt_pass.py sticker) */
      if(tb < st.a || tb >= st.b) return;
      var m = env.media[st.file]; if(!m) return;
      var iw = m.naturalWidth || m.videoWidth, ih = m.naturalHeight || m.videoHeight; if(!iw) return;
      var C = F.sticker, k = tb - st.a, dur = st.b - st.a;
      var sc = k < 0.5 ? 1 + C.pop * Math.exp(-k * 9) * Math.cos(k * 28) : 1;
      if(dur - k < C.out_seconds) sc *= Math.max(0.01, (dur - k) / C.out_seconds);
      var ang = st.wobble * Math.sin(k * 14) * Math.exp(-k * 1.2);
      var cs = Math.max(W / iw, H / ih), cw = W / cs, ch = H / cs;          /* the export first fits the picture to the frame's shape */
      var w0 = Math.floor(W * st.w), h0 = Math.floor(H * w0 / W), sw = Math.max(2, Math.floor(w0 * sc)), sh = Math.max(2, Math.floor(h0 * sc));
      var x0 = Math.floor(st.cx * W - sw / 2), y0 = Math.floor(st.cy * H - sh / 2);
      ctx.save(); ctx.translate(x0 + sw / 2, y0 + sh / 2); ctx.rotate(-ang * Math.PI / 180);
      ctx.drawImage(m, (iw - cw) / 2, (ih - ch) / 2, cw, ch, -sw / 2, -sh / 2, sw, sh); ctx.restore();
    });
    (F.wordcaps || []).forEach(function(wc){               /* one-word captions: still in the middle, or popping (and maybe spinning) */
      if(tb < wc.a || tb >= wc.b) return;
      var im = env.capImages[wc.png]; if(!im || !im.complete) return;
      if(wc.one){ ctx.drawImage(im, wc.x, wc.y); return; }
      var k = tb - wc.a, P = F.word, sc = 1 + (k < P.pop_seconds ? P.pop * Math.exp(-k * 14) * Math.cos(k * 30) : 0), ang = wc.spin ? wc.spin * k / (wc.b - wc.a) : 0;
      ctx.save(); ctx.beginPath(); ctx.rect(wc.x, wc.y, wc.w, wc.h); ctx.clip();            /* the export keeps it inside its own box */
      ctx.translate(wc.x + wc.w / 2, wc.y + wc.h / 2); ctx.rotate(-ang * Math.PI / 180); ctx.scale(sc, sc);
      ctx.drawImage(im, -wc.w / 2, -wc.h / 2); ctx.restore();
    });
    (F.runwords || []).forEach(function(r){                /* running words: the export's own word picture */
      if(tb < r.a || tb >= r.b) return;
      var im = env.capImages[r.png]; if(im && im.complete) ctx.drawImage(im, r.x, r.y, r.w, r.h);
    });
    if(F.fadeout && tb >= F.fadeout[0]){
      var k2 = Math.max(0, 1 - (tb - F.fadeout[0]) / (F.fadeout[1] - F.fadeout[0]));
      if(k2 < 1){ ctx.fillStyle = "rgba(0,0,0," + (1 - k2) + ")"; ctx.fillRect(0, 0, env.W, env.H); }
    }
  }
  /* the cut-timeline second shown at second t of the finished video: a freeze holds one frame and pushes the rest later */
  /* The base second (the cut timeline, where effects are timed) shown at second t of the finished video. Works out the
     export's own frame list (tt_pass.py): each base frame is written once, or more or fewer times inside a speed change
     (one running sum, the same as the sound), then held for a freeze. Worked out once per model, as far as needed. */
  function rnd(x){ var r = Math.round(x); return Math.abs(x - Math.floor(x) - 0.5) < 1e-9 && r % 2 ? r - 1 : r; }   /* Python's round */
  function aout(sp, t){ var e = 0; sp.forEach(function(s){ if(t >= s[1]) e += (s[1] - s[0]) * (1 / s[2] - 1); else if(t > s[0]) e += (t - s[0]) * (1 / s[2] - 1); }); return t + e; }
  function baseAt(env, t){
    var fps = env.fps, o = Math.round(t * fps), M = env._out;
    if(!M){
      var F = env.finish || {}, frz = {};
      (F.freezes || []).forEach(function(z){ frz[rnd(z[0] * fps)] = z[1]; });
      M = env._out = {map: [], i: -1, emit: 0, sp: F.speeds || [], frz: frz};
    }
    while(M.map.length <= o && M.i < 5e5){
      var i = ++M.i, n = 1, k;
      if(M.sp.length){ var tgt = rnd(aout(M.sp, (i + 1) / fps) * fps); n = Math.max(0, tgt - M.emit); M.emit += n; }
      for(k = 0; k < n; k++) M.map.push(i);
      for(k = 0; k < (M.frz[i] || 0); k++) M.map.push(i);
    }
    return (o < M.map.length ? M.map[o] : M.map[M.map.length - 1] || 0) / fps;
  }
  /* the base second's speed change, if any: [a, b, factor, "shift" | "keep"] */
  function speedAt(env, tb){ return ((env.finish || {}).speeds || []).filter(function(s){ return s[0] <= tb && tb < s[1]; })[0] || null; }
  /* a hard cut (all sound off) at this base second? */
  function hardcut(env, tb){ return ((env.finish || {}).hardcuts || []).some(function(h){ return h[0] <= tb && tb < h[1]; }); }
  /* how much longer the freezes and speed changes make the video */
  function extra(env){
    var F = env.finish || {};
    return (F.freezes || []).reduce(function(s, z){ return s + z[1] / env.fps; }, 0) + (F.speeds || []).reduce(function(s, z){ return s + (z[1] - z[0]) * (1 / z[2] - 1); }, 0);
  }

  /* one frame of the finished video at second t: the picture, the captions, every effect in the export's order, then the
     last step. Everything inside is drawn at the cut-timeline second (freezes hold it). */
  function frame(ctx, env, t, src, sw, sh, part){
    if(part === 2) return finish(ctx, env, baseAt(env, t), 2);
    var tb = baseAt(env, t), X = insertAt(env, tb);
    if(X.ins){                                              /* a clip with its own sound: full screen, the video waits */
      var m = env.media[X.ins.file], iw = m && m.videoWidth, ih = m && m.videoHeight;
      ctx.fillStyle = "#000"; ctx.fillRect(0, 0, env.W, env.H);
      if(iw && ih){ var s = Math.max(env.W / iw, env.H / ih), cw = env.W / s, ch = env.H / s; ctx.drawImage(m, (iw - cw) / 2, (ih - ch) / 2, cw, ch, 0, 0, env.W, env.H); }
    } else {
      if((env.finish || {}).crop) env._rt = recAt(env, t);
      base(ctx, env, src, sw, sh);
      captions(ctx, env, X.c);
      (env.items || []).forEach(function(it){ var e = EFFECTS[it.fx]; if(e && !(env.hideRef && it.ref === env.hideRef)) e.draw(ctx, it, X.c, env); });   /* hideRef: being moved by a finger (the page draws it) */
    }
    finish(ctx, env, tb, part);
  }
  /* the effects that cut out the person, at second t of the finished video: [{i (their place in fx.json's custom list), a, b}] */
  function cutoutsAt(env, t){ var tb = baseAt(env, t); return ((env.finish || {}).custom || []).filter(function(x){ return x.cutout && x.a <= tb && tb < x.b; }); }
  /* Clips with their own sound (gags.py): the export cuts the video at each clip's second, plays the clip, then goes on.
     The effects pass (fx.json) runs after, on that longer video. For a second p of it: the clip and the second inside
     it, or the second c of the cut video (where pictures and captions are timed). */
  function insertAt(env, p){
    var I = (env.finish || {}).inserts || [], shift = 0;
    for(var i = 0; i < I.length; i++){
      var at = I[i].at + shift;
      if(p < at) break;
      if(p < at + I[i].dur) return {ins: I[i], k: p - at};
      shift += I[i].dur;
    }
    return {c: p - shift};
  }
  /* the recording's second for second t of the finished video (null inside a clip with its own sound), from the kept
     ranges the export cuts by; undefined when the model has no kept ranges */
  function recAt(env, t){
    var keep = (env.finish || {}).keep; if(!keep || !keep.length) return undefined;
    var X = insertAt(env, baseAt(env, t)); if(X.ins) return null;
    var done = 0;
    for(var i = 0; i < keep.length; i++){ var d = keep[i][1] - keep[i][0]; if(X.c < done + d) return keep[i][0] + (X.c - done); done += d; }
    return keep[keep.length - 1][1];
  }
  /* how many frames the finished video has (cut video + clips with sound + freezes and speed changes) */
  function frames(env){
    var F = env.finish || {}, keep = F.keep || [], cut = keep.reduce(function(s, k){ return s + k[1] - k[0]; }, 0);
    var ins = (F.inserts || []).reduce(function(s, x){ return s + x.dur; }, 0);
    return Math.round((cut + ins + extra(env)) * env.fps);
  }
  /* get every clip on its right frame for second t of the finished video (a promise) */
  function prepareAt(env, t){
    var X = insertAt(env, baseAt(env, t));
    if(!X.ins) return prepare(env, X.c);
    var v = env.media[X.ins.file], want = X.ins.src + Math.floor(X.k * env.fps + 1e-6) / env.fps + 0.001;
    if(!v || Math.abs(v.currentTime - want) < 0.001) return Promise.resolve();
    return new Promise(function(ok){ var d = false; v.onseeked = function(){ if(!d){ d = true; ok(); } }; v.currentTime = want; setTimeout(function(){ if(!d){ d = true; ok(); } }, 2000); });
  }
  /* the recording's second for a second of the edited timeline (segments: [[t0, t1, src0, src1], ...]) */
  function sourceAt(segments, t){
    for(var i = 0; i < segments.length; i++){ var g = segments[i]; if(t >= g[0] && t < g[1]) return g[3] > g[2] ? g[2] + (t - g[0]) * (g[3] - g[2]) / (g[1] - g[0]) : g[2]; }
    var l = segments[segments.length - 1]; return l ? l[3] : 0;
  }
  function env(model, images){
    var tmp = document.createElement("canvas"); tmp.width = model.w; tmp.height = model.h;
    return {W: model.w, H: model.h, fps: model.fps, items: model.items, captions: model.captions || [], finish: model.finish || {}, images: images || {}, media: {}, capImages: {}, tmp: tmp};
  }
  window.PEEngine = {EFFECTS: EFFECTS, define: define, frame: frame, sourceAt: sourceAt, env: env, prepare: prepare, loadMedia: loadMedia, baseAt: baseAt, extra: extra, speedAt: speedAt, hardcut: hardcut, pngsOf: pngsOf, insertAt: insertAt, recAt: recAt, cutoutsAt: cutoutsAt, frames: frames, prepareAt: prepareAt, Reader: Reader};
})();
