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

  /* one frame: the picture, then every effect in the export's order */
  function frame(ctx, env, t, src, sw, sh){
    base(ctx, env, src, sw, sh);
    (env.items || []).forEach(function(it){ var e = EFFECTS[it.fx]; if(e) e.draw(ctx, it, t, env); });
  }
  /* the recording's second for a second of the edited timeline (segments: [[t0, t1, src0, src1], ...]) */
  function sourceAt(segments, t){
    for(var i = 0; i < segments.length; i++){ var g = segments[i]; if(t >= g[0] && t < g[1]) return g[3] > g[2] ? g[2] + (t - g[0]) * (g[3] - g[2]) / (g[1] - g[0]) : g[2]; }
    var l = segments[segments.length - 1]; return l ? l[3] : 0;
  }
  function env(model, images){
    var tmp = document.createElement("canvas"); tmp.width = model.w; tmp.height = model.h;
    return {W: model.w, H: model.h, fps: model.fps, items: model.items, images: images || {}, tmp: tmp};
  }
  window.PEEngine = {EFFECTS: EFFECTS, define: define, frame: frame, sourceAt: sourceAt, env: env};
})();
