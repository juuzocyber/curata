import { activeTracker, aiBadge, aiFeature, aiSoon, aiStatus, app, brand, busy, button, confirmAction, focusTitle, h, icon, notice, request, selected, simklLink, status, switchState, trackerLabels, withButton, formatTime } from "./ui.js";
import { trailerPreferences, trailerOptions, saveTrailerPreference } from "./trailer-player.js";
import { Builder, catalogAccess } from "./builder.js";
import { Review } from "./review.js";
import { openQuestionnaire, questionOffer } from "./questionnaire.js";
import { artworkControl, bindArtwork, tasteExamples, tasteScreen, bindTaste, editInterests } from "./taste.js";
import { example, exampleStrip, mountExample } from "./onboarding-preview.js";

const titles = ["Account", "Metadata", "Tracker", "Discovery", "Server", "Ready"];
const providers = [
  ["tmdb", "TMDB", "Artwork, titles, and discovery metadata"],
  ["tracker", "Tracker", "Trakt, MDBList, PublicMetaDB or SIMKL", null],
  ["openrouter", "OpenRouter", "Optional AI discovery", "openrouter.svg"],
  ["aiometadata", "AIOMetadata", "Your server configuration", null],
  ["library", "Discovery Library", "Local recommendation library", null],
];
let profile, builder, trackerTimer, unmountExample;
let discoveryMode = "";
let libraryChoice = "";
let libraryTimer;
let integration = null;
let trackerChoice = null;
let dismissedSync = null;
let taste;
let review;
let formError = "";

function header(buttons = "") {
  const label = profile.evaluation === "personal" ? "Private evaluation" : profile.evaluation ? "Offline review" : "Local workspace";
  return '<header class="topbar"><div class="top-inner">' + brand() +
    '<div class="top-actions"><span class="local-label"><i></i> ' + label + '</span>' + buttons + "</div></div></header>";
}

function progress(step) {
  return '<nav class="setup-steps" aria-label="Setup progress"><ol>' + titles.map((title, index) => {
    const n = index + 1, done = n < step;
    const name = profile.evaluation && n === 5 ? "Privacy" : title;
    const label = '<span class="step-index" aria-hidden="true">' + (done ? icon("check", 14) : n) + '</span>' + name;
    return '<li class="' + (n === step ? "active" : done ? "complete" : "") + '"' +
      (n === step ? ' aria-current="step"' : "") + '>' +
      (done ? '<button type="button" data-action="setup-review" data-step="' + n + '" aria-label="Review ' + name +
        '">' + label + '</button>' : label) + '</li>';
  }).join("") + "</ol></nav>";
}

function input(label, name, {type = "text", value = "", placeholder = "", autocomplete = "off", required = false, note = "", attrs = ""} = {}) {
  return '<label class="field"><span class="field-label">' + h(label) + '</span><span class="input-wrap">' +
    '<input name="' + name + '" type="' + type + '" placeholder="' + h(placeholder) + '" value="' + h(value) +
    '" autocomplete="' + autocomplete + '" ' + attrs + (required ? ' required' : "") + '>' +
    (type === "password" ? '<button type="button" class="eye" data-action="reveal" aria-label="Show credential">' + icon("eye", 18) + "</button>" : "") +
    "</span>" + (note ? '<small>' + h(note) + '</small>' : "") + "</label>";
}

function providerLogo(key, label, file) {
  if (key === "tmdb") {
    return '<span class="provider-logo tmdb" aria-hidden="true"><img src="/assets/tmdb.svg" alt=""></span>';
  }
  if (document.documentElement.dataset.art === "type" && file) {
    return '<span class="provider-logo" aria-hidden="true">' + h(label[0]) + '</span>';
  }
  return '<span class="provider-logo ' + key + '" aria-hidden="true">' + (file ? '<img src="/assets/' + file + '" alt="">' :
    key === "pmdb" ? "<b>P</b>" : icon(key === "account" ? "lock" : key === "library" ? "layer" : key === "tracker" ? "clock" : "server", 23)) +
    "</span>";
}

// OpenRouter serves both AI features; AI is "coming soon" until the deployment can run at least one of them
const aiComingSoon = () => !profile.experimental_editorial && aiSoon(profile, "build") && aiSoon(profile, "discovery");

function aiometadataStatus() {
  const config = profile.integrations.aiometadata;
  if (!config.connected) return {label: "Available", kind: "quiet"};
  const check = profile.completed ? builder?.publication.catalog_check : config.catalog_check;
  if (check?.status === "blocked") return {label: "Catalogs blocked", kind: "blocked"};
  if (check?.status === "verified") return {label: "Validated", kind: "good"};
  return {label: "Saved", kind: "quiet"};
}

function providerState(key) {
  const config = profile.integrations[key];
  if (key === "openrouter") return profile.experimental_editorial && config.mode === "editorial" ?
    status(config.connected ? "Experimental model configured" : "Connect a key", "quiet") :
    aiComingSoon() ? status("Coming soon", "quiet") : aiStatus(profile.ai_runtime);
  if (key === "library") return libraryState(profile.library);
  if (key === "aiometadata" && config.connected) {
    const {label, kind} = aiometadataStatus();
    return status(label, kind);
  }
  if (config.connected) return status("Connected", "good");
  return config.cached ? status("Cached preferences", "good") : status("Available", "quiet");
}

function textLink(label, url) {
  return '<a class="text-link" href="' + url + '" target="_blank" rel="noopener noreferrer">' +
    h(label) + icon("external", 14) + "</a>";
}

function providerLine(key) {
  const card = providers.find((p) => p[0] === key);
  const mark = key === "tmdb" && profile.completed ?
    '<span class="provider-logo" aria-hidden="true">' + icon("film", 23) + '</span>' : providerLogo(key, card[1], card[3]);
  return '<div class="provider-line">' + mark +
    '<div><strong>' + card[1] + '</strong><span>' + card[2] + '</span></div>' + providerState(key) + "</div>";
}

function feedback(message = "") {
  return '<p id="form-error" class="form-error" role="alert"' + (message ? "" : " hidden") + ">" + h(message) + "</p>";
}

function setFormError(message) {
  formError = message;
  const field = document.querySelector("#form-error");
  if (field) {
    field.textContent = message;
    field.hidden = !message;
  } else if (message) notice(message, true);
}

