import {
  activeTracker, app, busy, button, confirmAction, formatTime, h, icon, request, simklLink, trackerIcon, trackerLabels,
} from "./ui.js";

const formats = {movie: "Movie", series: "Series"};
const levels = {15: "Basic", 30: "In-depth", 50: "Comprehensive"};

const frequencies = {auto:"Automatic", more:"Show more", explore:"Explore", less:"Show less", rarely:"Rarely"};
let skippedFollowUp;

function interestRow(row, data) {
  const support = [];
  if (row.pattern) support.push(h(row.pattern));
  if (row.titles) support.push(count(row.titles, "title"));
  if (row.answers.length) support.push("Quiz");
  const evidence = [];
  if (row.titles) {
    evidence.push(h(trackerLabels[data.source]) + ' · ' + row.titles + (row.titles === 1 ? " match" : " matches") +
      ' among the titles shaping your picks.' + (row.rated ? ' You rated ' + row.rated + ' highly.' : ""));
    if (row.examples.length) evidence.push(h(row.examples.join(" · ")));
  }
  for (const answer of row.answers) {
    evidence.push((answer.negative ? "You chose neither option, including “" : "You picked “") + h(answer.answer) + "”.");
  }
  const trigger = '<strong>' + h(row.label) + '</strong>';
  const details = evidence.length ? '<details><summary>' + trigger + '<small>' + support.join(" · ") +
    '</small></summary>' + evidence.map(line => '<p>' + line + '</p>').join("") + '</details>' :
    '<div>' + trigger + '<small>' + (row.story ? "Story" : "Genre") + '</small></div>';
  return '<div class="ti-row">' + details + '<select aria-label="How often to suggest ' + h(row.label) +
    '" data-interest="' + row.key + '">' + Object.entries(frequencies).map(([value, label]) =>
      '<option value="' + value + '"' + ((data.choices[row.key] || "auto") === value ? ' selected' : '') + '>' +
      label + '</option>').join("") + '</select></div>';
}

