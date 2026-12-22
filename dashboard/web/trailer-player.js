// No third-party script runs in Studio. Only the active title gets a cross-origin player.
const sites = {YouTube:"https://www.youtube-nocookie.com", Vimeo:"https://player.vimeo.com"};
export const trailerOptions = {autoplay:["all", "vimeo", "off"], delay:["5", "10", "15", "30"],
  language:["browser", "original", "en"], sound:["muted", "sound"]};
const defaults = {autoplay:"all", delay:"10", language:"browser", sound:"muted"};
const preferenceKey = "curata.trailers.v1";
const motion = matchMedia("(prefers-reduced-motion: reduce)");
export const trailerLanguage = (/^[a-z]{2}(?:-|$)/i.test(navigator.language) ?
  navigator.language.slice(0, 2).toLowerCase() : "en");

let temporaryPreferences;
export function trailerPreferences() {
  if (temporaryPreferences) return temporaryPreferences;
  let saved;
  try { saved = JSON.parse(localStorage.getItem(preferenceKey)); } catch { /* Storage can be disabled. */ }
  return Object.fromEntries(Object.entries(trailerOptions).map(([name, choices]) =>
    [name, choices.includes(saved?.[name]) ? saved[name] : defaults[name]]));
}

export function saveTrailerPreference(key, value) {
  if (!Object.hasOwn(trailerOptions, key) || !trailerOptions[key].includes(value)) return false;
  const next = {...trailerPreferences(), [key]:value};
  try {
    localStorage.setItem(preferenceKey, JSON.stringify(next));
    temporaryPreferences = null;
    return true;
  } catch {
    temporaryPreferences = next;
    return false;
  }
}

function valid(video) {
  return typeof video?.key === "string" && /^[a-z]{2}$/.test(video.language) &&
    ((video.site === "YouTube" && /^[a-zA-Z0-9_-]{11}$/.test(video.key)) ||
     (video.site === "Vimeo" && /^[1-9][0-9]{4,11}$/.test(video.key)));
}

function player(video, muted, host, events) {
  const yt = video.site === "YouTube", origin = sites[video.site];
  const url = new URL((yt ? "/embed/" : "/video/") + video.key, origin);
  url.search = new URLSearchParams(yt ?
    {enablejsapi:1, origin:location.origin, playsinline:1, controls:1, rel:0} :
    {dnt:1, playsinline:1, muted:muted ? 1 : 0}).toString();
  const frame = document.createElement("iframe");
  frame.title = "Trailer on " + video.site;
  frame.allow = "autoplay; fullscreen; encrypted-media; picture-in-picture";
  frame.referrerPolicy = "origin";
  frame.src = url.href;
  let ready = false, started = false, requested = false, observed = false, closed = false, blocked = false;
  let buffering = false;
  const send = message => frame.contentWindow?.postMessage(JSON.stringify(message), origin);
  const command = (func, ...args) => send({event:"command", func, args});
  const visible = () => observed && !document.hidden && host.isConnected && !closed;
  function start() {
    if (!ready || requested || !visible()) return;
    requested = true;
    if (yt) {
      if (muted) command("mute");
      command("playVideo");
    } else send({method:"play"});
  }
  function onMessage(event) {
    if (closed || event.source !== frame.contentWindow || event.origin !== origin) return;
    let m;
    try { m = typeof event.data === "string" ? JSON.parse(event.data) : event.data; }
    catch { return; }
    if (!m || typeof m !== "object") return;
    if (!ready && (yt ? m.event === "onReady" || m.event === "initialDelivery" :
        m.event === "ready" || m.method === "ping")) {
      ready = true;
      clearInterval(hello);
      if (yt) {
        for (const name of ["onStateChange","onError","onAutoplayBlocked"])
          command("addEventListener", name);
      } else {
        for (const value of ["playing","timeupdate","ended","error"]) send({method:"addEventListener", value});
      }
      start();
    }
    if (yt ? m.event === "onError" : m.event === "error" && m.data?.name !== "NotAllowedError") {
      events.failed();
      return;
    }
    const state = m.event === "onStateChange" ? m.info : m.info?.playerState;
    if (yt ? m.event === "onAutoplayBlocked" : m.event === "error") {
      blocked = true;
      events.prompt();
    }
    if (!yt && m.event === "playing") buffering = true;
    if (!started && (yt ? state === 1 :
        m.event === "timeupdate" && m.data?.seconds > 0)) {
      started = true;
      clearTimeout(deadline);
      events.playing();
    } else if (started && (yt ? state === 0 : m.event === "ended")) events.ended();
  }
  // Wait for both readiness and a visible player. No hidden preload or automatic second player.
  const observer = new IntersectionObserver(entries => {
    observed = entries.at(-1).intersectionRatio > .5;
    start();
  }, {threshold:[0, .51, 1]});
  window.addEventListener("message", onMessage);
  host.replaceChildren(frame);
  observer.observe(frame);
  const hello = setInterval(() => send(yt ? {event:"listening", id:"curata", channel:"widget"} :
    {method:"ping"}), 300);
  const deadline = setTimeout(() => {
    if (closed || started) return;
    if (!ready || (buffering && !blocked)) events.failed();
    else if (!blocked) events.prompt();
  }, 14000);
  return () => {
    closed = true;
    clearInterval(hello);
    clearTimeout(deadline);
    observer.disconnect();
    window.removeEventListener("message", onMessage);
    frame.remove();
  };
}

const icon = path => '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
  'stroke-linecap="round" stroke-linejoin="round" stroke-width="1.75" aria-hidden="true"><path d="' + path + '"/></svg>';