function providerForm(key) {
  if (profile.evaluation && key === "aiometadata") {
    return '<div class="provider-line">' + icon("lock", 18) + '<strong>Private Studio</strong>' +
      status("Preview only", "quiet") + '</div><p class="setup-lead">Edit your draft and simulate rotations here. ' +
      'Nothing is published and no scheduled writes run. Your live homepage stays unchanged.</p>';
  }
  if (profile.evaluation && profile.evaluation !== "personal" && ["tmdb", "tracker"].includes(key)) {
    return '<p class="setup-lead">This offline review has no provider connections. Continue without credentials.</p>';
  }
  const config = profile.integrations[key];
  if (key === "tmdb") {
    return providerLine(key) + (profile.completed ? exampleStrip(key) : "") +
      '<form id="provider-form" data-provider="tmdb" class="provider-form">' +
      input("TMDB credential", "credential", { type: "password", placeholder: config.connected ? "Enter a replacement credential" : "Paste your token or API key",
        required: true, note: "Use an API Read Access Token or a v3 API key." }) +
      '<div class="form-actions">' + textLink("Get a TMDB credential", "https://developer.themoviedb.org/docs/authentication-application") +
      '<button type="submit" class="btn secondary">' + icon("plug", 16) + 'Validate connection</button></div>' +
      feedback(formError) + "</form>";
  }
  if (key === "aiometadata") {
    const form = '<form id="provider-form" data-provider="aiometadata" class="provider-form">' +
      input("Server URL", "url", { type: "url", placeholder: "https://metadata.example.com", required: true,
        note: "Use the HTTPS address Curata can reach, or the internal Docker address if your server allows it." }) +
      input("Configuration UUID", "uuid", { placeholder: "00000000-0000-0000-0000-000000000000", required: true }) +
      input("Configuration password", "password", { type: "password", placeholder: "Enter configuration password", required: true }) +
      '<div class="form-actions server-actions"><span class="muted">' + icon("lock", 14) + ' Read-only validation</span>' +
      '<button type="submit" class="btn secondary">' + icon("plug", 16) + 'Validate connection</button></div></form>';
    const help = '<p class="catalog-help">Curata checks your configuration and asks AIOMetadata to fetch a temporary test shelf. ' +
      'For private Docker setups, add the Curata hostname (usually <code>curata</code>) to ' +
      'Private Hosts Allowed for Addons in the AIOMetadata admin dashboard.</p>';
    const credentials = config.connected ? '<details class="aio-credentials"><summary>Update connection details</summary>' +
      '<p>Enter the same server and configuration UUID to update your saved password.</p>' +
      form + '</details>' : form;
    if (!profile.completed) return providerLine(key) + (config.connected ? catalogAccess(config.catalog_check) : help) +
      credentials + feedback(formError);
    return providerLine(key) + '<div id="aiometadata-sync" aria-live="polite" tabindex="-1"></div>' +
      (config.connected ? "" : help) + credentials + feedback(formError);
  }
  if (key === "tracker") return trackerPanel();
  if (key === "library") return libraryPanel();
  const soon = aiComingSoon();
  let mode = discoveryMode || config.mode || "standard";
  if (soon) mode = "standard";
  if (profile.experimental_editorial && mode === "ai") mode = "standard";
  const aiState = soon ? "coming_soon" : aiFeature(profile, "discovery") === "coming_soon" ? aiFeature(profile, "build") :
    aiFeature(profile, "discovery");
  const radio = (id, glyph, label, desc, state = "available") => '<label class="discovery-option' + (mode === id ? " chosen" : "") +
    (state !== "available" ? " ai-unavailable" : "") + '">' +
    '<input type="radio" name="mode" value="' + id + '"' + (mode === id ? " checked" : "") + (state === "coming_soon" ? " disabled" : "") + '>' +
    '<span class="choice-icon">' + icon(glyph, 20) + '</span><span><strong>' + label + aiBadge(state) + '</strong><small>' + desc +
    '</small></span><span class="radio-marker"></span></label>';
  if (profile.experimental_editorial) {
    return '<form id="provider-form" data-provider="openrouter" class="provider-form discovery-form">' +
      '<div class="options">' + radio("standard", "layer", "Standard Discovery", "Use local discovery and personalization.") +
      radio("editorial", "spark", "Experimental AI Discovery", "GPT-6.2 Sol through a verified zero-data-retention route.") + '</div>' +
      (mode === "editorial" ? '<div class="ai-fields">' + input("OpenRouter API key", "credential", {type: "password", required: !config.connected,
        placeholder: config.connected ? "Saved key · enter to replace" : "Paste an OpenRouter API key"}) +
        input("Monthly budget (USD)", "budget", {type: "number", value: config.budget ?? 2, attrs: 'min="0" max="1000" step="0.01"', required: true}) +
        '<p class="muted">The validation averaged about $0.016 per request, or $0.48 per month at one daily refresh. Choose which automatic shelf to try it on in Studio.</p>' +
        '<button type="submit" class="btn secondary">Validate and save</button></div>' : '') + feedback(formError) + '</form>';
  }
  if (soon) {
    return '<form id="provider-form" data-provider="openrouter" class="provider-form discovery-form">' +
      '<div class="options standard-choices">' + radio("standard", "checkcircle", "Standard Discovery", "Use local discovery and personalization.") +
      radio("editorial", "spark", "Experimental AI Discovery", "", "coming_soon") + '</div>' +
      (!profile.completed ? libraryChooser(true) : "") + '</form>';
  }
  return '<form id="provider-form" data-provider="openrouter" class="provider-form discovery-form">' +
    '<div class="options">' + radio("standard", "layer", "Standard Discovery", "Metadata and tracker-powered recommendations.") +
    radio("ai", "spark", "AI-Enhanced Discovery", "Creative catalog themes with OpenRouter.", aiState) + "</div>" +
    (!profile.completed && mode === "standard" ? libraryChooser(true) : "") +
    (mode === "ai" && !soon ? '<div class="ai-fields">' + providerLine(key) +
      input("OpenRouter API key", "credential", { type: "password", placeholder: config.connected ? "Saved key · enter to replace" : "Paste an OpenRouter API key",
        required: !config.connected }) + presetPicker(config) +
      '<div class="field-pair"><label class="field"><span class="field-label">Privacy</span><select name="privacy">' +
      [["minimal", "Minimal"], ["aggregate", "Aggregate interests"], ["titles", "Include recent titles"]].map(([v, t]) =>
        '<option value="' + v + '"' + selected(config.privacy || "minimal", v) + ">" + t + "</option>").join("") +
      '</select></label>' + input("Monthly budget (USD)", "budget", { type: "number", value: config.budget ?? 2,
        attrs: 'min="0" max="1000" step="0.01"', required: true }) + '</div>' +
      '<p class="muted gate-note">' + icon("lock", 15) + ' ' + h(profile.ai_runtime?.configured || profile.ai_runtime?.state === "invalid" ?
        profile.ai_runtime.reason : "Validate the key and save a preset. Live planning requires deployment approval.") + '</p>' +
      '<div class="form-actions">' + textLink("Browse OpenRouter models", "https://openrouter.ai/models") +
      '<button type="submit" class="btn secondary">Validate and save</button></div></div>' : "") +
    feedback(formError) + "</form>";
}

// ---- Discovery Library (P11): optional local recommendation library; deterministic discovery until it is ready
const LIBRARY_BUSY = ["preparing", "downloading", "verifying", "installing", "updating"];

function libraryState(lib) {
  if (!lib || !lib.enabled) return status("Built-in discovery", "quiet");
  if (lib.status === "ready") return status("Ready", "good");
  if (LIBRARY_BUSY.includes(lib.status)) return status(lib.status_text, "quiet");
  if (lib.status === "previous" || lib.status === "failed") return status(lib.status_text, "quiet");
  if (lib.restore_from) return status("Reinstall needed", "quiet");
  return status(lib.selected ? (lib.source_configured ? "Selected · not installed" : "Saved for later") : "Built-in", "quiet");
}

function librarySize(bytes) {
  return bytes >= 2 ** 30 ? (bytes / 2 ** 30).toFixed(1) + " GiB" : Math.round(bytes / 2 ** 20) + " MiB";
}

function packageDetails(pkg) {
  const facts = pkg.available;
  if (!facts) return "";
  const version = (facts.state === "last_known" ? "Last verified " : "Available ") + facts.version;
  const size = profile.library.bundled ? "" : librarySize(facts.download_bytes) + " full download · ";
  return '<small>' + h(version) + ' · ' + facts.titles.toLocaleString() + ' listed titles</small><small>' +
    size + librarySize(facts.installed_bytes) + ' installed</small>';
}

function librarySourceNote(lib) {
  if (!lib.source_configured) return lib.hybrid_active ?
    "Your installed library still works. Updates need a download source." :
    "No download source configured. A package choice is saved for later. Built-in discovery stays active.";
  if (lib.bundled) {
    if (lib.catalog_checking) return "Checking the libraries in this image…";
    if (lib.packages.some(p => p.available?.state !== "available"))
      return "Curata couldn't verify both libraries in this image. You can keep using your current discovery settings.";
    return "Both libraries are included in this Docker image. You can switch later without another download.";
  }
  if (lib.packages.some((pkg) => pkg.available?.state === "last_known"))
    return "Source unavailable. Last verified package details are shown. An installed library can still work offline.";
  if (lib.catalog_checking && !lib.packages.some((pkg) => pkg.available)) return "Checking package details…";
  if (lib.packages.some((pkg) => !pkg.available)) return "Some package details are unavailable from the download source.";
  return "Sizes include the local model. Existing files can be reused when you switch libraries.";
}

function libraryChooser(onboarding) {
  const lib = profile.library || {packages: []};
  const current = libraryChoice || lib.selected || (onboarding ? (lib.source_configured ? "essential" : "later") : "");
  const option = (id, label, desc, extra = "") => '<label class="discovery-option' + (current === id ? " chosen" : "") + '">' +
    '<input type="radio" name="library" value="' + id + '"' + (current === id ? " checked" : "") + '>' +
    '<span class="choice-icon">' + icon(id === "later" ? "clock" : "layer", 20) + '</span><span><strong>' + label + '</strong><small>' +
    desc + '</small>' + extra + '</span><span class="radio-marker"></span></label>';
  const pkgs = lib.packages.map((p) => option(p.id, h(p.label) + (p.recommended && lib.source_configured ? ' <span class="library-tag">Recommended</span>' : ""),
    h(p.summary), '<span class="library-size" data-library-package="' + h(p.id) + '">' + packageDetails(p) + '</span>'));
  return '<fieldset class="library-chooser"><legend>Discovery Library</legend>' +
    '<p class="muted">Find titles by story, mood and theme locally. No paid AI required.</p>' +
    '<div class="options">' + pkgs.join("") +
    (onboarding && !(lib.bundled && (lib.package || lib.selected)) ?
      option("later", "Decide later", "Use built-in discovery. Add a library later in Integrations.") : "") +
    '</div><p class="muted">' + (profile.evaluation ? "This workspace uses local test packages only. Automatic updates are off." :
      lib.bundled ? "Curata copies your choice to local storage. Built-in discovery works while it installs." :
      "Standard Discovery runs during downloads. Updates are automatic by default.") + '</p>' +
    '<p class="muted" data-library-source aria-live="polite">' + h(librarySourceNote(lib)) + '</p></fieldset>';
}

function libraryPanel() {
  const lib = profile.library || {};
  const busyNow = LIBRARY_BUSY.includes(lib.status);
  const rows = [];
  const row = (label, value) => rows.push('<div class="summary-row"><strong>' + label + '</strong><small>' + value + '</small></div>');
  row("Status", h(lib.status_text || "Built-in discovery available") + (lib.hybrid_active ? " · hybrid discovery active" : " · built-in discovery in use"));
  if (lib.package_label) row("Installed library", h(lib.package_label) + (lib.version ? " · version " + h(lib.version) : ""));
  if (lib.restore_from) row("Before restore", h(lib.restore_from) + " · reinstall from a trusted source");
  if (lib.selected && lib.selected !== lib.package) row("Saved choice", h(lib.packages.find(p => p.id === lib.selected)?.label || lib.selected) + " · not installed");
  if (lib.titles) row("Indexed titles", Number(lib.titles).toLocaleString() + " (" + Number(lib.movies || 0).toLocaleString() +
    " movies, " + Number(lib.series || 0).toLocaleString() + " series)");
  if (lib.installed_bytes) row("Installed size", librarySize(lib.installed_bytes));
  if (lib.hybrid_active && profile.evaluation) row("Library use", "Previews and simulations only");
  else if (lib.hybrid_active) row("Scheduled rotations", lib.rotations === "library" ? "Use the library" :
    "Built-in discovery until you publish a homepage from Homepage Studio. Studio previews already use the library.");
  if (lib.last_success) row("Last successful update", formatTime(lib.last_success));
  if (busyNow && lib.progress && lib.progress.total) {
    const pct = Math.min(100, Math.round(100 * lib.progress.downloaded / lib.progress.total));
    row("Progress", pct + "% of " + librarySize(lib.progress.total));
  }
  if (lib.error) row("Last problem", h(lib.error) + (lib.retry_at && !profile.evaluation ? " Curata retries at " + formatTime(lib.retry_at) + "." : ""));
  return '<div class="library-panel">' + providerLine("library") + exampleStrip("library") +
    '<div class="library-facts">' + rows.join("") + '</div>' +
    (profile.evaluation ? '<p class="muted">After switching, generate a new preview to compare the same layout.</p>' :
      '<label class="check-line"><input type="checkbox" name="library-auto"' + (lib.auto_update !== false ? " checked" : "") +
      '> ' + (lib.bundled ? "Use newer library versions included with image updates" : "Update automatically") +
      '</label>') + libraryChooser(false) +
    '<div class="form-actions">' + button("Check for updates", "library-check", {glyph: "refresh", disabled: busyNow || !lib.source_configured}) +
    button(lib.source_configured ? "Use this library" : "Save preference", "library-save",
      {kind: "primary", glyph: "check", disabled: busyNow}) + '</div>' +
    (lib.package || lib.selected ? '<div class="disconnect-row">' + button("Remove library", "library-remove", {kind: "ghost", glyph: "trash"}) + '</div>' : "") +
    feedback(formError) + '</div>';
}