export async function editInterests() {
  const root = app.querySelector(".taste-profile");
  const data = await request("/api/taste/interests");
  if (!root?.isConnected) return false;
  const dialog = document.createElement("dialog");
  dialog.className = "ti-editor";
  dialog.setAttribute("aria-labelledby", "ti-title");
  const syncKey = data.source + "/" + data.synced;
  const prompt = skippedFollowUp === syncKey ? null : data.rows.find(r => r.key === data.prompt?.key);
  dialog.innerHTML = '<header><h2 id="ti-title" tabindex="-1">Adjust interests</h2>' +
    '<p>Shape your automatic shelves. Explore gives an interest a small boost. Rarely moves it down the list without hiding it.</p></header>' +
    '<div class="ti-tools"><input type="search" aria-label="Find an interest" placeholder="Find an interest">' +
    '<button type="button" aria-pressed="false" class="ti-filter">Adjusted</button></div>' +
    '<div class="ti-list" tabindex="0" role="region" aria-label="Your interests">' +
    (prompt ? '<div class="ti-prompt"><strong>More ' + h(prompt.label.toLowerCase()) + '?</strong>' +
      '<p>' + (data.prompt.example ? 'You’ve watched or rated ' + h(data.prompt.example) + ' and ' +
          (prompt.recent === 2 ? 'one other title' : (prompt.recent - 1) + ' others') + ' in this genre lately.' :
          count(prompt.recent, "recent title") + ' in this genre.') +
      ' Want more like these?</p>' +
      '<button type="button" value="more">Show more</button><button type="button" value="less">Show less</button>' +
      '<button type="button" class="ghost" value="">Skip</button></div>' : "") +
    data.rows.map(row => interestRow(row, data)).join("") +
    '<p class="ti-empty" hidden>No matching interests.</p></div>' +
    '<div class="ti-bottom"><p role="status"></p><div class="ti-buttons"><button type="button" class="ghost ti-reset">Reset all</button>' +
    '<button type="button" class="ti-cancel">Cancel</button><button type="button" class="primary" disabled>Save changes</button></div></div>';
  root.append(dialog);
  const find = selector => dialog.querySelector(selector);
  const fields = [...dialog.querySelectorAll("select")];
  const search = find("input"), filter = find(".ti-filter"), save = find(".primary");
  const reset = find(".ti-reset"), note = find('[role="status"]'), question = find(".ti-prompt");
  let adjusted = false, saving = false, skipped = false;
  const choices = () => Object.fromEntries(fields.filter(f => f.value !== "auto").map(f => [f.dataset.interest, f.value]));
  function update() {
    const changes = fields.filter(f => f.value !== (data.choices[f.dataset.interest] || "auto")).length;
    const query = search.value.trim().toLowerCase();
    let visible = 0;
    fields.forEach((field, i) => {
      const changed = field.value !== "auto";
      const row = field.parentElement, item = data.rows[i];
      row.classList.toggle("ti-chosen", changed);
      row.hidden = (adjusted && !changed) || !(item.label + " " + item.key).toLowerCase().includes(query);
      if (!row.hidden) visible++;
    });
    filter.textContent = "Adjusted (" + Object.keys(choices()).length + ")";
    filter.setAttribute("aria-pressed", adjusted);
    find(".ti-empty").hidden = !!visible;
    if (question) question.hidden = !!(skipped || query || adjusted || choices()[prompt.key]);
    reset.disabled = data.locked || !Object.keys(choices()).length;
    save.disabled = data.locked || !changes;
    note.textContent = data.locked ? "Finish recovery before editing your interests." :
      changes ? count(changes, "change") + " · Applies to new previews and rotations." :
      "Automatic uses your history and active quiz answers. Your tracker stays unchanged.";
  }
  function refreshList() {
    update();
    find(".ti-list").scrollTop = 0;
  }
  search.oninput = refreshList;
  filter.onclick = () => { adjusted = !adjusted; refreshList(); };
  reset.onclick = () => {
    fields.forEach(f => f.value = "auto");
    adjusted = false;
    search.value = "";
    refreshList();
    search.focus();
  };
  for (const field of fields) {
    field.onchange = () => {
      update();
      if (field.parentElement.hidden) filter.focus();
    };
  }
  if (question) question.onclick = event => {
    const action = event.target.closest("button");
    if (!action) return;
    const field = fields.find(f => f.dataset.interest === prompt.key);
    skipped = true;
    if (!action.value) skippedFollowUp = syncKey;
    if (action.value) field.value = action.value;
    update();
    if (action.value) field.focus();
    else search.focus();
  };
  find(".ti-cancel").onclick = () => dialog.close();
  dialog.oncancel = event => { if (saving) event.preventDefault(); };
  const closed = new Promise(resolve => {
    dialog.onclose = () => { dialog.remove(); resolve(dialog.returnValue === "saved"); };
    // A session change can remove the page while the editor is open.
    const observer = new MutationObserver(() => {
      if (!dialog.isConnected) { observer.disconnect(); resolve(false); }
    });
    observer.observe(app, {childList:true, subtree:true});
  });
  save.onclick = async () => {
    if (saving || save.disabled) return;
    saving = true;
    const body = {revision:data.revision, choices:choices()};
    dialog.querySelectorAll("input, button, select").forEach(el => el.disabled = true);
    note.textContent = "Saving…";
    try {
      const result = await request("/api/taste/interests", body);
      dialog.close(result.changed ? "saved" : "");
    } catch (error) {
      saving = false;
      dialog.querySelectorAll("input, button, select").forEach(el => el.disabled = false);
      update();
      note.textContent = error.message;
      save.focus();
    }
  };
  if (data.locked) dialog.querySelectorAll("select, .ti-prompt button").forEach(el => el.disabled = true);
  update();
  dialog.showModal();
  find("h2").focus();
  return closed;
}

const peopleIcon = '<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" ' +
  'stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">' +
  '<circle cx="9" cy="7" r="3.5"/><path d="M2 20v-1a7 6 0 0 1 14 0v1m0-16a3.5 3.5 0 0 1 0 7m2 3q4 1 4 6"/></svg>';
const approved = new WeakMap();
const hydration = new WeakMap();
const hiddenKey = "curata.hideArtwork";
let hidden = false;
try { hidden = localStorage.getItem(hiddenKey) === "1"; } catch { /* Storage may be blocked. */ }
const artPath = /^https:\/\/image\.tmdb\.org\/t\/p\/w500\/[A-Za-z0-9_-]+\.(?:jpg|png|webp)$/;
const count = (n, noun) => n.toLocaleString() + " " + noun + (n === 1 ? "" : "s");
const stamp = n => n ? " · " + h(formatTime(n)) : "";
const paragraph = text => "<p>" + h(text) + "</p>";
const tool = (action, label, cls = "ghost", extra = "") =>
  '<button type="button" data-taste="' + action + '" class="' + cls + '" ' + extra + '>' + label + '</button>';

