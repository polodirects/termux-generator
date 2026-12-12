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

  /* the picture itself, fitted into the frame with black bars, like the export's base (scale down, pad) */
  function base(ctx, env, src, sw, sh){
    ctx.fillStyle = "#000"; ctx.fillRect(0, 0, env.W, env.H);
    if(!src || !sw || !sh) return;
    var s = Math.min(env.W / sw, env.H / sh), w = sw * s, h = sh * s;
    ctx.drawImage(src, (env.W - w) / 2, (env.H - h) / 2, w, h);
  }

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
  }});

  /* ---- TEXT POP and SLAM (gags.py text_pop_frames): the export's own text picture, the export's own scale per frame ---- */
  define("textpop", {name: "Text", row: "text", draw: function(ctx, it, t, env){
    if(t < it.a || t > it.end) return;
    var img = env.images[it.png]; if(!img || !img.complete) return;
    if(it.dim != null){ ctx.fillStyle = "rgba(0,0,0," + (1 - it.dim) + ")"; ctx.fillRect(0, 0, env.W, env.H); }
    var i = Math.min(it.scales.length - 1, Math.max(0, Math.floor((t - it.a) * env.fps + 1e-6))), sc = it.scales[i];
    var w = Math.max(1, Math.round(it.w * sc)), h = Math.max(1, Math.round(it.h * sc));
    ctx.drawImage(img, Math.floor((env.W - w) / 2), Math.round(it.y * env.H - h / 2), w, h);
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
      ctx.drawImage(m, sx + (sw - cw) / 2, sy + (sh - ch) / 2, cw, ch, 0, 0, W, H); return;
    }
    if(it.kind === "box"){
      var bw = Math.max(2, Math.round(W * it.box[2] / 2) * 2), s2 = Math.min(bw / sw, H / sh);
      w = Math.floor(sw * s2 / 2) * 2; h = Math.floor(sh * s2 / 2) * 2; x = it.box[0] * W - w / 2; y = it.box[1] * H - h / 2;
    } else {
      var s3 = Math.min(it.maxw / sw, it.maxh / sh); w = Math.round(sw * s3); h = Math.round(sh * s3);
      if(it.slide === "edge"){
        var xt = it.cx * W - w / 2, st = it.cx <= 0.5 ? -w : W; y = it.cy * H - h / 2;
        x = t < A + SL ? st + (xt - st) * (1 - Math.pow(1 - (t - A) / SL, 2)) : t > E - SL ? xt + (st - xt) * Math.pow((t - (E - SL)) / SL, 2) : xt;
      } else if(it.slide === "across"){
        var c = (W - w) / 2; y = (H - h) / 2;
        x = t < A + SL ? -w + (c + w) * (1 - Math.pow(1 - (t - A) / SL, 2)) : t > E - SL ? c + (W - c) * Math.pow((t - (E - SL)) / SL, 2) : c;
      } else { x = (W - w) / 2; y = (H - h) / 2; }
    }
    ctx.drawImage(m, sx, sy, sw, sh, Math.round(x), Math.round(y), w, h);
  }});

  /* the clips that show at second t, put on their own right second (a promise: the frame is drawn after it) */
  function prepare(env, t){
    var waits = [];
    (env.items || []).forEach(function(it){
      if(it.fx !== "media" || it.photo || t < it.a || t > it.end) return;
      var v = env.media[it.file]; if(!v) return;
      var want = it.src + (t - it.a);
      if(Math.abs(v.currentTime - want) < 0.001) return;
      waits.push(new Promise(function(ok){ var d = false; v.onseeked = function(){ if(!d){ d = true; ok(); } }; v.currentTime = want; setTimeout(function(){ if(!d){ d = true; ok(); } }, 2000); }));
    });
    return Promise.all(waits);
  }
  /* load every picture and clip the model uses: urlOf(file) gives the address to load it from */
  function loadMedia(env, urlOf, capUrl){
    var seen = {}, waits = [];
    (env.captions || []).forEach(function(c){
      var im = new Image(); env.capImages[c.png] = im;
      waits.push(new Promise(function(ok){ im.onload = im.onerror = ok; setTimeout(ok, 30000); }));
      im.src = capUrl ? capUrl(c.png) : c.png;
    });
    (env.items || []).forEach(function(it){
      if(it.fx !== "media" || seen[it.file]) return; seen[it.file] = 1;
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
  function finish(ctx, env, tb){
    var F = env.finish || {}, i = Math.round(tb * env.fps);
    (F.shakes || []).forEach(function(moves){
      for(var k = 0; k < moves.length; k++){
        if(moves[k][0] !== i) continue;
        var m = moves[k], c = env.tmp, g = c.getContext("2d"); g.clearRect(0, 0, env.W, env.H); g.drawImage(ctx.canvas, 0, 0);
        ctx.save(); ctx.translate(env.W / 2 + m[1], env.H / 2 + m[2]); ctx.rotate(-m[3] * Math.PI / 180);   /* OpenCV's angle turns the other way */
        ctx.scale(F.shake_zoom, F.shake_zoom); ctx.drawImage(c, -env.W / 2, -env.H / 2); ctx.restore(); break;
      }
    });
    if(F.fadeout && tb >= F.fadeout[0]){
      var k2 = Math.max(0, 1 - (tb - F.fadeout[0]) / (F.fadeout[1] - F.fadeout[0]));
      if(k2 < 1){ ctx.fillStyle = "rgba(0,0,0," + (1 - k2) + ")"; ctx.fillRect(0, 0, env.W, env.H); }
    }
  }
  /* the cut-timeline second shown at second t of the finished video: a freeze holds one frame and pushes the rest later */
  function baseAt(env, t){
    var fr = Math.round(t * env.fps), list = ((env.finish || {}).freezes || []).map(function(z){ return [Math.round(z[0] * env.fps), z[1]]; }).sort(function(a, b){ return a[0] - b[0]; });
    for(var k = 0; k < list.length; k++){
      var at = list[k][0], n = list[k][1];
      if(fr <= at) break;
      if(fr <= at + n) return at / env.fps;           /* inside the hold: the held frame */
      fr -= n;
    }
    return fr / env.fps;
  }
  /* how much longer the freezes make the video */
  function extra(env){ return ((env.finish || {}).freezes || []).reduce(function(s, z){ return s + z[1] / env.fps; }, 0); }

  /* one frame of the finished video at second t: the picture, the captions, every effect in the export's order, then the
     last step. Everything inside is drawn at the cut-timeline second (freezes hold it). */
  function frame(ctx, env, t, src, sw, sh){
    var tb = baseAt(env, t);
    base(ctx, env, src, sw, sh);
    captions(ctx, env, tb);
    (env.items || []).forEach(function(it){ var e = EFFECTS[it.fx]; if(e) e.draw(ctx, it, tb, env); });
    finish(ctx, env, tb);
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
  window.PEEngine = {EFFECTS: EFFECTS, define: define, frame: frame, sourceAt: sourceAt, env: env, prepare: prepare, loadMedia: loadMedia, baseAt: baseAt, extra: extra};
})();