function watchLibrary() {
  clearTimeout(libraryTimer);
  const lib = profile?.library;
  if (!lib || (!lib.catalog_checking && !LIBRARY_BUSY.includes(lib.status)) ||
      (profile.completed ? integration !== "library" : profile.step !== 4)) return;
  libraryTimer = setTimeout(async () => {
    try {
      const updated = await request("/api/state");
      if (!profile.user || updated.user !== profile.user) return;
      profile.library = updated.library;
      if (integration === "library" && (lib.status !== updated.library.status || LIBRARY_BUSY.includes(lib.status))) {
        render();
        return;
      }
      for (const pkg of updated.library.packages) {
        const details = document.querySelector('[data-library-package="' + pkg.id + '"]');
        if (details) details.innerHTML = packageDetails(pkg);
      }
      const note = document.querySelector("[data-library-source]");
      const source = librarySourceNote(updated.library);
      if (note && note.textContent !== source) note.textContent = source;
      watchLibrary();
    } catch {
      libraryTimer = setTimeout(watchLibrary, 4000);
    }
  }, 2000);
}

async function saveLibrary(payload) {
  profile.library = await request("/api/library", payload);
  libraryChoice = "";
}

function currentPreset(config) {
  const catalog = profile.ai_presets;
  if (config.preset) return config.preset;
  const legacy = catalog.presets.find((p) => p.primary && p.primary.id === config.model);
  return legacy ? legacy.id : catalog.default;
}

function usd(value) {
  return "$" + (value < 0.01 ? value.toFixed(4) : value.toFixed(2));
}

function presetPicker(config) {
  const catalog = profile.ai_presets, chosen = currentPreset(config);
  const spec = catalog.presets.find((p) => p.id === chosen);
  const cost = (p) => p.primary?.measured ? "About " + usd(p.primary.measured.usd_per_plan) + " per plan" :
    "Priced from OpenRouter when saved";
  const options = catalog.presets.map((p) => '<label class="discovery-option preset-option' + (p.id === chosen ? " chosen" : "") + '">' +
    '<input type="radio" name="preset" value="' + h(p.id) + '"' + (p.id === chosen ? " checked" : "") + '>' +
    '<span><strong>' + h(p.label) + (p.recommended ? ' <span class="preset-tag">Recommended</span>' : "") + '</strong>' +
    '<small>' + h(p.description) + '</small><small class="preset-cost">' + h(cost(p)) + '</small></span>' +
    '<span class="radio-marker"></span></label>').join("");
  const notes = config.preset === "custom" && Array.isArray(config.notes) ? config.notes : [];
  const fallback = spec.fallback;
  return '<fieldset class="preset-picker"><legend class="field-label">Model preset</legend><div class="options">' + options + "</div></fieldset>" +
    '<div class="custom-model"' + (chosen === "custom" ? "" : " hidden") + ">" +
    input("Model ID", "model", { value: config.preset === "custom" ? config.model || "" : "", placeholder: "provider/model",
      required: true, note: "A specific paid model with structured output. Routers and free variants cannot be cost-bounded.",
      attrs: chosen === "custom" ? "" : "disabled" }) +
    (notes.length ? '<ul class="preset-notes">' + notes.map((n) => "<li>" + h(n) + "</li>").join("") + "</ul>" : "") + "</div>" +
    '<label class="toggle-field preset-fallback"' + (fallback ? "" : " hidden") + '><input type="checkbox" role="switch" name="fallback"' +
    (config.fallback === false ? "" : " checked") + (fallback ? "" : " disabled") + '><em class="fallback-copy">Fall back to <b>' +
    h(fallback ? fallback.label : "") + "</b> if the primary model is unavailable</em>" + switchState() + "</label>";
}

function choosePreset(form, id) {
  const spec = profile.ai_presets.presets.find((p) => p.id === id);
  form.querySelectorAll(".preset-option").forEach((el) => el.classList.toggle("chosen", el.querySelector("input").checked));
  const custom = form.querySelector(".custom-model");
  custom.hidden = id !== "custom";
  custom.querySelector('input[name="model"]').disabled = id !== "custom";
  const fallback = form.querySelector(".preset-fallback");
  fallback.hidden = !spec.fallback;
  fallback.querySelector("input").disabled = !spec.fallback;
  if (spec.fallback) fallback.querySelector("b").textContent = spec.fallback.label;
}

const keyTrackers = {
  mdblist: {
    reads: "watch history, ratings, your watchlist and playback progress",
    help: "Get a key in Preferences → API", url: "https://mdblist.com/preferences/",
  },
  pmdb: {
    reads: "movie and episode history, your watchlist and playback progress",
    help: "Open PublicMetaDB", url: "https://publicmetadb.com/",
  },
};

const trackerLogos = {simkl: "simkl.ico", mdblist: "mdblist.ico", pmdb: "pmdb.svg", trakt: "trakt.svg"};

function trackerPanel() {
  const active = activeTracker(profile);
  const job = profile.trakt_job, sync = profile.sync_job;
  const pending = busy(job), syncing = busy(sync);
  const waiting = syncing && sync.result?.provider === "simkl" && sync.result.code;
  const current = profile.integrations[active];
  const connected = current?.connected && current.synced_at && !current.reauthorize && !current.pending_store;
  const live = connected && profile.completed ? active : "";
  const chosen = pending ? "trakt" : waiting ? "simkl" : trackerChoice ?? (live ? "" : active);
  const error = formError || (sync?.status === "failed" && sync.id !== dismissedSync ? sync.message :
    chosen === "trakt" && job?.status === "failed" && !profile.integrations.trakt.connected ? job.message : "");
  const loading = waiting ? simklDevice(sync.result) : syncing ?
    '<p class="muted device-note" role="status"><span class="spinner"></span> ' +
      h(sync.message || "Syncing preferences…") + '</p>' : "";
  const options = Object.keys(trackerLogos).filter(key => key !== live).map(key => {
    const name = trackerLabels[key], config = profile.integrations[key] || {};
    const open = chosen === key;
    const ready = config.connected && !config.reauthorize;
    const saved = ready && config.synced_at && !config.pending_store;
    const state = config.reauthorize ? "Reconnect" : key === active && saved ? "Active" : saved ? "Saved connection" :
      ready ? "Ready to sync" : config.cached ? "Cached" : profile.completed ? "Available" : "";
    const disabled = pending || syncing ? " disabled" : "";
    const select = ' data-action="tracker-select" data-key="' + key + '"' + disabled;
    const controls = ready && !pending ?
      button(!saved ? "Sync now" : key === active ? "Refresh" : "Use " + name, key + "-sync", {disabled: syncing}) :
      profile.completed && !open ? button(config.reauthorize ? "Reconnect" : "Connect", "tracker-select",
        {disabled: syncing || pending, extra: 'data-key="' + key + '" aria-label="Connect ' + name + '"'}) : "";
    const row = '<div class="tracker-row"><button type="button" class="tracker-option' + (open ? " chosen" : "") +
      '"' + select + ' aria-expanded="' + open + '" aria-pressed="' + open + '">' + providerLogo(key, name, trackerLogos[key]) +
      '<span><strong>' + name + '</strong>' + (state ? '<small class="' + (state === "Active" ? "tracker-active" : "") +
       '">' + state + '</small>' : "") + '</span>' + icon(open ? "down" : "chevron", 16) + '</button>' +
      controls + '</div>';
    if (!open) return row;
    const details = key === "trakt" ? traktPanel(config, pending, job, syncing) :
      key === "simkl" ? simklPanel(config, syncing, active) :
      !ready && !syncing ? trackerKeyForm(key, config) : "";
    const schedule = key === "pmdb" && ready ? '<p class="muted device-note">Disconnect before using a different key.</p>' : "";
    const change = active && active !== key && !syncing ? '<p class="muted device-note">' + trackerLabels[active] +
      ' stays active until you sync ' + name + '. Each tracker keeps a separate history.</p>' : "";
    return '<div class="tracker-expanded">' + row + change +
      (config.connected && !pending ? trackerActions(key, config, syncing) : "") + schedule +
      loading + feedback(error) + details + '</div>';
  }).join("");
  return (live ? activeCard(live, current, pending || syncing, !chosen || chosen === live) :
    profile.completed && !active ? '<div class="tracker-empty"><h3>No active tracker</h3>' +
      '<p>Choose a service below to sync your history.' + (profile.taste_available && profile.questionnaire ?
        ' You can also personalize your shelves with ' + button("taste questions", "taste-questions", {
          kind: "ghost", extra: 'aria-haspopup="dialog"'}) +
        '.' : "") + '</p></div>' : "") +
    (chosen && chosen !== live ? "" : loading + feedback(error)) +
    (profile.completed ? '<h3 class="tracker-subhead">' + (live ? "Other trackers" : "Trackers") + '</h3>' : "") +
    '<div class="tracker-list" role="group" aria-label="Tracker settings">' + options + '</div>' +
    '<p class="muted device-note">' + icon("lock", 14) + ' Curata only reads your tracker data.</p>';
}