function matchingTracker(data, profile) {
  const source = activeTracker(profile);
  const tracker = profile.integrations[source];
  return data?.state === "ready" && data.source === source && trackerLabels[source] &&
    tracker && !tracker.pending_store && tracker.synced_at && tracker.synced_at === data.synced_at &&
    (tracker.connected || tracker.cached) ? tracker : null;
}

function canShowArtwork(data, profile) {
  const tracker = matchingTracker(data, profile);
  return tracker?.connected && !tracker.reauthorize && profile.integrations.tmdb?.connected &&
    !profile.integrations.tmdb.reauthorize &&
    !profile.recovery_pending && (!profile.evaluation || profile.evaluation === "personal" ||
      (profile.evaluation === "synthetic" && profile.evaluation_artwork === true));
}

function examples(data, profile) {
  if (!matchingTracker(data, profile)) return [];
  const canShow = canShowArtwork(data, profile);
  const result = [];
  for (let i = 0; i < 5; i++) {
    for (const type of Object.keys(formats)) {
      const item = data.kinds[type].examples[i];
      if (!item) continue;
      const {title, year, source, simkl_url, poster} = item;
      result.push({type, title, year, source, simkl_url: data.source === "simkl" ? simkl_url : undefined,
        poster: canShow && typeof poster === "string" && artPath.test(poster) ? poster : undefined});
    }
  }
  return result;
}

// In a normal, single-owner workspace only an origin-local hide flag persists.
// Separate review workspaces retain their per-connection, in-memory opt-in.
function artworkOn(data, profile) {
  if (!canShowArtwork(data, profile)) return false;
  return profile.evaluation ? approved.get(matchingTracker(data, profile)) === data.synced_at : !hidden;
}

export function tasteExamples(data, profile) {
  const show = artworkOn(data, profile);
  return examples(data, profile).map(item => show ? item : {...item, poster: undefined});
}

export function artworkControl(data, profile) {
  if (!canShowArtwork(data, profile)) return "";
  const items = examples(data, profile);
  if (!items.length || (!data.artwork_token && !items.some(item => item.poster))) return "";
  const show = artworkOn(data, profile);
  return '<button type="button" class="btn ghost" data-taste-art aria-pressed="' + show + '"' +
    ' title="TMDB can see which posters you request">' +
    icon(show ? "eyeoff" : "eye", 15) + (show ? "Hide artwork" : "Show artwork") + '</button>';
}

function missingPosters(data, profile, surface) {
  const visible = examples(data, profile).map((item, i) => ({item, i})).filter(({item}) =>
    surface !== "tracker" || data.source !== "simkl" || simklLink(item.title, item.simkl_url));
  return visible.slice(0, surface === "taste" ? 5 : 6).filter(({item}) => !item.poster).map(({i}) => i);
}

function applyPosters(data, fresh) {
  let changed = false;
  for (const type of Object.keys(formats)) {
    data.kinds[type].examples.forEach((example, i) => {
      const item = fresh.kinds?.[type]?.examples?.[i];
      if (!example.poster && item?.title === example.title && item?.year === example.year &&
          typeof item?.poster === "string" && artPath.test(item.poster)) {
        example.poster = item.poster;
        changed = true;
      }
    });
  }
  return changed;
}