const playIcon = icon("M6 4l13 8-13 8z");
const cancelIcon = icon("M6 6l12 12M6 18L18 6");
const backIcon = icon("M5 9l7 7 7-7");

export function attachTrailers(dialog, data, engaged) {
  const videos = Array.isArray(data.trailers) ? data.trailers.filter(valid) : [];
  if (!videos.length || !dialog.open) return;
  const get = selector => dialog.querySelector(selector);
  const content = get(".td-content"), header = get("header");
  const pref = trailerPreferences();
  const tool = document.createElement("div");
  tool.className = "tr-tools";
  tool.innerHTML = '<span class="tr-source"></span><div class="tr-pair"><button type="button" data-play>' + playIcon +
    '<span></span></button><button type="button" data-cancel aria-label="Cancel trailer countdown" ' +
    'title="Cancel trailer countdown">' + cancelIcon + '</button></div>' +
    '<button type="button" data-back hidden>' + backIcon + 'Back to details</button>';
  header.insertBefore(tool, get(".td-close"));
  content.insertAdjacentHTML("afterbegin",
    '<div class="tr-stage"><div><div class="tr-video"></div></div></div>' +
    '<div role="status" class="tr-status"></div>');
  const box = get(".tr-video"), message = get(".tr-status");
  const play = get("[data-play]"), stop = get("[data-cancel]"), back = get("[data-back]");
  const group = get(".tr-pair");
  const controller = new AbortController();
  const listen = (el, name, fn) => el.addEventListener(name, fn, {signal:controller.signal});
  let ticking, opening, dispose, selected, previousScroll = 0, playing = false, cancelled = false;
  function choose() {
    const language = pref.language === "original" ? data.originalLanguage :
      pref.language === "browser" ? trailerLanguage : "en";
    const matches = videos.filter(v => v.language === language);
    const pool = matches.length ? matches : videos.filter(v => v.language === videos[0].language);
    return pool.find(v => v.site === "Vimeo") || pool[0];
  }
  function label(seconds) {
    play.querySelector("span").textContent = seconds ? "Trailer in " + seconds + "s" : "Play trailer";
    get(".tr-source").textContent = selected.site;
    play.title = "Play trailer on " + selected.site + (selected.site === "YouTube" ? " (may show ads)" : "");
    play.setAttribute("aria-label", play.title);
    stop.hidden = !seconds;
  }
  function cancel() {
    clearInterval(ticking);
    ticking = null;
    label(0);
  }
  function countdown() {
    selected = choose();
    cancel();
    message.textContent = "";
    if (cancelled || engaged || document.hidden || motion.matches || navigator.connection?.saveData ||
        pref.autoplay === "off" || (pref.autoplay === "vimeo" && selected.site !== "Vimeo")) return;
    const end = performance.now() + Number(pref.delay) * 1000;
    label(pref.delay);
    let shown = Number(pref.delay);
    ticking = setInterval(() => {
      if (!dialog.open || document.hidden) return cancel();
      const left = Math.ceil((end - performance.now()) / 1000);
      if (left <= 0) start(false);
      else if (left !== shown) {
        shown = left;
        label(left);
      }
    }, 250);
  }
  function stopPlayer() {
    clearTimeout(opening);
    dispose?.();
    dispose = null;
  }
  function finish(error = false) {
    if (!playing) return;
    playing = false;
    stopPlayer();
    box.replaceChildren();
    dialog.classList.remove("tr-wide");
    group.hidden = false;
    back.hidden = true;
    message.textContent = "";
    if (error) {
      const other = videos.find(v => v.site !== selected.site && v.language === selected.language);
      message.textContent = "This trailer couldn’t load on " + selected.site + "." +
        (other ? " You can try " + other.site + " instead." : " You can try again.");
      if (other) selected = other;
    }
    label(0);
    if (dialog.open) {
      play.focus({preventScroll:true});
      content.scrollTop = previousScroll;
    }
  }
  function start(manual) {
    if (!dialog.open || document.hidden || playing) return;
    cancel();
    playing = true;
    previousScroll = content.scrollTop;
    content.scrollTop = 0;
    message.textContent = "";
    group.hidden = true;
    back.hidden = false;
    box.textContent = "Opening " + selected.site + "…";
    dialog.classList.add("tr-wide");
    if (manual) back.focus({preventScroll:true});
    opening = setTimeout(() => {
      if (!dialog.open || document.hidden || !playing) return finish();
      if (box.clientWidth < 200 || box.clientHeight < 200) return finish(true);
      dispose = player(selected, pref.sound === "muted", box, {
        failed:() => finish(true), ended:() => finish(),
        prompt:() => { message.textContent = "Press play in the player if the trailer hasn’t started."; },
        playing:() => { message.textContent = ""; }
      });
    }, motion.matches ? 0 : 400);
  }
  listen(play, "click", () => start(true));
  listen(stop, "click", () => { cancelled = true; cancel(); play.focus({preventScroll:true}); });
  listen(back, "click", () => finish());
  listen(dialog, "cancel", e => {
    if (playing) {
      e.preventDefault();
      finish();
    }
  });
  const interrupt = () => { if (ticking) cancel(); };
  listen(content, "pointerdown", interrupt);
  listen(content, "focusin", interrupt);
  listen(content, "scroll", interrupt);
  listen(motion, "change", interrupt);
  const suspend = () => { interrupt(); finish(); };
  listen(document, "visibilitychange", () => { if (document.hidden) suspend(); });
  listen(window, "pagehide", suspend);
  listen(dialog, "close", () => {
    clearInterval(ticking);
    stopPlayer();
    controller.abort();
  });
  countdown();
}