function trackerActions(key, config, disabled) {
  return '<div class="form-actions tracker-actions"><span class="muted">' +
    (config.username ? '<strong>' + h(config.username) + '</strong><br>' : '') +
    (config.synced_at ? 'Last successful sync ' + formatTime(config.synced_at) : "Ready to sync") + '</span>' +
    button("Disconnect", key + "-disconnect", {kind: "ghost danger", disabled}) + '</div>';
}

function activeCard(key, config, disabled, showSettings) {
  const name = trackerLabels[key];
  const schedule = key === "pmdb" && !profile.evaluation && !profile.recovery_pending ?
    'Curata checks PublicMetaDB every six hours.' :
    key === "simkl" ? "Choose Refresh to sync SIMKL manually." : "";
  return '<div class="current-tracker" data-key="' + key + '"><div class="tracker-title">' +
    providerLogo(key, name, trackerLogos[key]) + '<h3>' + name + '</h3>' +
    '<span class="tracker-active">' + icon("check", 14) + 'Active</span>' +
    button("Refresh", key + "-sync", {disabled, glyph: "refresh"}) + '</div>' +
    '<div class="tracker-stats"><div data-history-counts></div><span>' + icon("checkcircle", 15) +
      'Synced ' + formatTime(config.synced_at) + '</span></div>' +
    '<div data-history-art></div><div class="tracker-links">' +
    (profile.taste_available ? button("View Taste Profile", "taste-profile", {kind: "ghost", glyph: "arrow"}) : "") +
    (schedule ? '<span class="muted">' + schedule + '</span>' : '') +
    '<details class="tracker-settings"><summary>Connection details' + icon("chevron", 15) + '</summary>' +
    trackerActions(key, config, disabled) +
    (key === "simkl" ? '<p class="muted">Disconnect before switching SIMKL accounts.</p>' :
      key === "pmdb" ? '<p class="muted">Disconnect before using a different key.</p>' :
      key === "trakt" && showSettings && !disabled ? traktApplication() : "") + '</details></div></div>';
}

// Never reuse history from a different account, an earlier render, or a pending tracker change.
async function showTrackerHistory() {
  const panel = app.querySelector(".current-tracker");
  const context = profile;
  if (!panel || !context.taste_available || busy(context.sync_job) || busy(context.trakt_job)) return;
  const key = panel.dataset.key;
  const current = () => panel.isConnected && integration === "tracker" && profile === context &&
    activeTracker(context) === key && !busy(context.sync_job) && !busy(context.trakt_job);
  let data;
  try {
    data = await request("/api/taste");
  } catch {
    // Tracker management remains available if the independent taste snapshot cannot be read.
    return;
  }
  if (!current() || data?.state !== "ready" || data.source !== key ||
      data.synced_at !== context.integrations[key].synced_at ||
      !["movie", "series"].every(type => Number.isInteger(data.kinds?.[type]?.distinct_watched) &&
        Array.isArray(data.kinds[type].examples))) return;
  const count = (type, noun, glyph) => {
    const n = data.kinds[type].distinct_watched;
    return '<span>' + icon(glyph) + '<strong>' + h(n.toLocaleString()) + '</strong> ' + noun +
      (type === "movie" && n !== 1 ? "s" : "") + '</span>';
  };
  panel.querySelector("[data-history-counts]").innerHTML = count("movie", "movie", "film") + count("series", "series", "tv");
  const area = panel.querySelector("[data-history-art]");
  function artwork() {
    if (!current()) return;
    const visible = tasteExamples(data, context).filter(item => key !== "simkl" || simklLink(item.title, item.simkl_url));
    const cards = visible.slice(0, 6).filter(item => item.poster).map(item => {
      const source = key === "simkl" ? simklLink(item.title, item.simkl_url) : "";
      return '<figure><img src="' + h(item.poster) + '" alt="' + h(item.title) +
        '" loading="lazy" referrerpolicy="no-referrer" width="140" height="210">' + source + '</figure>';
    });
    area.innerHTML = '<div class="history-covers">' + cards.join("") + '</div>' + artworkControl(data, context);
    for (const link of area.querySelectorAll(".simkl-source")) {
      link.setAttribute("aria-label", link.textContent);
      link.querySelector("span").textContent = "SIMKL";
    }
    for (const image of area.querySelectorAll("figure > img")) {
      image.addEventListener("error", () => image.closest("figure")?.remove(), {once: true});
    }
    bindArtwork(area, data, context, focus => {
      const restore = focus || document.activeElement === area.querySelector("[data-taste-art]");
      artwork();
      if (restore) area.querySelector("[data-taste-art]")?.focus({preventScroll: true});
    }, "tracker");
  }
  artwork();
}

const simklReads = "movie, show and anime history, Plan to Watch, ratings and playback progress";

function simklPanel(config, syncing, active) {
  if (syncing) return "";
  if (config.connected && !config.reauthorize) {
    return '<p class="muted device-note">' + (active === "simkl" ?
      'Choose Refresh to sync your SIMKL activity manually.' : 'Choose Use SIMKL to read your latest activity.') +
      ' Disconnect before switching SIMKL accounts.</p>';
  }
  const reconnect = config.connected && config.reauthorize;
  return '<form id="provider-form" data-provider="simkl" class="provider-form simkl-app">' +
    '<p class="muted" id="simkl-help">' + (reconnect ?
      'Approve access again with the same SIMKL account. Leave the field blank to reuse your saved Client ID.' :
      'In SIMKL developer settings, register an <strong>AUTH V2</strong> app. Choose <strong>TV, devices &amp; command line</strong>. ' +
      'You only need the Client ID.') + '</p>' +
    input("SIMKL Client ID", "client_id", {type: "password", required: !reconnect,
      placeholder: reconnect ? "Use saved Client ID" : "Paste your Client ID", attrs:
        'spellcheck="false" autocapitalize="off" aria-describedby="simkl-help"'}) +
    '<p class="muted">Approve a PIN on SIMKL to sync ' + simklReads + '.</p>' +
    '<div class="form-actions">' + textLink("SIMKL developer settings", "https://simkl.com/settings/developer/") +
    '<button type="submit" class="btn secondary">' + icon("plug", 16) + 'Get a PIN</button></div></form>';
}

function simklDevice({code, expires_at}) {
  // Only a user code belongs in the browser. Keep the approval destination fixed.
  const link = "https://simkl.com/pin?user_code=" + encodeURIComponent(code);
  return '<section class="device-panel simkl-device" aria-label="SIMKL approval">' +
    '<div role="status"><p><strong>Waiting for SIMKL approval</strong></p>' +
    '<p>Open SIMKL here or enter this PIN at simkl.com/pin on another device. Choose Allow to finish.</p>' +
    '<code>' + h(code) + '</code><p class="muted">Expires ' + h(formatTime(expires_at)) +
    '. Curata will sync after approval.</p></div>' +
    '<div class="form-actions">' + textLink("Open SIMKL", link) +
    button("Cancel", "simkl-cancel", {kind: "ghost"}) + '</div></section>';
}

function trackerKeyForm(key, config) {
  const provider = keyTrackers[key], pmdb = key === "pmdb";
  const reconnect = pmdb ? "Try the same key again if access has been restored. To use a different key, disconnect first." :
    "MDBList rejected the saved key. Enter a new key for the same account.";
  return '<form id="provider-form" data-provider="' + key + '" class="provider-form tracker-key ' + key + '-app">' +
    (config.reauthorize ? '<p class="muted">' + reconnect + '</p>' : '') +
    input(trackerLabels[key] + " API key", "credential", {type: "password", required: true, placeholder: "Paste your API key",
      attrs: 'spellcheck="false" autocapitalize="off" aria-describedby="tracker-help"' +
        (pmdb ? ' pattern="pm-[A-Za-z0-9]{60}" title="Use pm- followed by 60 letters or digits."' : "")}) +
    '<p class="muted" id="tracker-help">' +
    (pmdb && !config.reauthorize ? 'In PublicMetaDB, choose Settings → API to create your key. ' : '') +
    'Sync ' + provider.reads + '. ' +
    'Curata encrypts your key on this server.</p>' +
    '<div class="form-actions">' + textLink(provider.help, provider.url) +
    '<button type="submit" class="btn secondary">' + icon("plug", 16) +
    (config.reauthorize ? 'Reconnect and sync' : 'Connect and sync') + '</button></div></form>';
}

function traktPanel(config, pending, job, syncing) {
  const connect = !pending && (!config.connected || config.reauthorize);
  return (connect ? '<div class="form-actions tracker-actions trakt-primary"><span class="muted">' +
    (config.reauthorize ? "Trakt authorization expired." : profile.trakt_available ?
      "Approve access with a Trakt device code." : "Save your Trakt application below to connect.") + "</span>" +
    button(config.reauthorize ? "Reconnect" : "Connect", "trakt-connect",
      {disabled: syncing || !profile.trakt_available, glyph: "chevron", kind: "small"}) + '</div>' : "") +
    (pending ? '<div class="device-panel">' +
      (job.result?.code ? '<div><p>Use this code to approve the connection on Trakt.</p><code>' + h(job.result.code) + "</code></div>" +
      textLink("Open Trakt activation", h(job.result.url)) : '<p><span class="spinner"></span> Requesting a device code…</p>') +
      button("Cancel", "trakt-cancel", {kind: "ghost"}) + "</div>" : "") +
    (!config.connected && config.cached ? '<p class="muted device-note">Preferences saved ' + formatTime(config.synced_at) +
      '. Reconnect Trakt to update them.</p>' : "") +
    (config.connected && config.pending_store ? '<p class="muted device-note">' + h(config.username || "This Trakt account") +
      ' differs from the account your saved preferences came from. Curata switches to it after its first successful sync.</p>' : "") +
    traktApplication();
}