// The server processes one artwork request at a time. A new panel first waits
// for that request, then asks only if it has additional visible examples.
let artworkFlight;
async function fillPosters(toggle, data, profile, surface, onChange) {
  const tracker = matchingTracker(data, profile);
  const token = data.artwork_token;
  const current = () => toggle.isConnected && token === data.artwork_token &&
    tracker === matchingTracker(data, profile) && artworkOn(data, profile) &&
    !busy(profile.sync_job) && !busy(profile.trakt_job);
  if (!token || !current() || (profile.evaluation && profile.evaluation !== "personal") ||
      !missingPosters(data, profile, surface).length) return;
  let state = hydration.get(tracker);
  if (!state || state.token !== token) {
    state = {token, until:new Map()};
    hydration.set(tracker, state);
  }
  let changed = false;
  const matches = fresh => fresh?.artwork_token === token && tracker === matchingTracker(fresh, profile);
  if (state.expires > Date.now() && matches(state.fresh)) changed = applyPosters(data, state.fresh);
  // At most one shared wait and one additional request. Slot cooldowns also
  // cover failures, including gaps that cannot safely be matched to a poster.
  for (let pass = 0; pass < 2; pass++) {
    const missing = missingPosters(data, profile, surface);
    if (!missing.length) break;
    let flight = artworkFlight;
    const starting = !flight;
    if (starting) {
      if (!missing.some(i => !(state.until.get(i) > Date.now()))) break;
      const promise = request("/api/taste/artwork", {artwork_token:token, surface, approve_reads:true})
        .then(result => result.updated ? request("/api/taste") : null).catch(() => null);
      flight = artworkFlight = {token, missing, promise};
      promise.finally(() => { if (artworkFlight === flight) artworkFlight = undefined; });
    }
    const fresh = await flight.promise;
    // Cache the result even if the initiating panel just unmounted. The next
    // panel's local GET may have started before this response arrived.
    if (hydration.get(tracker) !== state || data.artwork_token !== token) return;
    if (flight.token === token) {
      const expires = Date.now() + 300000;
      for (const i of flight.missing) state.until.set(i, expires);
      if (fresh) {
        if (!matches(fresh)) return;
        state.fresh = fresh;
        state.expires = expires;
      }
    }
    if (!current()) return;
    if (flight.token === token && fresh) changed = applyPosters(data, fresh) || changed;
    if (starting) break;
  }
  if (changed) onChange(false);
}


export function bindArtwork(root, data, profile, onChange, surface = "taste") {
  const toggle = root.querySelector("[data-taste-art]");
  if (!toggle) return;
  toggle.onclick = async () => {
    const tracker = matchingTracker(data, profile);
    if (!tracker || !canShowArtwork(data, profile)) return;
    if (!profile.evaluation) {
      hidden = !hidden;
      try {
        if (hidden) localStorage.setItem(hiddenKey, "1");
        else localStorage.removeItem(hiddenKey);
      } catch { /* The in-memory preference still applies to this tab. */ }
    } else if (artworkOn(data, profile)) {
      approved.delete(tracker);
    } else {
      if (!await confirmAction("Show artwork from TMDB?",
        "Curata and your browser will request missing poster details and images for tracker examples. TMDB can see which posters you request. This applies to Taste Profile and Integrations until you reload or refresh the connection.",
        "Show artwork")) return;
      if (!toggle.isConnected || tracker !== matchingTracker(data, profile)) return;
      approved.set(tracker, data.synced_at);
    }
    onChange(true);
  };
  fillPosters(toggle, data, profile, surface, onChange);
}


function questions(data) {
  if (!data) return "";
  const {enabled, active, locked, answered, skipped, size} = data;
  const done = answered + skipped;
  const left = size - done;
  const state = locked ? "Read only" : !size ? "Optional" : !enabled ? "Off" : active ? "In use" : "No preferences";
  const description = locked ? "Finish workspace recovery or use a compatible version of Curata to edit your answers." :
    !size ? "Your picks and any synced viewing history help Curata choose what to ask next." :
    !enabled ? "Your answers are saved. Turn them on to use them for recommendations." :
    data.version === 1 ? "Keep your original set or switch to adaptive questions. Your saved answers keep their meaning." :
    active ? "Your answers help Curata choose themes and decide what to show first." :
    "Tell Curata what you like to guide your suggestions.";
  const caption = left ? count(left, "question") + " left" : answered + " answered";
  const progress = !size ? '<div class="choices">' + Object.entries(levels).map(([n, label]) =>
    '<div><strong>' + label + '</strong><span>' + n + ' questions</span></div>').join("") + '</div>' :
    '<div class="progress"><div class="ring" role="img" aria-label="' + done + " of " + size + ' completed">' +
    '<svg aria-hidden="true" viewBox="0 0 72 72"><circle cx="36" cy="36" r="32"/><circle cx="36" cy="36" r="32" pathLength="100" stroke-dasharray="' +
    (100 * done / size) + ' 100"/></svg><span><b>' + done + '</b><small>/ ' + size + '</small></span></div>' +
    '<div><strong>' + levels[size] + (!left ? " complete" : "") + '</strong><p>' + caption +
    (skipped ? " · " + skipped + " skipped" : "") + '</p></div></div>';
  const manager = size && !locked;
  const prompt = locked ? "View status" : !size ? "Choose questions" : left ? "Resume questions" : "Review answers";
  return '<section class="question-offer taste-card" aria-labelledby="taste-heading"><div class="section-heading">' +
    '<h2 id="taste-heading">Taste questions</h2><span class="status' + (active ? " good" : "") + '">' +
    (active ? icon("check", 14) : "") + state + '</span></div>' + paragraph(description) + progress +
    '<div class="question-actions"><button class="btn primary" type="button" data-action="' +
    (manager ? "taste-resume" : "taste-questions") + '" aria-haspopup="dialog">' + prompt + icon("arrow", 16) + '</button>' +
    (manager ? button("Manage answers", "taste-questions", {kind:"ghost", glyph:"sliders", extra:'aria-haspopup="dialog"'}) : "") +
    '</div></section>';
}

