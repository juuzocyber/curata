// Shared by Homepage Studio and the protected local comparison.
import {attachTrailers, trailerLanguage} from "./trailer-player.js";
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;",
  ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const paths = {
  expand: "m6 9 6 6 6-6",
  close: "M6 6l12 12M6 18L18 6",
  more: "M7 10v11H3V10h4Zm0 0 5-8c3 0 3 2 2 7h5c2 0 3 1 2 4l-2 6c-.3 1-1 2-3 2H7",
  less: "M7 14V3H3v11h4Zm0 0 5 8c3 0 3-2 2-7h5c2 0 3-1 2-4l-2-6c-.3-1-1-2-3-2H7",
  watched: "M4 12l5 5L20 6",
  hide: "M3 3l18 18M10 5c5-1 9 2 12 7l-3 4M6 6C4 8 3 10 2 12c4 6 8 8 14 6M10 10a3 3 0 0 0 4 4",
  misplaced: "m3 7 9-5 9 5-9 5zM3 12l9 5 9-5M3 17l9 5m4-4 5 5m0-5-5 5",
  undo: "m9 5-6 6 6 6M4 11h10a6 6 0 0 1 6 6v2",
  feedback: "M3 4h18v13H9l-6 4zM7 9h10M7 13h6",
  star: "m12 2 3 6 7 1-5 5 1 7-6-3-6 3 1-7-5-5 7-1z",
};
const glyph = key => '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
  'stroke-linecap="round" stroke-linejoin="round" stroke-width="1.65" aria-hidden="true"><path d="' + paths[key] + '"/></svg>';
const choices = {
  more: ["More like this", "Similar titles will get a boost in personal recommendations."],
  less: ["Not interested", "This title will stay out of recommendations. Similar titles will appear less often."],
  watched: ["Already watched", "Curata will skip this title. Your tracker stays unchanged."],
  hide: ["Hide permanently", "Curata will hide this title from recommendations until you undo it."],
  misplaced: ["Doesn’t belong here", "Curata will skip this title on this shelf only, even when it rotates."],
};
const close = '<button type="button" class="td-close" aria-label="Close" autofocus>' + glyph("close") + '</button>';
function modal(opener, label) {
  const d = document.createElement("dialog");
  d.className = "curata-title";
  d.setAttribute("aria-label", label);
  document.body.append(d);
  d.addEventListener("close", () => {
    d.remove();
    if (opener?.isConnected) opener.focus({preventScroll: true});
  }, {once:true});
  d.addEventListener("click", e => {
    if (e.target.closest(".td-close")) d.close();
  });
  return d;
}

function reading(data) {
  const info = [data.year, data.key.startsWith("movie/") ? "Movie" : "Series"];
  if (data.runtime) info.push(data.runtime + (data.key.startsWith("movie/") ? " min" : " min / episode"));
  return '<div class="td-line">' + esc(info.filter(Boolean).join(" · ")) +
    (data.rating ? '<span title="' + esc(data.votes.toLocaleString()) + ' votes">' + glyph("star") +
      esc(data.rating.toFixed(1)) + ' TMDB</span>' : "") + '</div>' +
    '<div class="td-genres">' + data.genres.map(v => '<span>' + esc(v) + '</span>').join("") + '</div>';
}

function facts(data) {
  const rows = Object.entries(data.facts || {}).map(([label, value]) =>
    '<div><dt>' + esc(label) + '</dt><dd>' + esc(value) + '</dd></div>').join("");
  return rows ? '<dl class="td-facts">' + rows + '</dl>' : "";
}

function why(data) {
  const proof = data.proof.split(" · ").filter(v => v && !["Catalog classification", "Synopsis"].includes(v));
  const prefix = /^(Shared with |TMDB also recommends )/.test(data.proof) ? "" : "Matched on ";
  const line = proof.length ? '<p class="td-proof">' + prefix + esc(proof.join(" · ")) + '</p>' : "";
  return '<div class="td-why"><b>Why this pick?</b><p>' + esc(data.name) + '</p>' + line +
    (data.why ? '<p class="td-muted">' + esc(data.why) + '</p>' : "") + '</div>';
}