function traktApplication() {
  // The owner's own Trakt API application: Curata never borrows another app's keys. Current Trakt apps have a client
  // ID only; a secret exists only for older apps or apps Trakt approved for one. Both are sealed on the server and
  // never shown again; the client ID is shown by its last four characters only.
  const app = profile.integrations.trakt_app || {};
  return '<form id="provider-form" data-provider="trakt_app" class="provider-form trakt-app">' +
    '<h3 class="field-label">Trakt application</h3>' +
    '<p class="muted">Set <code>urn:ietf:wg:oauth:2.0:oob</code> as your Trakt app’s redirect URI. ' +
    'New apps need only a Client ID for sign-in and automatic renewal.</p>' +
    (app.configured ? '<p class="trakt-app-state">' + status("Application saved · client ID …" + app.client_hint +
      (app.has_secret ? " · client secret saved" : ""), "good") + '</p>' : "") +
    '<div class="trakt-app-fields">' + input("Client ID", "client_id", {type: "password", required: true,
      placeholder: app.configured ? "Enter to replace the saved application" : "Paste your Trakt client ID"}) +
    input("Client secret (optional)", "client_secret", {type: "password", attrs: 'aria-describedby="trakt-secret-help"',
      placeholder: app.has_secret ? "Saved · leave blank to keep it" : "Leave blank for new apps",
    }) + '</div><p class="muted" id="trakt-secret-help">Use a secret only for older apps or when Trakt issues one. ' +
    'Changing the application requires reconnecting. Curata keeps your saved preferences.</p>' +
    '<div class="form-actions">' + textLink("Create a Trakt application", "https://trakt.tv/oauth/applications/new") +
    (app.configured && !profile.integrations.trakt.connected ?
      button("Remove", "disconnect", {kind: "ghost", extra: 'data-key="trakt_app"'}) : "") +
    '<button type="submit" class="btn secondary">Save application</button></div></form>';
}

function summary() {
  const {tmdb, aiometadata, openrouter} = profile.integrations;
  const source = activeTracker(profile), tracker = profile.integrations[source] || {};
  const lib = profile.library;
  const questions = profile.questionnaire;
  const track = tracker.reauthorize ? "Reconnect " + trackerLabels[source] :
    tracker.synced_at && source ? trackerLabels[source] + (tracker.cached && !tracker.connected ? " · Cached" : "") :
      tracker.connected ? "Ready to sync" : "Set up later";
  const method = aiComingSoon() || !openrouter.connected || openrouter.mode === "standard" ? "Standard" : "OpenRouter";
  const library = lib?.package_label || lib?.packages?.find(p => p.id === lib.selected)?.label;
  const choice = library ? library + " library" + (lib.hybrid_active ? "" : " · Selected") : "Built-in discovery";
  const line = (step, label, value) => '<button type="button" data-action="setup-review" data-step="' + step + '">' +
    '<strong>' + label + '</strong><span>' + h(value) + '</span>' + icon("chevron", 15) + '</button>';
  return '<div class="ready-summary">' +
    line(1, "Account", profile.user) +
    line(2, "Metadata", tmdb.connected ? "TMDB" : "Set up later") +
    line(3, "Tracker", track) +
    line(4, "Discovery", method + " · " + choice) +
    (questions ? line(4, "Taste questions", questions.size ?
      questions.answered + " of " + questions.size + " answered" + (questions.enabled ? "" : " · Off") : "Set up later") : "") +
    line(5, "Server", profile.evaluation ? "Publishing disabled" : aiometadata.connected ?
      "AIOMetadata · " + aiometadataStatus().label : "Private draft") +
    '</div>';
}

const headings = {
  1: ["Create your account", "Start with a local owner account. You can connect services now or add them later in Integrations."],
  2: ["Connect your metadata provider", "Connect The Movie Database to find new titles and bring posters, cast and genres to your shelves."],
  3: ["Personalize your experience", "Use your viewing history for personal suggestions. You can also start with taste questions in the next step."],
  4: ["Set up discovery", "Choose how Curata finds themes and recommendations."],
  5: ["Connect AIOMetadata", "Connect your server for publishing. You can edit a private draft without a server."],
  6: ["Review your setup", ""],
};

function wizard(previousExample) {
  const login = !profile.user && !profile.needs_owner;
  const step = profile.step || 1;
  let [title, subhead] = login ? ["Welcome back", "Sign in to your Curata workspace."] : headings[step];
  const offline = profile.evaluation && profile.evaluation !== "personal";
  if (offline && (step === 2 || step === 3)) {
    title = step === 2 ? "Metadata" : "Viewing history";
    subhead = "This setup walkthrough stays offline.";
  }
  if (profile.evaluation && step === 5) {
    title = "Your preview stays private";
    subhead = "Only this workspace stores your draft and preview history.";
  }
  if (profile.evaluation && !profile.user && !login) {
    subhead = profile.evaluation === "personal" ? "Create a separate local login. Provider access needs your confirmation." :
      "Offline review. Use a disposable login and skip provider setup.";
  }
  if (step === 6) {
    const tracker = profile.integrations[activeTracker(profile)] || {};
    subhead = offline ? "You can design shelves here. This empty workspace has no provider data for automatic previews." :
      !profile.integrations.tmdb.connected ?
      "You can design shelves now. Connect TMDB in Integrations for fresh recommendations. Without cached titles, automatic previews will be empty." :
      profile.questionnaire?.active ?
      "Your answers can help shape personalized shelves. Generate a private preview in Studio to see your suggestions." :
      !tracker.synced_at ? (tracker.connected ?
        "Refresh your tracker under Integrations to sync your history. Until then you’ll get general suggestions." :
        "Start with general recommendations. Choose the suggested layout for a private preview. Connect a tracker later for personal suggestions.") :
      "Choose the suggested layout for a private preview using saved preferences. With little history, some shelves will use general recommendations.";
  }
  const word = login ? "Local sign-in" : "Step " + step + " of 6";
  let content;
  let footer = "";
  if (!profile.user) {
    content = '<form id="account-form" data-mode="' + (login ? "login" : "setup") + '">' +
      input("Username", "username", { placeholder: "Your username", autocomplete: "username", required: true }) +
      input("Password", "password", { type: "password", placeholder: login ? "Enter your password" : "At least 12 characters",
        autocomplete: login ? "current-password" : "new-password", required: true, attrs: login ? '' : 'minlength="12"' }) +
      (login ? "" : input("Confirm password", "confirm", { type: "password", placeholder: "Re-enter your password",
        autocomplete: "new-password", required: true })) +
      (profile.claim_required ? input("One-time setup code", "setup_code", {type: "password", autocomplete: "one-time-code",
        required: true, placeholder: "Code from the Curata host", note: "Codes expire after 15 minutes."}) +
        '<details class="account-help"><summary>Get a setup code</summary><p>Run this on your Docker host.</p>' +
        '<code>docker compose exec curata python -m dashboard.account setup-code --data-dir /data</code>' +
        '<p>For a native install, run the Python command using your own data directory.</p></details>' : "") +
      (login ? '<details class="account-help"><summary>Forgot your password?</summary>' +
        '<p>Ask the person who runs this instance to stop Curata and run the local password reset command. ' +
        'Resetting your password signs you out on every device. Your homepage and connections stay intact.</p></details>' : "") +
      feedback(formError) +
      '<div class="wizard-footer account-footer"><span class="muted">' + icon("lock", 15) + ' Local account</span>' +
      '<button class="btn primary" type="submit">' + (login ? "Sign in" : "Create account") + icon("arrow", 17) + '</button></div></form>';
  } else {
    if (step === 1) {
      title = "Your account is ready";
      subhead = "You’re signed in as " + profile.user + ".";
      content = '<div class="provider-line"><span class="choice-icon">' + icon("checkcircle", 22) +
        '</span><strong>Local owner account</strong>' + status("Created", "good") + "</div>";
    } else {
      content = step === 6 ? summary() : providerForm(providers[step - 2][0]);
      if (step === 4) content += questionOffer(profile.questionnaire, true);
    }
    const key = providers[step - 2]?.[0];
    const config = profile.integrations[key === "tracker" ? activeTracker(profile) : key];
    const skip = step > 1 && step < 6 && !(profile.evaluation && step === 5) &&
      !config?.connected && !config?.cached && !(step === 3 && busy(profile.sync_job));
    footer = '<div class="wizard-footer">' + (step > 1 ? button("Back", "back", {kind: "ghost", glyph: "back"}) : '<span></span>') +
      '<div class="wizard-next">' + (skip ? button(step === 4 ? "Skip" : "Set up later", "skip", {kind: "ghost"}) : "") +
      button(step === 6 ? "Open Studio" : "Next", "next", {kind: "primary", glyph: "arrow",
        disabled: step === 3 && busy(profile.sync_job)}) + '</div></div>';
  }
  document.title = (login ? "Sign in" : title) + " · Curata";
  app.innerHTML = header(profile.user ? button("Sign out", "logout", {kind: "ghost", glyph: "logout"}) : "") +
    '<main class="wizard" data-setup-step="' + (login ? "login" : step) + '"><div class="setup-frame">' +
    (login ? "" : progress(step)) + '<section class="setup-main">' +
    '<div class="setup-content"><span class="eyebrow step-label">' + word + '</span>' +
    '<h1 tabindex="-1">' + h(title) + '</h1><p class="setup-lead">' + h(subhead) + '</p>' + content +
    (step === 2 ? '<small class="attribution">' + h(profile.attribution) + '</small>' : '') +
    footer + '</div></section><aside class="setup-rail">' + example(step) + '</aside></div></main>' +
    '<footer class="site-footer"><span>Curata</span><span>Self-hosted media discovery</span></footer>';
  unmountExample = mountExample(app.querySelector("[data-example]"), login ? "login" : step, previousExample);
}