function chart(data, recent) {
  const values = [...(recent ? data.recent : data.genres)].sort((a, b) => b.count - a.count);
  if (!values.length) return '<div class="tp-blank">' + icon("layer", 24) +
    paragraph(recent ? "No recurring genres with reliable recent dates." :
      "Recurring genres will appear as Curata learns more about the titles you watch.") + '</div>';
  return values.map(row => {
    const [name, medium] = row.label.split(" · ");
    return '<div class="genre"><strong>' + h(name) + '</strong><span>' + h(medium) + '</span>' +
      '<progress class="track" aria-hidden="true" value="' + row.count + '" max="' + values[0].count + '"></progress>' +
      '<span>' + count(row.count, "title") + '</span></div>';
  }).join("");
}

function genres(data) {
  return '<section class="genres" aria-labelledby="genres-heading"><div class="section-heading">' +
    '<h2 id="genres-heading">Top genres</h2><div role="group" aria-label="Time period" class="segments">' +
    tool("all", "All time", "", 'aria-pressed="true"') + tool("recent", "Last 90 days", "", 'aria-pressed="false"') +
    '</div></div><div id="taste-chart" aria-live="polite">' + chart(data, false) + '</div></section>';
}

const poster = item => '<span class="cover">' + icon(item.type === "movie" ? "film" : "tv", 25) +
  (item.poster ? '<img alt="" loading="lazy" referrerpolicy="no-referrer" src="' + h(item.poster) + '">' : "") + '</span>';
const details = item => (item.year ? h(item.year) + " · " : "") + formats[item.type];
const exampleName = item => item.title || "Untitled " + formats[item.type].toLowerCase();
function picks(data, profile) {
  const all = tasteExamples(data, profile);
  const shown = all.slice(0, 5);
  const examples = shown.map((item, i) =>
    '<div class="tp-example">' +
    tool("example-" + i, poster(item) + '<strong>' + h(exampleName(item)) + '</strong><small>' + details(item) + '</small>',
      "poster", 'aria-haspopup="dialog"') +
    (item.simkl_url ? simklLink("View", item.simkl_url) : "") + '</div>').join("");
  return '<section class="picks" aria-labelledby="picks-heading"><div class="section-heading">' +
    '<h2 id="picks-heading">Titles shaping your picks</h2><div class="tp-tools">' + artworkControl(data, profile) +
    (examples || data.interests.length ? tool("why", icon("info", 16) + "Why these?", "ghost", 'aria-haspopup="dialog"') : "") +
    '</div></div>' + (examples ? '<div class="posters' + (shown.some(item => item.poster) ? "" : " text-only") + '">' +
      examples + '</div>' : '<div class="tp-blank">' + icon("film", 26) +
      paragraph("When your history includes enough viewing activity, examples will appear here.") + '</div>') + '</section>';
}

function updateActions(data, profile, dismissedSync) {
  const job = profile.sync_job;
  if (busy(job)) return '<div class="taste-actions" role="status">' + h(job.message || "Updating preferences") +
    (job.message?.startsWith("Checking cached") ? button("Stop update", "taste-cancel") : "") + '</div>';
  const issue = job?.status === "failed" && job.id !== dismissedSync ? paragraph(job.message) : "";
  return issue + (data.can_update ? '<div class="taste-actions">' +
    button("Update title details", "taste-enrich", {glyph:"refresh"}) + '</div>' : "");
}