export function openTitle(opener, ref, caption, image, api, changed, privateReview = false) {
  const d = modal(opener, caption);
  const get = selector => d.querySelector(selector);
  d.innerHTML = '<header><span>Title details</span>' + close + '</header>' +
    '<div class="td-content"><div class="td-hero"><div class="td-poster"></div>' +
    '<div class="td-heading"><h2>' + esc(caption) + '</h2><div class="td-meta"></div></div>' +
    '<div class="td-description"><p class="td-synopsis" aria-live="polite"></p><div class="td-extra"></div></div></div>' +
    '<div class="td-context"></div>' +
    '<div class="td-reactions"></div><div class="td-message" role="status">Loading title details…</div></div>';
  if (image) {
    const img = image.cloneNode(false);
    img.removeAttribute("class");
    img.alt = "";
    img.loading = "eager";
    img.onerror = () => get(".td-poster")?.remove();
    get(".td-poster").append(img);
  } else get(".td-poster").remove();
  d.showModal();
  const status = get(".td-message");
  let engaged = false;
  for (const event of ["pointerdown", "focusin", "scroll"]) {
    get(".td-content").addEventListener(event, () => { engaged = true; }, {once:true});
  }
  let data, saved, working = false, previous;
  function message(text, failed = false) {
    status.classList.toggle("td-error", failed);
    status.textContent = text;
  }
  function selected(action) {
    const group = action === "misplaced" ? [action] :
      ["more", "less"].includes(action) ? ["more", "less"] : ["watched", "hide"];
    return saved.items.find(e => e.key === data.key && group.includes(e.action) &&
      e.shelf === (action === "misplaced" ? data.shelf : ""));
  }
  function reactions() {
    const area = get(".td-reactions");
    if (!get("[data-disclosure]")) {
      area.innerHTML = '<div class="td-tools"><button type="button" data-disclosure aria-expanded="false" ' +
        'aria-controls="td-actions">' + glyph("expand") + 'Shape your recommendations</button>' +
        '<button type="button" data-ledger>Saved feedback</button></div><div id="td-actions" hidden></div>';
    }
    get("#td-actions").innerHTML = '<div class="td-buttons">' +
      Object.entries(choices).map(([action, [label, hint]]) => {
        const active = selected(action)?.action === action;
        return '<button type="button" aria-pressed="' + active + '" title="' + esc(hint) + '" data-react="' + action +
          '">' + glyph(active ? "watched" : action) + label + '</button>';
      }).join("") + '</div><p class="td-muted">' + (data.manual ? 'Your handpicked collection stays as it is. ' : '') +
      '“Doesn’t belong here” affects only this shelf. ' +
      (privateReview ? 'Rebuild your homepage to see changes.' : 'Changes apply to new previews and rotations.') + '</p>';
  }
  function synopsis(loading = false) {
    const line = get(".td-synopsis");
    line.classList.toggle("td-muted", !data.synopsis);
    line.setAttribute("aria-busy", String(loading && !data.synopsis));
    line.textContent = data.synopsis || (loading ? "Loading synopsis…" : "Synopsis unavailable.");
  }
  async function loadSynopsis() {
    let extra;
    try {
      extra = await api("/api/titles/provider", {ticket:data.ticket, language:trailerLanguage});
    } catch {
      // Keep the local details and feedback usable when TMDB is unavailable.
      extra = {};
    }
    if (!d.open) return;
    Object.assign(data, extra);
    get(".td-meta").innerHTML = reading(data);
    synopsis();
    attachTrailers(d, data, engaged);
  }
  async function act(action, undo = false) {
    if (!data || working) return;
    const before = selected(action);
    const next = undo ? previous?.action : before?.action === action ? null : action;
    const scope = action === "misplaced" ? data.shelf : "";
    working = true;
    const buttons = get(".td-reactions");
    buttons.setAttribute("aria-busy", "true");
    message("Saving feedback…");
    try {
      saved = await api("/api/titles/feedback", {key:data.key, shelf:next ? data.shelf : scope,
        action:next || "undo", ...(!next ? {remove:action} : {}), ticket:data.ticket, revision:saved.revision});
      changed();
      if (!d.open) return;
      previous = before;
      reactions();
      message(next ? choices[next][1] : "Feedback removed.");
      if (!undo) status.insertAdjacentHTML("beforeend", '<button type="button" data-undo="' + action + '">Undo</button>');
      const focus = get("#td-actions").hidden ? get("[data-disclosure]") : get('[data-react="' + action + '"]');
      focus.focus({preventScroll:true});
      status.scrollIntoView({block:"nearest"});
    } catch (err) { if (d.open) message(err.message, true); }
    finally { working = false; buttons.removeAttribute("aria-busy"); }
  }
  d.addEventListener("click", e => {
    const b = e.target.closest("button");
    if (!b || !data || working) return;
    if (b.hasAttribute("data-disclosure")) {
      const actions = get("#td-actions");
      actions.hidden = !actions.hidden;
      b.setAttribute("aria-expanded", String(!actions.hidden));
      if (!actions.hidden) get(".td-reactions").scrollIntoView({block:"nearest"});
    }
    if (b.dataset.react) act(b.dataset.react);
    if (b.dataset.undo) act(b.dataset.undo, true);
    if (b.hasAttribute("data-ledger")) {
      d.close();
      openFeedback(opener, api, changed);
    }
  });
  api("/api/titles/detail", ref).then(result => {
    if (!d.open) return;
    data = result;
    saved = data.feedback;
    get("h2").textContent = data.title;
    get(".td-meta").innerHTML = reading(data);
    synopsis(data.online);
    get(".td-extra").innerHTML = facts(data);
    get(".td-context").innerHTML = why(data);
    reactions();
    message("");
    if (data.online) loadSynopsis();
  }).catch(err => { if (d.open) message(err.message, true); });
}