function sectionNavigation(settings, section) {
  return (
    '<nav class="integration-nav" aria-label="' + section + '">' +
    settings.map(([key, name, glyph, state]) => '<button type="button" class="integration-link' +
      (key === integration ? ' active" aria-current="page' : '') + '" data-action="integration-select" data-key="' + key + '">' +
      icon(glyph, 20) + '<span><strong>' + name + '</strong><small' +
      (key === "aiometadata" && aiometadataStatus().kind === "blocked" ? ' class="blocked"' : '') +
      '>' + h(state) + '</small></span>' +
      icon(key === "openrouter" && aiComingSoon() ? "lock" : "chevron", 15) + '</button>').join("") + '</nav>' +
    '<label class="compact-provider">Section<select id="provider">' + settings.map(([key, name, glyph, state]) =>
      '<option value="' + key + '"' + selected(key, integration) + '>' + name +
      (section === "Integrations" ? ' · ' + h(state) : '') + '</option>').join("") +
    '</select></label>'
  );
}

const settingsSections = [
  ["trailers", "Trailers", "film", "Playback and language"],
  ["account", "Account", "lock", "Password and sessions"],
];

function settingsScreen() {
  return '<section class="integration-screen preferences-screen"><h1 tabindex="-1">Settings</h1>' +
    '<p class="setup-lead">Manage playback preferences and your Curata account.</p>' +
    '<div class="integrations-layout">' + sectionNavigation(settingsSections, "Settings") +
    '<div class="integration-form" data-setting="' + integration + '">' +
    (integration === "account" ? accountSettings() : trailerSettings()) + '</div></div></section>';
}

function trailerSettings() {
  const prefs = trailerPreferences();
  const row = (key, label, hint, labels) => '<label class="preference-row"><span><strong>' + label +
    '</strong><small id="hint-' + key + '">' + hint + '</small></span><select aria-label="' + label +
    '" aria-describedby="hint-' + key + '" name="' + key + '"' +
    (key === "delay" && prefs.autoplay === "off" ? ' disabled' : '') + '>' +
    trailerOptions[key].map((value, i) => '<option value="' + value + '"' + selected(prefs[key], value) +
      '>' + (labels ? labels[i] : value + ' seconds') + '</option>').join("") + '</select></label>';
  return '<h2>Trailers</h2><p class="integration-intro">Choose how trailers play when you open a title.</p>' +
    '<div class="trailer-preferences">' +
    row("autoplay", "Autoplay", "YouTube may show ads. Choose “Vimeo only” to start YouTube trailers manually.",
      ["All trailers", "Vimeo only", "Off"]) +
    row("delay", "Countdown", "How long to wait before a trailer starts.") +
    row("sound", "Starting audio", "Your browser may require a click to play sound.", ["Muted audio", "Sound on"]) +
    row("language", "Preferred language", "If unavailable, Curata will try another language.",
      ["Browser language", "Original language", "English"]) + '</div>' +
    '<div class="preference-status" role="status">Changes save automatically in this browser.</div>';
}

function accountSettings() {
  const newPassword = {type: "password", autocomplete: "new-password", required: true, attrs: 'minlength="12" maxlength="256"'};
  return '<h2>Account</h2><p class="integration-intro">Signed in as <strong>' + h(profile.user) + '</strong></p>' +
    '<form id="password-form" class="provider-form">' +
    '<h3>Change password</h3><p class="muted">Changing your password signs you out on every device.</p>' +
    '<input type="hidden" name="username" autocomplete="username" value="' + h(profile.user) + '">' +
    input("Current password", "current_password", {type: "password", autocomplete: "current-password", required: true}) +
    input("New password", "password", {...newPassword, placeholder: "At least 12 characters"}) +
    input("Confirm new password", "confirm", newPassword) + feedback(formError) +
    '<div class="form-actions"><button class="btn primary" type="submit">' + icon("lock", 16) + 'Change password</button></div></form>' +
    '<div class="disconnect-row account-sessions"><div><h3>Sessions</h3>' +
    '<p class="muted">End all Curata sessions, including this one.</p></div>' +
    button("Sign out everywhere", "logout-all", {glyph: "logout"}) + '</div>';
}

function integrationScreen() {
  const {tmdb, aiometadata, openrouter} = profile.integrations;
  const lib = profile.library;
  const connection = cfg => cfg?.connected ? "Connected" : cfg?.cached ? "Cached" : "Available";
  const tracker = activeTracker(profile);
  const settings = [
    ["tracker", "Tracker", "clock", trackerLabels[tracker] || "Choose a tracker", "Viewing history",
      "One tracker at a time informs your recommendations. Each history stays separate."],
    ["tmdb", "TMDB", "film", connection(tmdb), "Title metadata",
      "Add posters, credits and title details to your shelves."],
    ["library", "Discovery Library", "layer", lib?.package_label || "Built-in", "Discovery Library",
      "Find titles with related stories, moods and themes using a local library."],
    ...(!profile.evaluation ? [["aiometadata", "AIOMetadata", "server", aiometadataStatus().label, "Homepage publishing",
      aiometadata.connected ? "Manage where Curata publishes your shelves and sends automatic updates." :
        "Connect your AIOMetadata configuration to publish from Homepage Studio."]] : []),
    ["openrouter", "OpenRouter", "spark", aiComingSoon() ? "Coming soon" : connection(openrouter), "Discovery method",
      "Choose how Curata finds themes and titles."],
  ];
  const selectedProvider = settings.find(([key]) => key === integration);
  return '<section class="integration-screen"><h1 tabindex="-1">Integrations</h1>' +
    '<p class="setup-lead">Manage the services that shape your homepage.</p>' +
    '<div class="integrations-layout">' + sectionNavigation(settings, "Integrations") +
    '<div class="integration-form" data-setting="' + integration + '"><h2>' + selectedProvider[4] + '</h2>' +
    '<p class="integration-intro">' + selectedProvider[5] + '</p>' + providerForm(integration) +
    (integration === "openrouter" && !aiComingSoon() && (discoveryMode || openrouter.mode || "standard") === "standard" ?
      button("Save discovery preference", "save-standard", {kind: "primary", glyph: "check"}) : "") +
    (integration !== "tracker" && integration !== "library" && !(integration === "openrouter" && aiComingSoon()) && profile.integrations[integration]?.connected ?
      '<div class="disconnect-row">' + button("Disconnect " + selectedProvider[1], "disconnect", {kind: "ghost danger", glyph: "plug", extra: 'data-key="' + integration + '"'}) + '</div>' : "") +
    (integration === "tmdb" ? '<section class="tmdb-credits" aria-labelledby="tmdb-credits-title">' +
      '<h3 id="tmdb-credits-title">Credits</h3>' + providerLogo("tmdb") +
      '<p class="attribution">' + h(profile.attribution) + '</p></section>' : '') + "</div></div></section>";
}

function selectIntegration(key, focus = true) {
  if (key === "aiometadata" && profile.evaluation) return;
  integration = key;
  trackerChoice = null;
  discoveryMode = "";
  formError = "";
  render();
  if (!focus) return focusTitle();
  const picker = app.querySelector("#provider");
  const selected = picker.offsetWidth ? picker : app.querySelector(".integration-link.active");
  selected.focus({preventScroll: true});
}

async function openTaste() {
  const active = builder;
  const data = await request("/api/taste");
  if (active !== builder) return;
  if (data.questionnaire && data.questionnaire.revision !== profile.questionnaire?.revision) {
    // Another tab may have changed the active answers while Studio was open.
    await refreshQuestionViews();
    if (active !== builder) return;
  }
  taste = data;
  if (data.questionnaire) profile.questionnaire = data.questionnaire;
  integration = "taste";
  render();
  focusTitle();
}

async function refreshQuestionViews() {
  // Keep local draft edits. A change in another tab could have invalidated or replaced a prepared rotation.
  const active = builder;
  active.published.prepared = [];
  active.selectedSnapshot = "auto";
  await refreshTrackerViews();
  if (active !== builder) return;
  try {
    active.published = await request("/api/snapshots");
    await active.refreshPublication();
  } catch {
    notice("Reload Studio to check the latest rotation status.", true);
  }
}

async function editQuestions(resume = false) {
  const {summary, changed} = await openQuestionnaire(profile.questionnaire, resume === true);
  profile.questionnaire = summary;
  if (taste) taste.questionnaire = summary;
  if (changed && builder) {
    if (taste) taste.comparison = [];
    await refreshQuestionViews();
  }
  if (integration === "taste") {
    render();
    if (changed) notice("Preferences updated. Generate a new preview in Studio to see the effect.");
  } else {
    // Leave the rest of Discovery intact, including unsaved library and provider selections.
    const offer = app.querySelector(".question-offer");
    if (offer) offer.outerHTML = questionOffer(summary, !profile.completed);
  }
  const opener = resume === true ? app.querySelector('[data-action="taste-resume"]') : null;
  (opener || app.querySelector('[data-action="taste-questions"]'))?.focus({preventScroll: true});
}