function history(data, profile, dismissedSync) {
  const {source, kinds} = data;
  const metric = (kind, glyph) => '<div><strong>' + kinds[kind].distinct_watched.toLocaleString() +
    '</strong><span>' + icon(glyph, 16) + formats[kind] + (kind === "movie" ? "s" : "") + '</span></div>';
  const row = (name, label, glyph) => tool(name, (glyph === "users" ? peopleIcon : icon(glyph, 16)) +
    label + icon("chevron", 16), "", 'aria-haspopup="dialog"');
  const job = profile.sync_job;
  const status = busy(job) || (job?.status === "failed" && job.id !== dismissedSync) ?
    '<div role="status">' + h(job.message || "Updating preferences") + '</div>' : '<div class="sync">' + icon("checkcircle", 16) +
    (profile.integrations[source].cached && !profile.integrations[source].connected ? "Cached" : "Synced") +
    " " + h(formatTime(data.synced_at)) + '</div>';
  return '<section class="history" aria-labelledby="history-heading"><div class="section-heading">' +
    '<h2 id="history-heading">Viewing history</h2><span class="source">' + trackerIcon(source) +
    trackerLabels[source] + '</span></div>' +
    '<div class="counts">' + metric("movie", "film") + metric("series", "tv") + '</div>' + status +
    '<div class="rows">' + row("history", "Title details", "layer") + row("interests", "People &amp; languages", "users") +
    (data.comparison.length ? row("compare", "Compare saved previews", "compare") : "") + '</div></section>';
}

function emptyHistory(data, profile, dismissedSync) {
  const message = data.state === "switching" ? "Refresh your tracker to finish switching accounts." :
    data.state === "legacy" ? "Update title details or refresh your tracker to see your history here. Your saved preferences still work." :
    "Connect a tracker to see which titles and genres shape your recommendations.";
  const services = Object.entries(trackerLabels).map(([name, label]) =>
    '<span>' + trackerIcon(name) + label + '</span>').join("");
  return '<section class="history"><h2>Viewing history</h2>' + paragraph(message) +
    '<div class="services">' + services + '</div>' + updateActions(data, profile, dismissedSync) +
    button("Integrations", "integrations", {glyph:"plug"}) + '</section>';
}

export function tasteScreen(data, profile, dismissedSync) {
  const ready = !!matchingTracker(data, profile);
  const intro = ready ? "See how your history and answers shape your recommendations." :
    "Start with questions, connect a tracker, or do both. You can come back anytime.";
  const review = ["personal", "synthetic"].includes(profile.evaluation) ?
    '<section class="review-start"><div><h2>Discovery review</h2>' +
      '<p>Compare two homepages or step through a week. Review answers stay separate from Taste Profile.</p></div>' +
      button("Open review", "discovery-review", {glyph:"clock"}) + '</section>' : "";
  return '<div class="taste-page' + (ready ? "" : " empty") + '"><div class="heading"><div><h1 tabindex="-1">Taste Profile</h1>' +
    paragraph(intro) + '</div><div class="tp-personal"><div class="private">' + icon("lock", 15) + 'Private to you</div>' +
    (profile.evaluation ? "" : button("Adjust interests", "taste-adjust", {glyph:"sliders", extra:'aria-haspopup="dialog"'})) +
    '</div></div>' + review +
    '<div class="profile">' + (ready ? picks(data, profile) : "") + questions(data.questionnaire || profile.questionnaire) +
    (ready ? genres(data) + history(data, profile, dismissedSync) : emptyHistory(data, profile, dismissedSync)) +
    '</div>' + (profile.attribution ? '<footer>' + h(profile.attribution) + '</footer>' : "") +
    '<dialog aria-labelledby="tp-dialog-title"></dialog></div>';
}

function line(label, value) {
  return '<div class="taste-line"><span>' + label + '</span><small>' + value + '</small></div>';
}

function why(data, profile) {
  const evidence = tasteExamples(data, profile).map(item => {
    const label = exampleName(item) + (item.year ? " (" + item.year + ")" : "");
    return line(simklLink(label, item.simkl_url) || h(label), h(item.source) + " · " + formats[item.type]);
  }).join("");
  const common = data.interests.map(group => line(group.titles.map((title, i) =>
    simklLink(title, group.simkl_urls?.[i]) || h(title)).join(" · "),
    (group.recent ? "Emerging" : "Long-term") + " · " + count(group.works, "work"))).join("");
  return paragraph("Curata uses these examples to look for related stories, genres and filmmakers.") + evidence +
    (common ? '<h3>Stories with common ground</h3>' +
      paragraph("The Discovery Library connects related titles across at least three independent works.") + common : "");
}

