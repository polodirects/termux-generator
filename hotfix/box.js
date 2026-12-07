/* Whatever the hidden chat is waiting on, on every screen of the app: a banner at the top that opens a card.
   Used by home.html and review.html. The words come from box.py. */
(function(){
  var send = window.fetch.bind(window), now = null, busy = false, bar, sheet;
  function lang(){ var l = null; try{ l = localStorage.getItem("pd-lang"); }catch(e){} return (l || navigator.language || "").indexOf("es") === 0 ? "es" : "en"; }
  function P(en, es){ return lang() === "es" ? es : en; }
  function el(tag, css, text){ var e = document.createElement(tag); e.style.cssText = css; if(text) e.textContent = text; return e; }
  var FONT = "font-family: Inter, system-ui, sans-serif; box-sizing: border-box;";
  function build(){
    bar = el("button", FONT + "position: fixed; top: 0; left: 0; right: 0; z-index: 2147483000; height: 56px; border: 0; background: #F5B14A; color: #2A1A00; font-size: 15px; font-weight: 800; padding: 0 16px;");
    bar.id = "boxbar"; bar.hidden = true; bar.onclick = open;
    sheet = el("div", FONT + "position: fixed; inset: 0; z-index: 2147483001; background: rgba(0,0,0,0.7); display: none; align-items: flex-end; justify-content: center; color: #F2F3F5;");
    sheet.id = "boxcard"; sheet.setAttribute("role", "dialog");
    sheet.onclick = function(e){ if(e.target === sheet) close(); };
    document.body.appendChild(bar); document.body.appendChild(sheet);
    document.head.appendChild(el("style", "", ROOM));
  }
  /* the banner takes its own room at the top, so it never hides a screen's back button */
  var ROOM = "html.pd-boxed body{padding-top:56px}html.pd-boxed .screen{height:calc(100vh - 56px);height:calc(100dvh - 56px)}";
  function room(on){ document.documentElement.classList.toggle("pd-boxed", on); }
  function close(){ sheet.style.display = "none"; sheet.innerHTML = ""; }
  function open(){
    if(!now) return;
    var c = now, card = el("div", "width: 100%; max-width: 480px; max-height: 88%; overflow-y: auto; background: #121416; border-top: 1px solid #F5B14A; border-radius: 24px 24px 0 0; padding: 20px 18px 26px; display: flex; flex-direction: column; gap: 12px; box-sizing: border-box;");
    card.appendChild(el("div", "font-size: 12px; font-weight: 700; letter-spacing: 0.6px; color: #F5B14A;", P("NEEDS YOU", "TE ESPERA")));
    card.appendChild(el("div", "font-size: 17px; font-weight: 700; line-height: 1.45; overflow-wrap: anywhere;", P(c.en, c.es)));
    if(c.why) card.appendChild(el("div", "font-size: 14px; line-height: 1.5; color: #C9CBD1; overflow-wrap: anywhere;", P("Why: ", "Por qué: ") + c.why));
    (c.rows || []).forEach(function(r){
      var line = el("div", "font-size: 14px; line-height: 1.45; overflow-wrap: anywhere;");
      line.appendChild(el("div", "font-size: 11px; font-weight: 700; letter-spacing: 0.6px; color: #7AD9B6; text-transform: uppercase;", P(r[0], r[1])));
      line.appendChild(el("div", "color: #F2F3F5; white-space: pre-line;", r[2])); line.className = "storyrow"; card.appendChild(line);
    });
    c.buttons.forEach(function(x){
      var b = el("button", FONT + "min-height: 54px; flex-shrink: 0; border-radius: 18px; padding: 8px 16px; font-size: 16px; font-weight: 700; overflow-wrap: anywhere; border: " + (x.main ? "0" : "1px solid #2E3438") + "; background: " + (x.main ? "#2FB58A" : "transparent") + "; color: " + (x.main ? "#04231A" : "#F2F3F5") + ";", P(x.en, x.es));
      if(x.does) b.appendChild(el("div", "font-size: 13px; font-weight: 400; opacity: 0.8; margin-top: 3px;", x.does));
      b.setAttribute("data-box", x.value);
      b.onclick = function(){ if(c.story && x.value === "fix") return fixBox(card, c, b); choose(c, x.value); };
      card.appendChild(b);
    });
    var later = el("button", FONT + "min-height: 44px; border: 0; background: transparent; color: #9A9CA5; font-size: 14px; font-weight: 600;", P("Not now", "Ahora no"));
    later.onclick = close; card.appendChild(later);
    var said = el("div", "font-size: 13px; color: #F5B14A; text-align: center;"); said.id = "boxsaid"; card.appendChild(said);
    sheet.innerHTML = ""; sheet.appendChild(card); sheet.style.display = "flex";
  }
  /* "Fix it": one text box */
  function fixBox(card, c, button_){
    if(document.getElementById("fixtext")) return document.getElementById("fixtext").focus();
    var t = el("textarea", FONT + "min-height: 84px; flex-shrink: 0; border-radius: 14px; border: 1px solid #2E3438; background: #1F2224; color: #F2F3F5; padding: 10px 12px; font-size: 15px;");
    t.id = "fixtext"; t.maxLength = 300; t.placeholder = P("What should be different?", "¿Qué debe cambiar?"); t.setAttribute("aria-label", t.placeholder);
    var go = el("button", FONT + "min-height: 50px; flex-shrink: 0; border-radius: 18px; border: 0; background: #2FB58A; color: #04231A; font-size: 16px; font-weight: 700;", P("Send", "Enviar"));
    go.id = "fixsend"; go.onclick = function(){ if(t.value.trim()) choose(c, "fix", t.value.trim()); else t.focus(); };
    card.insertBefore(t, button_.nextSibling); card.insertBefore(go, t.nextSibling); t.focus();
  }
  function choose(c, value, text){
    if(busy) return;
    busy = true; document.getElementById("boxsaid").textContent = P("Sending…", "Enviando…");
    if(value === "signin" && window.pdSignIn){ busy = false; close(); send("/api/box", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({id:c.id, choice:value})}); now = null; bar.hidden = true; room(false); return window.pdSignIn(); }
    if(value === "signin"){ location.href = "/#signin"; return; }
    var path = c.story ? "/api/story" : c.ask ? "/api/answer" : "/api/box";
    var body = c.story ? {video:c.story, answer:value, text:text || "", lang:lang(), rid:(c.id + value + (text || "").length).slice(0, 60)} : c.ask ? {id:c.ask, choice:value, lang:lang()} : {id:c.id, choice:value};
    send(path, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)})
      .then(function(r){ return r.json(); }).then(function(r){
        busy = false;
        if(r.ok && r.again){ now = null; return check(true, true); }          /* the same card, with the new hook */
        if(r.ok){ now = null; bar.hidden = true; room(false); close(); return setTimeout(check, 2500); }
        document.getElementById("boxsaid").textContent = P("That didn't go through. Try again.", "No llegó. Intenta otra vez.");
        check(true);
      }).catch(function(){ busy = false; var s = document.getElementById("boxsaid"); if(s) s.textContent = P("I can't reach your editor. Try again.", "No encuentro tu editor. Intenta otra vez."); });
  }
  function check(force, show){
    return send("/api/box" + (force === true ? "?force=1" : ""), {cache:"no-store"}).then(function(r){ return r.json(); }).then(function(d){
      var next = d.box || null, changed = (next && next.id) !== (now && now.id);
      now = next;
      bar.hidden = !now; room(!!now);
      if(now) bar.textContent = now.story ? P("Check your story · Tap to see it", "Revisa tu historia · Toca para verla") : P("Your editor is waiting for you · Tap to answer", "Tu editor te espera · Toca para contestar");
      if(!now) close(); else if(show || (changed && (sheet.style.display === "flex" || now.story))) open();
    }).catch(function(){});
  }
  function start(){
    build(); check();
    setInterval(function(){ if(!document.hidden && !busy) check(); }, 3000);
    document.addEventListener("visibilitychange", function(){ if(!document.hidden) check(); });
    /* a message that could not be delivered: show at once what the editor is waiting on */
    window.fetch = function(url, opt){
      return send(url, opt).then(function(r){
        if(opt && opt.method === "POST" && String(url).indexOf("/api/box") !== 0)
          r.clone().json().then(function(j){ if(j && (j.why === "waiting" || j.why === "not_sent")) check(true, true); }).catch(function(){});
        return r;
      });
    };
  }
  if(!/[?&]demo=/.test(location.search)) start();
})();