function render() {
  if (builder && profile.completed) builder.profile = profile;
  const previousExample = unmountExample?.();
  unmountExample = undefined;
  if (!profile?.completed) {
    wizard(previousExample);
  } else if (integration === "review") {
    document.title = "Discovery review · Curata";
    app.innerHTML = builder.header("taste") + '<main class="taste review"></main>';
    review.mount(app.querySelector(".review"));
  } else if (integration === "taste") {
    document.title = "Taste Profile · Curata";
    app.innerHTML = builder.header("taste") + '<main class="taste taste-profile">' + tasteScreen(taste, profile, dismissedSync) + '</main>';
    bindTaste(taste, profile, dismissedSync);
  } else if (settingsSections.some(([key]) => key === integration)) {
    document.title = "Settings · Curata";
    app.innerHTML = builder.header("settings") + '<main class="integration-main">' + settingsScreen() + '</main>';
  } else if (integration) {
    document.title = "Integrations · Curata";
    app.innerHTML = builder.header("integrations") + '<main class="integration-main">' + integrationScreen() + '</main>';
    if (integration === "tracker") showTrackerHistory();
    if (integration === "aiometadata") builder.updatePublicationUI();
  } else {
    document.title = "Homepage Studio · Curata";
    builder.render();
  }
  watchTracker();
  watchLibrary();
}

function watchTracker() {
  clearTimeout(trackerTimer);
  if (!busy(profile.trakt_job) && !busy(profile.sync_job)) return;
  trackerTimer = setTimeout(async () => {
    try {
      const old = profile;
      const fresh = await request("/api/state");
      if (old !== profile) return;
      profile = fresh;
      const source = activeTracker(profile);
      const changedSource = activeTracker(old) !== source ||
        (!old.integrations[source]?.synced_at && Boolean(profile.integrations[source]?.synced_at)) ||
        old.integrations.trakt.pending_store && !profile.integrations.trakt.pending_store;
      if (changedSource) await refreshTrackerViews();
      const stateChanged = old.trakt_job?.status !== profile.trakt_job?.status ||
        old.trakt_job?.result?.code !== profile.trakt_job?.result?.code ||
        old.sync_job?.result?.code !== profile.sync_job?.result?.code ||
        old.sync_job?.status !== profile.sync_job?.status || changedSource;
      if (stateChanged && integration === "taste") {
        const data = await request("/api/taste");
        if (integration === "taste") { taste = data; render(); }
      } else if (stateChanged && (!profile.completed && [3, 6].includes(profile.step) ||
                 integration === "tracker" || changedSource && !integration)) render();
      else watchTracker();
    } catch {
      trackerTimer = setTimeout(watchTracker, 2200);
    }
  }, 1000);
}

// The server invalidates previews on a switch or preference change. Preserve unsaved draft edits.
async function refreshTrackerViews() {
  if (!builder) return;
  builder.profile = profile;
  builder.preview = {};
  builder.previewRevision = builder.previewId = undefined;
  builder.starterMix = null;
  try {
    await builder.refreshPreview();
    if (builder.revision === 1 && !builder.draft.groups.length) {
      builder.starterMix = (await request("/api/draft")).starter_mix;
    }
  } catch {
    notice("Reload Studio to check the latest preview.", true);
  }
}

async function go(step, {skip = false} = {}) {
  if (!skip && profile.step === 3 && document.querySelector('.simkl-app [name="client_id"]')?.value) {
    return setFormError("Choose Get a PIN to connect SIMKL, or clear the Client ID to continue.");
  }
  if (!skip && profile.step === 3 && document.querySelector('.tracker-key [name="credential"]')?.value) {
    return setFormError("Choose Connect and sync to use your key, or clear it to continue without connecting.");
  }
  const libraryPick = profile.step === 4 && document.querySelector('#provider-form input[name="library"]:checked');
  if (skip && libraryPick && step > profile.step) {
    if (profile.library?.bundled) libraryChoice = "";
    else await saveLibrary({action: "select", package: libraryPick.value === "later" ? null : libraryPick.value});
  }
  if (!skip && [2, 4, 5].includes(profile.step) && document.querySelector("#provider-form")) {
    const form = document.querySelector("#provider-form");
    const input = new FormData(form);
    const mode = input.get("mode");
    const connect = profile.step === 2 ? input.get("credential") || !profile.integrations.tmdb.connected :
      profile.step === 4 ? mode === "ai" : !profile.integrations.aiometadata.connected || [...input.values()].some(Boolean);
    if (connect) {
      if (!form.reportValidity()) return;
      if (await saveProvider(form, false) === false) return;
      if (profile.step === 5 && profile.integrations.aiometadata.catalog_check?.status !== "verified") {
        render();
        app.querySelector("#catalog-access")?.focus();
        return;
      }
    } else if (profile.step === 4 && !aiComingSoon()) {
      await request("/api/integrations/openrouter/connect", {mode: "standard"});
    }
    const pick = profile.step === 4 && form.querySelector('input[name="library"]:checked');
    if (pick) await saveLibrary({action: "select", package: pick.value === "later" ? null : pick.value});
  }
  if (profile.step === 6 && step === 7) {
    await request("/api/onboarding/finish", {});
    await initialize();
    focusTitle();
    return;
  }
  await request("/api/onboarding/step", {step});
  profile = await request("/api/state");
  discoveryMode = "";
  formError = "";
  render();
  focusTitle();
}

async function saveProvider(form, refresh = true) {
  const key = form.dataset.provider;
  const payload = Object.fromEntries(new FormData(form));
  if (keyTrackers[key] || key === "simkl") {
    const personal = profile.evaluation === "personal";
    const simkl = key === "simkl";
    const current = activeTracker(profile), label = trackerLabels[key];
    const switching = current && current !== key;
    if ((personal || switching) && !await confirmAction("Use " + label + " for this workspace?",
      "Curata will sync " + (simkl ? simklReads : keyTrackers[key].reads) + " from " + label + " into this workspace." +
      (switching ? " After a successful sync, " + label + " becomes active. Your " + trackerLabels[current] + " history stays separate." : ""),
      simkl ? "Get a PIN" : "Connect and sync")) return false;
    if (personal) payload.approve_reads = true;
    form.reset();
    profile.sync_job = await request("/api/integrations/" + key + "/connect", payload);
    formError = "";
    render();
    return;
  }
  if (profile.evaluation === "personal" && key === "tmdb") {
    if (!await confirmAction("Allow TMDB reads?", "Curata will validate this separate credential and request metadata and artwork for your previews. Your draft stays private.", "Allow reads")) return false;
    payload.approve_reads = true;
  }
  if (key === "openrouter" && payload.budget !== undefined) payload.budget = Number(payload.budget);
  if (key === "openrouter" && payload.mode === "ai") {
    const fallback = form.querySelector('input[name="fallback"]');
    payload.fallback = !fallback || fallback.disabled || fallback.checked;
  }
  formError = "";
  const integrations = await request("/api/integrations/" + key + "/connect", payload);
  profile.integrations = integrations;
  if (key === "openrouter" || key === "trakt_app") {
    profile = await request("/api/state");
    if (builder) builder.profile = profile;
  }
  if (key === "aiometadata" && builder) await builder.refreshPublication();
  if (refresh) {
    render();
    if (key === "aiometadata") {
      app.querySelector("#catalog-access")?.focus();
      notice(integrations.aiometadata.catalog_check?.status === "verified" ?
        "Configuration validated and test shelf received." : "Configuration saved. Check catalog access.");
      return;
    }
    notice(key === "openrouter" && payload.mode === "standard" ? "Discovery preference saved." :
      key === "trakt_app" ? "Trakt application saved." : "Connection validated.");
  }
}

async function initialize() {
  profile = await request("/api/state");
  document.querySelector(".restore-notice")?.remove();
  if (profile.user && profile.recovery_pending) {
    const banner = document.createElement("aside");
    banner.className = "restore-notice";
    banner.setAttribute("role", "status");
    banner.textContent = "Restored workspace. Publishing and schedules are paused. Resolve pending changes in Studio, then ask the operator to verify the target and resume.";
    app.before(banner);
  }
  if (profile.completed) {
    builder = new Builder(profile);
    await builder.load();
  }
  render();
}

async function endSessions(endpoint, payload, message) {
  await request(endpoint, payload);
  builder?.destroy();
  taste = undefined;
  review = undefined;
  integration = null;
  trackerChoice = null;
  dismissedSync = null;
  builder = null;
  formError = "";
  await initialize();
  focusTitle();
  if (message) notice(message);
}

document.addEventListener("submit", (event) => {
  const form = event.target;
  if (!["account-form", "provider-form", "password-form"].includes(form.id)) return;
  event.preventDefault();
  const submit = event.submitter || form.querySelector('[type="submit"]');
  withButton(submit, async () => {
    setFormError("");
    if (form.id === "password-form") {
      if (builder?.dirty && !await confirmAction("Change password and sign out?",
        "Your unsaved draft changes will be discarded.", "Change and sign out")) return;
      await endSessions("/api/account/password", Object.fromEntries(new FormData(form)),
        "Password changed. Sign in with your new password.");
    } else if (form.id === "account-form") {
      const payload = Object.fromEntries(new FormData(form));
      await request("/api/" + form.dataset.mode, payload);
      await initialize();
      focusTitle();
    } else {
      await saveProvider(form);
    }
  }).catch((error) => setFormError(error.message));
});

document.addEventListener("change", (event) => {
  if (event.target.matches(".compact-provider select")) {
    selectIntegration(event.target.value);
  } else if (event.target.matches(".trailer-preferences select")) {
    const field = event.target;
    const stored = saveTrailerPreference(field.name, field.value);
    app.querySelector('.trailer-preferences [name="delay"]').disabled = trailerPreferences().autoplay === "off";
    const info = app.querySelector(".preference-status");
    info.classList.toggle("saved", stored);
    info.innerHTML = stored ? icon("check", 16) + "Saved in this browser." :
      "Browser storage is unavailable. Changes apply until you reload.";
  } else if (event.target.name === "mode" && event.target.closest(".discovery-form")) {
    discoveryMode = event.target.value;
    formError = "";
    render();
    document.querySelector('input[name="mode"]:checked')?.focus();
  } else if (event.target.name === "library") {
    libraryChoice = event.target.value;
    document.querySelectorAll('input[name="library"]').forEach((input) =>
      input.closest(".discovery-option")?.classList.toggle("chosen", input.checked));
  } else if (event.target.name === "library-auto") {
    saveLibrary({action: "auto_update", enabled: event.target.checked}).then(render).catch((error) => setFormError(error.message));
  } else if (event.target.name === "preset" && event.target.closest(".discovery-form")) {
    setFormError("");
    choosePreset(event.target.form, event.target.value);
  }
});