function titleDetails(data, profile, dismissedSync) {
  const {source, kinds} = data, movie = kinds.movie, series = kinds.series;
  const hasRatings = source !== "pmdb";
  const metrics = [
    ["Distinct titles", "distinct_watched"], ["Identified", "identified"], ["Genre details", "genres"],
    ["Cast credits", "cast"], ["Creative credits", "creators"], ["In Discovery Library", "library"],
  ];
  const seeds = group => (group.sources.watched || 0) + " from viewing" +
    (hasRatings ? " · " + (group.sources.rated || 0) + " from ratings" : "") +
    (source === "trakt" && group.sources.favorite ? " · " + count(group.sources.favorite, "favorite") : "");
  const remaining = data.pending ? (data.pending === 1 ? "One reference still needs a check. " :
    count(data.pending, "reference") + " still need a check. ") +
    (data.deferred ? data.deferred + " deferred for a later retry." : "Updates resume where you left off.") :
    "No queued references. Some titles may have missing credits or no reliable match.";
  const needsKey = ["pmdb","simkl"].includes(source) && !profile.integrations.tmdb?.connected;
  const running = busy(profile.sync_job);
  return paragraph(trackerLabels[source] + " history · " + count(data.events, source === "mdblist" ? "play" : "viewing event")) +
    '<table><thead><tr><th scope="col">Watched</th><th scope="col">Movies</th><th scope="col">Series</th></tr></thead><tbody>' +
    metrics.map(([label,key]) => '<tr><th scope="row">' + label + '</th><td>' + (movie[key] ?? "Unavailable") +
      '</td><td>' + (series[key] ?? "Unavailable") + '</td></tr>').join("") + '</tbody></table>' +
    paragraph((hasRatings ? count(data.rated, "rating") + " · " : "") +
      count(data.watchlist, source === "simkl" ? "Plan to Watch title" : "watchlist title")) +
    paragraph(hasRatings ? "Ratings express a preference. Your watchlist means you intend to watch." :
      "Your watchlist tells Curata what you intend to watch. Curata keeps viewing history separate.") +
    '<h3>Recommendation seeds</h3>' + line("Movies", seeds(movie)) + line("Series", seeds(series)) +
    (source === "trakt" && data.favorites != null ? '<p>' + count(data.favorites, "favorite") +
      " matched positive viewing or rating evidence" + stamp(data.favorites_at) + '</p>' : "") +
    (source === "trakt" && data.can_read ? '<div class="taste-actions">' +
      button(data.favorites_at ? "Refresh favorites" : "Check Trakt favorites", "taste-favorites", {disabled:running}) +
      (data.favorites_at ? button("Forget local favorites", "taste-forget", {kind:"ghost", disabled:running}) : "") + '</div>' : "") +
    '<h3>Title updates</h3>' + paragraph(remaining) +
    (needsKey ? paragraph("Connect TMDB in Integrations to fill in missing titles, genres and credits.") :
      data.checked ? '<p>Last check' + stamp(data.checked) + '</p>' : "") +
    (data.stopped && data.stopped !== "BudgetExhausted" ?
      paragraph("The last check paused. Check your TMDB connection before trying again.") : "") +
    updateActions(data, profile, dismissedSync);
}

function interests(data) {
  const language = row => {
    const [medium, code] = row.label.split(":");
    let label = code;
    try { label = new Intl.DisplayNames(["en"], {type: "language"}).of(code); } catch {}
    return h(label) + " · " + h(medium);
  };
  return '<h3>What Curata infers</h3>' +
    paragraph("Counts show how many titles support a pattern. " + (data.source !== "pmdb" ? "They include rated titles. " : "") +
      "A single episode carries little weight.") +
    (data.uncertain ? paragraph(data.uncertain === 1 ?
      "One viewing event has an uncertain date. It still counts toward long-term interests." :
      count(data.uncertain, "viewing event") + " have uncertain dates. They still count toward long-term interests.") : "") +
    '<h3>Recurring credits</h3>' + (data.credits.map(item => line(h(item.label) + " · " + h(item.role),
      count(item.count, "title"))).join("") || paragraph("No recurring credits yet.")) +
    '<h3>Languages by format</h3>' + (data.languages.map(item => line(language(item),
      count(item.count, "title"))).join("") || paragraph("Three titles in a format help establish a pattern."));
}