export function openFeedback(opener, api, changed) {
  const d = modal(opener, "Saved feedback");
  d.classList.add("td-ledger");
  d.innerHTML = '<header><span>Saved feedback</span>' + close + '</header><div class="td-content">' +
    '<p class="td-muted">Private to Curata. Undo a choice to remove it from future recommendations.</p>' +
    '<div class="td-entries"></div><div class="td-message" role="status">Loading feedback…</div></div>';
  d.showModal();
  const box = d.querySelector(".td-entries"), status = d.querySelector(".td-message");
  let saved, busy = false;
  function render(result) {
    saved = result;
    box.innerHTML = saved.items.map((e, i) => '<div><div><b>' + esc(e.title) +
      (e.year ? ' (' + esc(e.year) + ')' : '') + '</b><p class="td-muted">' + esc(choices[e.action][0]) +
      (e.name ? ' · ' + esc(e.name) : '') + '</p></div><button type="button" data-remove="' + i +
      '" aria-label="Undo feedback for ' + esc(e.title) + '">' + glyph("undo") + 'Undo</button></div>').join("") ||
      '<p>No feedback saved yet.</p>';
  }
  box.onclick = async e => {
    const b = e.target.closest("[data-remove]");
    if (busy || !b) return;
    const i = +b.dataset.remove, entry = saved.items[i];
    busy = true;
    status.textContent = "Removing…";
    try {
      const result = await api("/api/titles/feedback", {revision:saved.revision, key:entry.key, shelf:entry.shelf, action:"undo", remove:entry.action});
      changed();
      if (d.open) {
        render(result);
        status.textContent = "Removed feedback for " + entry.title + ".";
        (box.querySelectorAll("button")[Math.min(i, result.items.length-1)] || d.querySelector(".td-close")).focus();
      }
    } catch (err) { status.textContent = err.message; }
    finally { busy = false; }
  };
  api("/api/titles/feedback").then(result => { render(result); status.textContent = ""; })
    .catch(err => { status.textContent = err.message; });
}