document.addEventListener("click", (event) => {
  const el = event.target.closest("[data-action]");
  if (!el) return;
  const action = el.dataset.action;
  if (action === "reveal") {
    const field = el.previousElementSibling;
    field.type = field.type === "password" ? "text" : "password";
    el.innerHTML = icon(field.type === "text" ? "eyeoff" : "eye");
    el.setAttribute("aria-label", field.type === "text" ? "Hide credential" : "Show credential");
    return;
  }
  const tasks = {
    "setup-review": () => go(Number(el.dataset.step), {skip: true}),
    back: () => go(profile.step - 1, {skip: true}),
    next: () => go(profile.step + 1),
    skip: () => go(profile.step + 1, {skip: true}),
    logout: async () => {
      if (builder?.dirty && !await confirmAction("Sign out of Curata?",
        "Your unsaved draft changes will be discarded.", "Discard and sign out")) return;
      await endSessions("/api/logout", {});
    },
    "logout-all": async () => {
      if (!await confirmAction("Sign out everywhere?",
        "Every device, including this one, will need to sign in again. Unsaved draft changes will be lost.", "Sign out everywhere")) return;
      await endSessions("/api/logout-all", {}, "Signed out on every device.");
    },
    "taste-profile": openTaste,
    "taste-adjust": async () => {
      const active = builder;
      if (!await editInterests() || !active || builder !== active) return;
      if (taste) taste.comparison = [];
      await refreshQuestionViews();
      if (builder === active && integration === "taste") {
        render();
        app.querySelector('[data-action="taste-adjust"]')?.focus({preventScroll:true});
        notice("Interests saved. Generate a new preview in Studio to see your changes.");
      }
    },
    "taste-questions": editQuestions,
    "taste-resume": () => editQuestions(true),
    "discovery-review": async () => {
      const active = builder;
      const data = await request("/api/review", {action:"open"});
      if (builder !== active) return;
      review = new Review(data, profile.evaluation === "personal");
      integration = "review";
      render();
      focusTitle();
    },
    "taste-favorites": async () => {
      if (!await confirmAction("Check your Trakt favorites?", "Curata will verify your account and read up to five pages once. Favorites with positive evidence get a small boost for 30 days. No changes are made to your lists.", "Read favorites")) return;
      profile.sync_job = await request("/api/taste/favorites", {approve_reads: true});
      render();
    },
    "taste-forget": async () => {
      profile.sync_job = await request("/api/taste/favorites", {remove: true});
      render();
    },
    "taste-enrich": async () => {
      if (!await confirmAction("Check missing details?", "Curata will make up to 120 reads from TMDB using title identifiers. Your tracker account stays unchanged.", "Update details")) return;
      profile.sync_job = await request("/api/taste/enrich", {approve_reads: true});
      render();
    },
    "taste-cancel": async () => {
      await request("/api/taste/cancel", {id: profile.sync_job.id});
      watchTracker();
    },
    settings: () => selectIntegration("trailers", false),
    integrations: () => selectIntegration(el.dataset.key || "tracker", false),
    "integration-select": () => selectIntegration(el.dataset.key),
    "tracker-select": () => {
      trackerChoice = el.getAttribute("aria-pressed") === "true" ? "" : el.dataset.key;
      formError = "";
      render();
      app.querySelector('.tracker-option[data-key="' + el.dataset.key + '"]')?.focus({preventScroll: true});
    },
    "test-catalog": async () => {
      setFormError("");
      profile.integrations = await request("/api/integrations/aiometadata/test-catalog", {});
      if (builder) await builder.refreshPublication();
      render();
      app.querySelector("#catalog-access")?.focus();
      notice(profile.integrations.aiometadata.catalog_check?.status === "verified" ?
        "Test shelf received." : "Check catalog access.");
    },
    "sync-homepage": async () => {
      if (!await builder.publicationAction("sync")) return;
      integration = null;
      render();
    },
    "switch-homepage": async () => {
      setFormError("");
      if (await builder.publicationAction("switch")) {
        app.querySelector("#aiometadata-sync")?.focus({preventScroll: true});
      } else {
        // The opener was disabled while the native dialog held focus.
        requestAnimationFrame(() => app.querySelector('[data-action="switch-homepage"]')?.focus({preventScroll: true}));
      }
    },
    workspace: async () => {
      integration = null;
      await builder.refreshPublication();
      render();
      focusTitle();
    },
    "save-standard": () => saveProvider(document.querySelector("#provider-form")),
    "library-check": async () => {
      await saveLibrary({action: "check"});
      render();
      notice("Checking for library updates.");
    },
    "library-save": async () => {
      const pick = document.querySelector('input[name="library"]:checked')?.value || profile.library?.selected;
      if (!pick) return setFormError("Choose Essential or Expanded.");
      await saveLibrary({action: "select", package: pick});
      render();
      const lib = profile.library;
      notice(lib.hybrid_active && lib.package === pick ? "Installed library in use." :
        !lib.source_configured ? "Preference saved. Downloads need a source." :
        LIBRARY_BUSY.includes(lib.status) ? "Working on your library. You can keep browsing." :
        "Preference saved. Check library status for installation details.");
    },
    "library-remove": async () => {
      if (!await confirmAction("Remove the discovery library?", "Curata keeps your homepage, shelves and preferences and " +
        "uses its built-in discovery. You can add a library again at any time.", "Remove library")) return;
      await saveLibrary({action: "remove"});
      render();
      notice("Library removed. Built-in discovery is active.");
    },
    disconnect: async () => {
      if (el.dataset.key === "aiometadata" && !await confirmAction("Disconnect direct sync?",
        "Automatic rotations will pause. AIOMetadata keeps serving the last verified shelves, and you can still edit and preview your draft in Curata.", "Disconnect")) return;
      profile.integrations = await request("/api/integrations/" + el.dataset.key + "/disconnect", {});
      if (el.dataset.key === "aiometadata") await builder.refreshPublication();
      if (el.dataset.key === "openrouter" || el.dataset.key === "trakt_app") {
        profile = await request("/api/state");
        if (builder) builder.profile = profile;
      }
      render();
      notice(el.dataset.key === "trakt_app" ? "Trakt application removed." : "Integration disconnected.");
    },
    "trakt-connect": async () => {
      const personal = profile.evaluation === "personal";
      if (personal && !await confirmAction("Authorize Trakt for this workspace?",
        "Continue to Trakt to approve access. Curata will read your library and viewing history into this local workspace. It will not change your Trakt lists or publish a homepage.", "Continue to Trakt")) return;
      profile.trakt_job = await request("/api/integrations/trakt/connect", personal ? {approve_reads: true} : {});
      formError = "";
      render();
    },
    "trakt-sync": () => syncTracker("trakt"),
    "mdblist-sync": () => syncTracker("mdblist"),
    "pmdb-sync": () => syncTracker("pmdb"),
    "simkl-sync": () => syncTracker("simkl"),
    "trakt-disconnect": () => disconnectTracker("trakt"),
    "mdblist-disconnect": () => disconnectTracker("mdblist"),
    "pmdb-disconnect": () => disconnectTracker("pmdb"),
    "simkl-disconnect": () => disconnectTracker("simkl"),
    "simkl-cancel": async () => {
      await request("/api/integrations/simkl/cancel", {id: profile.sync_job.id});
      trackerChoice = "simkl";
      await initializeTracker();
    },
    "trakt-cancel": async () => {
      await request("/api/integrations/trakt/disconnect", {});
      await initializeTracker();
    },
  };
  if (action in tasks) withButton(el, tasks[action]).catch((error) => setFormError(error.message));
});

async function syncTracker(key) {
  const current = activeTracker(profile);
  if (current && current !== key && !await confirmAction("Use " + trackerLabels[key] + " instead?",
    "A successful sync will switch your recommendations to " + trackerLabels[key] + ". Your " + trackerLabels[current] +
    " history stays separate. You can switch back here.", "Sync and switch")) return;
  profile.sync_job = await request("/api/integrations/" + key + "/sync", {});
  trackerChoice = key;
  formError = "";
  render();
}

async function disconnectTracker(key) {
  const label = trackerLabels[key];
  const active = activeTracker(profile) === key;
  if (!await confirmAction("Disconnect " + label + "?",
    "Curata will forget this connection and its local tracker history. " + (key === "simkl" ?
      "Curata will also ask SIMKL to revoke access. Your lists stay unchanged." : "Your " + label + " account stays unchanged.") +
    (active ? " Choose a tracker again to resume personalization." : ""), "Disconnect")) return;
  profile.integrations = await request("/api/integrations/" + key + "/disconnect", {});
  // The shared sync queue can contain failures from other providers or title updates.
  if (profile.sync_job?.status === "failed" && profile.sync_job.message?.includes(label)) {
    dismissedSync = profile.sync_job.id;
  }
  trackerChoice = key;
  if (active) await refreshTrackerViews();
  await initializeTracker();
  notice(label + " disconnected.");
}

async function initializeTracker() {
  profile = await request("/api/state");
  formError = "";
  render();
}

initialize().catch((error) => {
  app.innerHTML = '<main class="loading" role="alert">' + h(error.message) + '</main>';
});