function comparison(data) {
  return paragraph("Opening choices from recent previews of this draft. Rotation and metadata availability can also change your picks.") +
    '<div class="tp-pages">' + data.comparison.map((p, i) =>
      '<article><h3>' + (i ? "Earlier" : "Latest") + stamp(p.at) + '</h3>' +
      (p.seconds != null ? paragraph(p.seconds + " seconds · " + p.requests + " TMDB requests") : "") +
      p.groups.map(g => '<h3>' + h(g.name) + '</h3>' + g.rows.map(r => '<strong>' + h(r.name) + '</strong>' +
        paragraph(r.items.join(" · ") || "Empty")).join("")).join("") + '</article>').join("") + '</div>';
}

export function bindTaste(data, profile, dismissedSync) {
  const root = app.querySelector(".taste-profile");
  if (!root || !matchingTracker(data, profile)) return;
  const dialog = root.querySelector("dialog");
  // Keep tab order in sync with the phone layout, without a permanent window listener.
  const compact = matchMedia("(max-width:820px)");
  function layout() {
    const card = root.querySelector(".taste-card"), picks = root.querySelector(".picks");
    if (!card || !picks) return;
    if (compact.matches && card.previousElementSibling) picks.before(card);
    else if (!compact.matches && picks.previousElementSibling) picks.after(card);
  }
  const observer = new ResizeObserver(() => {
    if (root.isConnected) layout();
    else observer.disconnect();
  });
  observer.observe(root);
  layout();
  function checkImage(image) {
    if (image.matches(".cover img") && image.complete && !image.naturalWidth) image.remove();
  }
  root.addEventListener("error", event => checkImage(event.target), true);
  root.querySelectorAll(".cover img").forEach(checkImage);
  function bindArt() {
    bindArtwork(root, data, profile, focus => {
      if (!focus) {
        root.querySelector(".posters")?.classList.remove("text-only");
        tasteExamples(data, profile).slice(0, 5).forEach((item, i) => {
          const cover = root.querySelector('[data-taste="example-' + i + '"] .cover');
          if (item.poster && cover && !cover.querySelector("img")) cover.outerHTML = poster(item);
        });
        return;
      }
      root.querySelector(".picks").outerHTML = picks(data, profile);
      bindArt();
      root.querySelector("[data-taste-art]")?.focus({preventScroll:true});
    });
  }
  bindArt();
  function open(title, body, actions = "", wide = false) {
    dialog.classList.toggle("wide", wide);
    dialog.innerHTML = '<div class="section-heading"><h2 id="tp-dialog-title" tabindex="-1">' + h(title) + '</h2>' +
      tool("close", icon("close", 19), "ghost close", 'aria-label="Close"') + '</div>' + body +
      (actions ? '<div class="actions">' + actions + '</div>' : "");
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = 0;
    dialog.querySelector("h2").focus({preventScroll:true});
  }
  root.addEventListener("click", event => {
    const action = event.target.closest("[data-taste]")?.dataset.taste;
    if (!action) return;
    if (action === "close") return dialog.close();
    if (action === "all" || action === "recent") {
      root.querySelectorAll(".segments button").forEach(b => b.setAttribute("aria-pressed", b.dataset.taste === action));
      root.querySelector("#taste-chart").innerHTML = chart(data, action === "recent");
    } else if (action === "why") open("Titles shaping your picks", why(data, profile));
    else if (action === "history") open("Title details", titleDetails(data, profile, dismissedSync));
    else if (action === "interests") open("People & languages", interests(data));
    else if (action === "compare") open("Compare saved previews", comparison(data), "", data.comparison.length > 1);
    else if (action.startsWith("example-")) {
      const item = tasteExamples(data, profile)[Number(action.slice(8))];
      if (!item) return;
      const source = {watched:"Watched", rated:"Rated", favorite:"A favorite"}[item.source] || "From your history";
      open(exampleName(item), '<div class="detail">' + poster(item) + '<div>' + paragraph(details(item)) +
        paragraph(source + " on " + trackerLabels[data.source] + ". Curata can use this title to find related stories for your shelves.") +
        (simklLink(exampleName(item), item.simkl_url) || "") + '</div></div>',
        tool("why", "See all examples", "secondary") + tool("close", "Done", "primary"));
    }
  });
}
