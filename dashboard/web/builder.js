import { RecommendationHistory } from "./recommendation-history.js";
import { openTitle, openFeedback } from "./title-details.js";
import { activeTracker, aiBadge, aiFeature, aiSoon, aiStatus, app, brand, busy, button, cls, confirmAction, formatTime, h, icon, notice, request, selected, simklLink, status, switchState, trackerLabels, withButton } from "./ui.js";
import { choiceCards, examplePrompts, rotationLabels, shelfIntentions } from "./creation.js";
import { balanceLevel, behaviorDetails, discoveryExample, examplePanel, exampleScope, groupExample,
  interestsExample, methodExample, rotationExample, rotationRows, visualLayout } from "./visual.js";
import { mountExample, sampleCover } from "./onboarding-preview.js";

const labels = {
  modes: {inherit: "Use group default", pinned: "Manual collection", fixed: "Fixed theme", dynamic: "Automatic themes",
    guided: "Guided themes", pool: "Predefined theme pool", seed: "Because You Watched", tracker: "Top picks for you", manual: "Manual collection",
    rules: "Rule-based", ai: "AI-guided"},
  policies: {static: "Static", interval: "Timed", manual: "On demand"},
  types: {movie: "Movies", series: "Series"},
};
const modes = {
  manual: "Choose the titles in this catalog.",
  rules: "Apply a discovery recipe and your filters.",
  fixed: "Keep one theme while titles refresh.",
  dynamic: "Allow the theme and titles to change.",
  ai: "Guide the theme with instructions and choose whether Standard Discovery can supplement verified AI selections.",
  tracker: "Use synced preferences from your tracker.",
  pinned: "Choose and order titles. They stay fixed until you edit the shelf.",
  inherit: "Follow the group’s rotation settings.",
  guided: "Choose an interest or set filters that guide the themes Curata creates.",
  pool: "Choose the themes this shelf can use. Curata rotates through your choices.",
  seed: "Rotate among eligible watched titles, or choose a specific title to build around.",
};
const fields = {
  target: {label: "Titles per shelf", type: "number", min: 1, max: 50,
    note: "Shelves may contain fewer titles if there aren’t enough matches."},
  minimum: {label: "Preferred minimum", type: "number", min: 1, max: 50,
    note: "Standard Discovery tries other themes first, then keeps the fullest faithful shelf."},
  ai_minimum: {label: "Required minimum for AI-enhanced shelves", type: "number", min: 0, max: 50,
    note: "Use 0 for no required minimum. A generated AI-enhanced shelf is held if it has fewer titles than this."},
  supplement_with_standard: {label: "Supplement with Standard Discovery", type: "boolean",
    note: "If AI cannot find enough reliable, high-quality recommendations to meet your shelf's target, use Standard Discovery to fill the remaining positions with relevant titles. AI-selected recommendations are prioritized."},
  ai_editorial: {label: "Experimental AI Discovery", type: "boolean",
    note: "Curates one automatic shelf with GPT-6.2 Sol from verified story evidence, in a private preview you request. Requires a connected OpenRouter key and uses your monthly AI budget."},
  source: {label: "Personalization preferences", options: {adaptive: "Use watch history when available", metadata: "General discovery", tracker: "Require tracker preferences"}},
  prefer_watched_seed: {label: "Prioritize Because You Watched", type: "boolean",
    note: "Give one shelf priority when a watched title can support a useful recommendation shelf."},
  engine: {label: "Discovery engine", options: {standard: "Standard discovery", ai: "AI-enhanced discovery"}},
  intent: {label: "Automatic shelf focus", options: {"": "Choose based on these settings", for_you: "For You", discover: "Discover", themed: "Themed Discovery", trending: "Trending & New"}},
  balance: {label: "Discovery balance", type: "range", min: 0, max: 100, ends: ["Familiar", "Exploratory"],
    note: "Stay close to your tastes or explore related themes. Your filters still apply."},
  title_popularity: {label: "Title popularity", type: "range", min: 0, max: 100, ends: ["Niche", "Popular"],
    note: "Favor lesser-known titles or bigger hits within each theme. Ratings are separate."},
  variation: {label: "Content variation", type: "range", min: 0, max: 100, ends: ["Subtle", "Sweeping"]},
  rotate_names: {label: "Let the display name follow the theme", type: "boolean"},
  exclude_watched: {label: "Exclude watched titles", type: "boolean",
    note: "Hide completed titles using synced watch history. Enabled by default."},
  exclude_started_series: {label: "Hide started series", type: "boolean",
    note: "Hide series with watched or in-progress episodes. Enabled for the For You and Discover starter groups."},
  exclude_in_progress_movies: {label: "Hide in-progress movies", type: "boolean",
    note: "Hide movies your tracker marks as in progress. Enabled for the For You and Discover starter groups."},
  duplicates: {label: "Cross-row duplicates", options: {avoid: "Avoid when possible", strict: "Exclude duplicates", allow: "Allow duplicates"}},
  media_balance: {label: "Media balance", options: {personalized: "Personalized", balanced: "Balanced", western: "Western-leaning"},
    note: "Personalized follows your interests. Balanced spreads broad shelves across more kinds of media. Western-leaning " +
      "softly favors Western titles. Titles are reordered, never filtered, and shelves about a specific place, language or anime keep their focus."},
  include_anime: {label: "Include anime", type: "boolean",
    note: "Allow anime titles in recommendations. When disabled, anime titles and automatic anime themes are excluded."},
  repetition: {label: "Theme history to consider", type: "number", min: 0, max: 6},
  genres: {label: "Allowed genres", type: "genres"},
  fixed_interests: {label: "Recurring interests", type: "genres"},
  exclude_genres: {label: "Excluded genres", type: "genres",
    note: "Hide titles tagged with these genres in generated recommendations."},
  language: {label: "Original language", type: "picker", list: "languages"},
  country: {label: "Country of origin", type: "picker", list: "countries"},
  rating: {label: "Minimum TMDB rating", type: "number", min: 0, max: 10, step: "0.1", nullable: true},
  rating_max: {label: "Maximum TMDB rating", type: "number", min: 0, max: 10, step: "0.1", nullable: true},
  year_from: {label: "From release year", type: "number", min: 1870, max: 2200, nullable: true},
  year_to: {label: "Through release year", type: "number", min: 1870, max: 2200, nullable: true},
  availability: {label: "Availability", options: {"": "Any availability", flatrate: "Subscription", free: "Free",
    ads: "With ads", rent: "Rent", buy: "Buy"}},
  providers: {label: "Streaming services", type: "picker", list: "providers"},
  region: {label: "Availability region", type: "region"},
  keywords: {label: "Keywords", type: "picker", list: "keyword"},
  runtime_min: {label: "Minimum length (minutes)", type: "number", min: 1, max: 600, nullable: true},
  runtime_max: {label: "Maximum length (minutes)", type: "number", min: 1, max: 600, nullable: true},
  instruction: {label: "Shelf instruction", type: "textarea", placeholder: "What should this shelf show?"},
};
// 0.13.1: Advanced › Discovery and personalization, the same four cards for a group and a shelf
const discoveryCards = [
  ["direction", "Recommendation direction", ["engine", "source", "balance", "title_popularity"]],
  ["media", "Media mix", ["media_balance", "include_anime"]],
  ["history", "Viewing history & duplicates",
    ["exclude_watched", "exclude_started_series", "exclude_in_progress_movies", "duplicates"]],
];
const fallbackLocaleCodes = {
  languages: "en ja ko fr es de it pt zh hi sv da ar nl pl no fi th tr",
  countries: "US CA GB JP KR AU FR DE ES IT MX BR IN CN HK TW DK SE NO FI NL PL TH TR",
};
const searchableFilters = {
  language: {kind: "languages", label: "languages", empty: "Any language"},
  country: {kind: "countries", label: "countries", empty: "Any country"},
  region: {kind: "countries", label: "countries"},
  providers: {kind: "providers", label: "streaming services"},
};
const shortLabels = {               // shared wording for Discovery choices on groups and shelves
  engine: {standard: "Standard Discovery", ai: "AI-enhanced Discovery"},
  source: {adaptive: "Watch history when available", metadata: "General discovery", tracker: "Tracker preferences required"},
  duplicates: {avoid: "Avoid when possible", strict: "Exclude duplicates", allow: "Allow duplicates"},
};
const discoveryLabels = {source: "Personalization"};
const discoveryIcons = {engine: "layer", source: "clock", duplicates: "copy", exclude_watched: "checkcircle",
  exclude_started_series: "tv", exclude_in_progress_movies: "film", include_anime: "tv"};
const switchNotes = {
  exclude_watched: "Hide completed titles.",
  exclude_started_series: "Hide series with watched or in-progress episodes.",
  exclude_in_progress_movies: "Hide partially watched films.",
  include_anime: "Allow anime titles and automatic anime themes.",
};

// Mirrors dashboard/preview.py experimental_exclusion: why this shelf cannot use Experimental AI (server decides).
function experimentalExclusion(group, row, options, curated = []) {
  const mode = row.mode === "inherit" ? (group.settings.behavior === "keep" ? "fixed" : group.settings.behavior || "dynamic") : row.mode;
  if (["manual", "pinned"].includes(mode)) return "Manual collections keep the titles you chose.";
  if (["pool", "guided", "ai"].includes(mode) && row.pool?.length || mode === "dynamic" && curated.includes(row.recipe)) {
    return "Shelves that rotate through a predefined theme pool stay Standard.";
  }
  if (row.subject) return "Shelves built around a chosen title, person or studio stay Standard.";
  if (!["auto", "dynamic", "ai"].includes(mode)) return "Only shelves with automatic themes can use Experimental AI.";
  if (options.rotate_names === false) return "Shelves that keep a fixed display name stay Standard.";
  if (["for_you", "trending"].includes(options.intent)) return "For You and Trending shelves stay Standard.";
  if (row.name || row.theme) return "Shelves with a name or theme you set stay Standard.";
  return "";
}
// P12.3: shelves whose theme may follow a written instruction in Standard Discovery (dashboard/preview.py INSTRUCTION_MODES)
const instructionModes = ["dynamic", "auto", "inherit", "guided", "ai"];
const instructionHelp = "Describe what this shelf should show, for example “dark Korean revenge thrillers” or " +
  "“heist movies from the 90s”. Curata reads it on its own server and searches its discovery library; no AI is used. " +
  "Leave it empty for automatic themes.";

function shelfInstructionField(row) {
  return namedField("Shelf instructions", '<textarea rows="3" disabled>' + h(row.overrides.instruction || "") +
    "</textarea>", "Instruction editing is locked.");
}

const buckets = [
  ["Discovery and personalization", ["engine", "source", "balance", "title_popularity", "media_balance", "include_anime", "exclude_watched", "exclude_started_series", "exclude_in_progress_movies", "duplicates"]],
  ["Rotation behavior", ["variation", "rotate_names", "repetition", "fixed_interests"]],
  ["Content filters", ["genres", "exclude_genres", "keywords", "language", "country", "rating", "rating_max", "year_from", "year_to", "runtime_min", "runtime_max"]],
  ["Availability", ["availability", "providers", "region"]],
];
const viewLabels = {draft: "Proposed", published: "Current", next: "Next rotation", compare: "Compare"};
const libraryNames = {essential: "Essential library", expanded: "Expanded library", "built-in": "Built-in discovery"};

function sourceNote(source) {
  if (!source?.library) return "";
  const name = libraryNames[source.library] || source.library;
  const detail = source.library_version ? " " + source.library_version + (source.library_titles ?
    " · " + Number(source.library_titles).toLocaleString() + " titles" : "") : "";
  return '<span class="preview-source" data-preview-source="' + h(source.library) + '">' + h(name + detail) + "</span>";
}
const behaviors = {keep: "Keep themes and titles", fixed: "Refresh titles within existing themes", dynamic: "Refresh themes and titles"};
const guidedFreedom = {focused: "Stay close to my interests", balanced: "Balanced (Recommended)", adventurous: "Surprise me"};
const frequencies = {static: "Static", manual: "On demand", 1: "Every hour", 4: "Every 4 hours", 6: "Every 6 hours",
  12: "Every 12 hours", 24: "Every 24 hours", 168: "Weekly", custom: "Custom interval"};
const makeId = (prefix) => prefix + "-" + crypto.randomUUID().replaceAll("-", "");
const options = (map, value) => Object.entries(map).map(([id, label]) =>
  '<option value="' + h(id) + '"' + selected(value, id) + ">" + h(label) + "</option>").join("");
const isMovie = (row) => row.type === "movie";
const newRow = (type, name = "") => ({
  id: makeId("r"), type, name, mode: "inherit", recipe: "composed", overrides: {}, items: [], theme: "",
});

const positionPinned = (entry) => Boolean(entry?.position_pinned || entry?.standalone && entry.rows[0]?.position_pinned);

function preservePositions(previous, current) {
  const original = new Map(previous.flatMap((entry, index) => positionPinned(entry) ? [[entry.id, index]] : []));
  const pinned = current.filter((entry) => original.has(entry.id)).sort((a, b) => original.get(a.id) - original.get(b.id));
  if (!pinned.length) return;
  const arranged = new Array(current.length);
  let limit = arranged.length - 1;
  for (const entry of pinned.reverse()) {
    const index = Math.min(original.get(entry.id), limit);
    arranged[index] = entry;
    limit = index - 1;
  }
  const movable = current.filter((entry) => !original.has(entry.id));
  for (let index = 0; index < arranged.length; index++) {
    if (!arranged[index]) arranged[index] = movable.shift();
  }
  current.splice(0, current.length, ...arranged);
}

function iconButton(glyph, label, action, extra = "") {
  return '<button type="button" class="icon-button" title="' + h(label) + '" aria-label="' + h(label) +
    '" data-builder="' + action + '" ' + extra + ">" + icon(glyph, 17) + "</button>";
}

function actionButton(label, action, data = {}) {
  const {extra = "", ...rest} = data;
  return button(label, "builder-" + action, {...rest, extra});
}

function navChoice(label, action, id, current, glyph, description = "", ai = false, extra = "", state = "available") {
  // state: AI availability of this choice; a coming-soon choice stays visible, muted and locked, and cannot be chosen
  const soon = state === "coming_soon";
  return '<button type="button" class="visual-nav-item' + cls(ai, "ai-accent") + cls(state !== "available", "ai-unavailable") +
    '" data-builder="' + action + '" data-key="' + h(id) + '" aria-pressed="' + (id === current && !soon) + '" ' +
    (soon ? 'disabled aria-disabled="true" ' : "") + extra + '>' + icon(glyph, 17) + '<span><strong>' +
    h(label) + aiBadge(state) + '</strong>' + (description ? '<small>' + h(description) + '</small>' : "") + '</span></button>';
}

function policyText(policy, hours) {
  return policy === "interval" ? frequencies[hours] || "Every " + intervalText(hours) : labels.policies[policy];
}

function intervalText(hours) {
  const seconds = Math.round(hours * 3600);
  if (seconds % 3600 === 0) return seconds / 3600 + "h";
  if (seconds % 60 === 0) return seconds / 60 + "m";
  return seconds + "s";
}

function intervalHours(value, limits) {
  const match = value.trim().toLowerCase().match(/^(\d+(?:\.\d+)?)\s*([smh])?$/);
  const scales = {s: 1, m: 60, h: 3600};
  const seconds = match ? Number(match[1]) * scales[match[2] || "h"] : NaN;
  if (!(seconds >= limits.min_seconds && seconds <= limits.max_seconds)) {
    throw new Error("Enter an interval between 1 minute and 365 days, such as 90s, 15m, or 12h.");
  }
  return Math.round(seconds) / 3600;
}

function smallPolicy(policy, hours) {
  return '<span class="policy">' + icon(policy === "interval" ? "clock" : policy === "static" ? "lock" : "refresh", 13) +
    h(policyText(policy, hours)) + "</span>";
}

function flag(row) {
  if (["pinned", "manual"].includes(row.mode)) return '<span class="row-flag pinned">' + icon("pin", 12) + "Pinned</span>";
  if (row.mode === "dynamic") return '<span class="row-flag dynamic">' + icon("spark", 12) + "Dynamic</span>";
  return "";
}

const fillNotes = {
  matches: "Fewer titles match this shelf’s theme and filters.",
  shared: "Other matching titles already appear on other shelves of this page.",
  pages: "Curata reached its search depth for this shelf.",
  budget: "This preview reached its request limit. Generate the preview again to look further.",
  metadata: "Some metadata could not be loaded. Generate the preview again to look further.",
};

function titleCount(count, target) {
  return count + (count === 1 ? " title" : " titles") + (target && count < target ? " · Target " + target : "");
}

// Studio keeps every visible slot for artwork and puts See all in the links row.
// Narrow editor comparisons keep their existing inline action tile.
const FIT_COLUMNS = [3, 4, 5, 6, 7, 8];

function posterStrip(items, key = "", expanded = false, name = "", localOnly = false, interactive = false, shelf = null) {
  const more = FIT_COLUMNS.filter((columns) => items.length > columns).map((columns) => " more-" + columns).join("");
  const label = h(name || "this shelf");
  const tiles = more ? '<button type="button" class="see-all-tile" data-builder="shelf-expand" data-key="' + h(key) +
    '" aria-expanded="false" aria-label="See all ' + items.length + ' titles in ' + label + '"><span class="see-all-face">' +
    '<strong>See all' + (interactive ? " " + items.length : "") + '</strong>' +
    (interactive ? icon("arrow", 15) : '<small>' + items.length + ' titles</small>') + '</span></button>' +
    '<button type="button" class="see-all-tile show-less" data-builder="shelf-collapse" data-key="' + h(key) +
    '" aria-expanded="true" aria-label="Show fewer titles in ' + label + '"><span class="see-all-face"><strong>Show less</strong>' +
    '</span></button>' : "";
  return '<div class="shelf-posters"><div class="poster-strip' + (expanded ? "" : " collapsed") + more +
    '" tabindex="0" aria-label="Titles" data-shelf="' + h(key) + '">' + items.map((item) =>
    '<figure class="poster-card">' +
    (interactive ? '<button class="poster-image" type="button" data-builder="title-details" data-item="' + h(item.id) +
      '" data-row="' + h(shelf?.id) + '" data-kind="' + h(shelf?.type) + '" data-heading="' + h(name) +
      '" aria-label="View ' + h(item.name) +
      (item.year ? ' (' + h(item.year) + ')' : '') + '">' : '<div class="poster-image">') +
    (document.documentElement.dataset.art === "type" && (localOnly || !item.poster || item.poster.startsWith("/assets/posters/") || item.poster.includes(".metahub.space/")) ?
      sampleCover("", item.name, 92, 138) :
      item.poster ? '<img loading="lazy" alt="" referrerpolicy="no-referrer" src="' + h(item.poster) + '">' : "") +
    '<span class="poster-placeholder" aria-hidden="true">' + icon(item.type === "series" ? "tv" : "film", 23) +
    '</span>' + (interactive ? '</button>' : '</div>') + '<figcaption><strong title="' + h(item.name) + '">' + h(item.name) + '</strong><small>' +
    h(item.year || labels.types[item.type]) + "</small></figcaption></figure>"
  ).join("") + tiles + "</div></div>";
}

// 0.13.1: how an explicit Experimental AI preview treated a shelf (set by dashboard/preview.py shelf_outcome)
const aiRoles = {
  ai_enhanced: ["AI-enhanced", "spark"], standard_fallback: ["Standard fallback", "info"],
  held: ["AI shelf held", "info"], standard: ["Standard Discovery", "layer"], not_eligible: ["Standard · not eligible for AI", "layer"],
};
const requestOutcomes = {received: "AI response received", budget_exhausted: "Monthly AI budget reached",
  route_unverified: "Zero-data-retention route or workspace not verified", provider_unavailable: "AI provider unavailable",
  provider_not_configured: "Experimental AI is not configured", budget_or_existing_attempt: "AI budget or attempt limit reached",
  licensed_evidence_unavailable: "Licensed story evidence unavailable", unsupported_constraints: "Shelf filters need Standard Discovery",
  watch_exclusions_unverified: "Watched titles could not be identified locally",
  response_incomplete: "AI response incomplete", response_shape: "AI response invalid", unverified_billing: "AI billing not verified"};

// A preview made before 0.13.1 has no ai_outcome; its role follows from the attribution and request it recorded.
function aiRole(row) {
  if (row.ai_outcome) return row.ai_outcome.role;
  const attribution = row.attribution || row.explanation?.attribution;
  if (attribution?.ai_selected) return "ai_enhanced";
  if (row.ai_request) return attribution?.status === "standard_fallback" ? "standard_fallback" : "held";
  return null;
}

function aiFlag(row) {
  const role = aiRole(row);
  if (!role) return "";
  const [label, glyph] = aiRoles[role];
  return '<span class="row-flag ai-outcome ' + role + '" data-ai-role="' + role + '">' + icon(glyph, 12) + h(label) + '</span>';
}

function explainShelf(row) {
  const explanation = row.explanation || (row.why ? {reason: row.why} : null);
  const attribution = row.attribution || explanation?.attribution;
  const usage = row.ai_request;
  const standard = row.standard_comparison;
  const role = aiRole(row);
  const links = Array.isArray(explanation?.simkl_links) ?
    explanation.simkl_links.map(s => simklLink(s?.title, s?.url)).filter(Boolean) : [];
  const sources = links.length ? '<div class="shelf-sources">' + links.join("") + '</div>' : "";
  if (!explanation?.reason && !explanation?.details?.length && !attribution && !usage && !role) return sources;
  const money = (value) => "$" + Number(value || 0).toFixed(4);
  const reason = row.ai_outcome?.reason || (usage && usage.outcome !== "received" ? requestOutcomes[usage.outcome] : "");
  return sources + '<details class="shelf-explanation"' + (usage ? " open" : "") + '><summary>' + icon("info", 14) +
    (usage ? ' Experimental AI details' : role ? ' Why this shelf uses Standard Discovery' : ' Why this shelf?') + '</summary><div>' +
    (role ? '<p class="ai-outcome-line" data-ai-outcome="' + role + '"><strong>' + h(aiRoles[role][0]) + '.</strong> ' +
      h(reason || "") + '</p>' : "") +
    (explanation?.reason ? '<p>' + h(explanation.reason) + '</p>' : "") +
    (explanation?.details?.length ? '<ul>' + explanation.details.map((detail) => '<li>' + h(detail) + '</li>').join("") + '</ul>' : "") +
    (attribution && usage ? '<p data-ai-attribution>' + h(attribution.ai_selected + " AI-selected · " + attribution.standard_supplements +
      " Standard supplements" + (attribution.standard_fallback ? " · " + attribution.standard_fallback + " Standard fallback" : "") +
      " · " + titleCount(row.items?.length || 0)) + '</p>' : "") +
    (usage ? '<p data-ai-usage>' + h("Model: " + (usage.label || usage.model) + " · " +
      (usage.attempted ? "actual cost " + money(usage.cost_usd) + " (" + usage.prompt_tokens + " input, " + usage.completion_tokens +
        " output tokens)" : "no request sent, no charge") +
      (usage.attempted && usage.estimated_max_usd != null ? " · estimate about " + money(usage.estimated_typical_usd) + ", at most " +
        money(usage.estimated_max_usd) : "") +
      (usage.outcome === "received" ? " · " + requestOutcomes.received : "") +
      (usage.month_spent_usd != null ? " · this month " + money(usage.month_spent_usd) + " of " + money(usage.budget_usd) : "")) + '</p>' : "") +
    (standard ? '<p data-standard-comparison>' + h("Standard Discovery would show “" + standard.name + "” (" + standard.count + " titles): " +
      standard.titles.join(", ") + (standard.count > standard.titles.length ? "…" : "")) + '</p>' : "") +
    '</div></details>';
}

// 0.13.1: what the last Experimental AI preview did, above the Proposed homepage
function experimentalBanner(snapshot, jobId) {
  const summary = snapshot?.experimental;
  if (!summary) return "";
  let {outcome, shelf, group, reason, request, attribution, count} = summary;
  if (!outcome) {                       // a preview made before 0.13.1
    for (const g of snapshot.groups || []) for (const r of g.rows || []) {
      const role = aiRole(r);
      if (role && !outcome) {
        outcome = role; shelf = r.name; group = g.name; request = r.ai_request; count = r.items?.length;
        attribution = r.attribution || r.explanation?.attribution;
        reason = request?.outcome !== "received" ? requestOutcomes[request?.outcome] : "";
      }
    }
    outcome ||= "no_shelf";
  }
  const money = (value) => "$" + Number(value || 0).toFixed(4);
  const where = shelf ? "“" + shelf + "”" + (group ? " in " + group : "") : "";
  const cost = request ? (request.attempted ? "Actual cost " + money(request.cost_usd) + "." : "No request was sent; no charge.") : "";
  const text = outcome === "ai_enhanced" ? where + " is AI-enhanced: " + attribution.ai_selected + " AI-selected · " +
      attribution.standard_supplements + " Standard supplements · " + titleCount(count || 0) + ". " + cost :
    outcome === "standard_fallback" ? where + " shows Standard Discovery. " + (reason || "") + " " + cost :
    outcome === "held" ? where + " was held without titles. " + (reason || "") + " " + cost :
    "No shelf could use Experimental AI, so the homepage shows Standard Discovery. " + (summary.reasons || []).join(" ");
  const diagnostics = jobId && summary.diagnostics_until > Date.now() / 1000 ?
    ' <a href="/api/editorial-diagnostics/' + h(jobId) + '" target="_blank" rel="noopener">View decision details</a>' : "";
  return '<div class="ai-preview-summary" role="status" data-ai-summary="' + outcome + '"><p><strong class="ai-accent">' + icon("spark", 15) +
    ' Experimental AI preview</strong> ' + h(text.replace(/\s+/g, " ").trim()) + '</p><small>Private preview: it can’t be ' +
    'published. Generate preview shows the Standard version.' + diagnostics + '</small></div>';
}

function emptyPanel(glyph, title, message, controls = "") {
  return '<div class="empty-panel"><span class="empty-icon">' + icon(glyph, 25) + '</span><h3>' + h(title) +
    '</h3><p>' + h(message) + '</p><div>' + controls + "</div></div>";
}

function namedField(label, content, note = "") {
  return '<label class="field"><span class="field-label">' + h(label) + '</span>' + content +
    (note ? "<small>" + h(note) + "</small>" : "") + "</label>";
}

function segmentedChoices(choices, value, name, attrs, label, defaultValue) {
  return '<div class="balance-choices segmented" role="radiogroup" aria-label="' + h(label) + '"><div>' +
    Object.entries(choices).map(([id, text]) => '<label><input type="radio" name="' + h(name) +
      '" value="' + h(id) + '" ' + attrs + (value === id ? " checked" : "") + '><span>' + h(text) + '</span></label>').join("") +
    '</div></div>' + (defaultValue ? '<small class="choice-default">Default · ' + h(choices[defaultValue]) + '</small>' : '');
}

function settingDefault(value) {
  return ' data-default-value="' + h(value) + '"';
}

function shelfSettingReset(group, key) {
  const parent = group.standalone ? "default" : "group";
  return '<button type="button" class="btn text-link setting-reset" data-builder="reset-setting" data-key="' + key +
    '" aria-label="Reset ' + h(discoveryLabels[key] || fields[key].label) + ' to the ' + parent + ' value">Reset to ' + parent + '</button>';
}

function shelfSettingOrigin(group, row, key, note = "") {
  if (!row) return "";
  if (key in row.overrides) return '<div class="setting-origin"><span class="setting-source custom">Shelf override</span>' +
    shelfSettingReset(group, key) + '</div>';
  if (!group.standalone && key !== "engine" && fields[key]) {
    const label = discoveryLabels[key] || fields[key].label;
    return '<div class="setting-origin"><small class="setting-default">Follows group</small>' +
      '<button type="button" class="btn text-link setting-reset" data-builder="keep-setting" data-key="' + key +
      '" title="Keep this value even if the group changes" aria-label="Keep current ' + h(label) +
      ' even if the group changes">Keep value</button></div>';
  }
  return note ? '<div class="setting-origin"><small class="setting-default">' + h(note) + '</small></div>' : "";
}

function rankingValue(key, value) {
  const [low, high] = fields[key].ends;
  const direction = value === 50 ? "Balanced" : value === 0 ? low : value === 100 ? high :
    "Toward " + (value < 50 ? low : high);
  return direction + " · " + value;
}

function usesChartOrder(group, row) {
  const fixed = row && (["fixed", "rules"].includes(row.mode) ||
    (row.mode === "inherit" && group.settings.behavior === "fixed"));
  return group.settings.intent === "trending" || Boolean(fixed && [
    "trending", "popular", "new_releases", "upcoming", "crowd_pleasers", "top_rated_decade", "best_of_year", "rediscovered",
  ].includes(row.recipe));
}

function rankingRange(group, row, key) {
  const {label, min, max, ends, note} = fields[key];
  const value = row?.overrides[key] ?? group.settings[key] ?? 50;
  const id = "ranking-" + key;
  const hint = key === "title_popularity" && usesChartOrder(group, row) ?
    "Charts keep their own order. This setting applies to other recommendations." : note;
  return '<div class="discovery-setting ranking-range" data-setting="' + key + '">' +
    '<div class="setting-head"><label class="field-label" id="setting-' + key + '" for="' + id + '">' + h(label) +
    '</label><output for="' + id + '" aria-hidden="true">' + h(value) + '</output>' +
    shelfSettingOrigin(group, row, key, group.standalone ? "Default" : "Group default") + '</div>' +
    '<input type="range" id="' + id + '" data-config="' + key + '" data-scope="' + (row ? "row" : "group") +
    '" min="' + min + '" max="' + max + '" step="1" value="' + h(value) + '" aria-valuetext="' +
    h(rankingValue(key, value)) + '" aria-describedby="' + id + '-note">' +
    '<span class="range-ends"><small>' + h(ends[0]) + '</small><small>Balanced</small><small>' + h(ends[1]) +
    '</small></span><small class="setting-note" id="' + id + '-note">' + h(hint) + '</small></div>';
}

function shelfCard(title, content, glyph = "", badge = "") {
  return '<section class="discovery-card shelf-settings-card"><header><h4>' + (glyph ? icon(glyph, 18) : "") +
    h(title) + '</h4>' + (badge ? '<small class="editor-badge">' + h(badge) + '</small>' : '') + '</header>' + content + '</section>';
}

function summaryLink(glyph, label, value, category) {
  return '<div class="editor-summary">' + icon(glyph, 16) + '<div><strong>' + h(label) + '</strong><small>' +
    h(value) + '</small></div>' + actionButton("Edit", "advanced-category", {kind: "text-link",
      extra: 'data-key="' + category + '" aria-label="Edit ' + h(label) + '"'}) + '</div>';
}

// Static tile art illustrates the templates only. The editor overview shows actual
// draft data and never substitutes these images for the owner's titles.
const templateArt = {
  "for-you": "interstellar.jpg", watched: "arrival.jpg", themed: "dune.jpg", surprise: "inception.jpg",
  trending: "project-hail-mary.webp", manual: "perfect-blue.jpg", collections: "perfect-blue.jpg", discover: "dark.jpg",
};

function templateTile({id, name, detail}, current, group = false) {
  return '<button type="button" class="template-tile" data-builder="' + (group ? "group-template-select" : "library-select") +
    '" data-key="' + h(id) + '" aria-pressed="' + (id === current) + '"' + (group ? " data-template-option" : "") + '>' +
    (templateArt[id] ? sampleCover(templateArt[id], name, 46, 69) : icon("plus", 19)) +
    '<span><strong>' + h(name) + '</strong><small>' + h(detail) + '</small></span>' +
    icon(id === current ? "checkcircle" : "chevron", 17) + '</button>';
}

function shelfCardColumns(left, right) {
  return '<div class="shelf-card-columns"><div>' + left + '</div><div>' + right + '</div></div>';
}

function fallbackLocales(kind) {
  const names = new Intl.DisplayNames(["en"], {type: kind === "languages" ? "language" : "region"});
  return fallbackLocaleCodes[kind].split(" ").map((id) => ({id, name: names.of(id)}));
}

// These are shortcuts into the current list. The full picker remains available,
// and saved choices outside the shortlist always have a visible removal button.
function genreChoices(key, items, apiOptions, scope, labelId, attrs) {
  const common = [28, 12, 16, 35, 80, 99, 18, 14, 27, 9648, 10749, 878, 53];
  const available = apiOptions.genres.filter(g => !g.unavailable);
  const suggested = available.filter(g => common.includes(g.id));
  const ids = new Set([...(suggested.length ? suggested : available.slice(0, 12)).map(g => g.id), ...items]);
  const full = items.length >= apiOptions.genre_limit;
  const chips = Array.from(ids, id => {
    const genre = apiOptions.genres.find(g => g.id === id);
    const active = items.includes(id);
    const ordinal = active && key === "fixed_interests" ? (items.indexOf(id) + 1) + ". " : "";
    const hint = genre?.only;
    return '<button type="button" data-builder="toggle-genre" data-key="' + key + '" data-scope="' + scope +
      '" data-genre-id="' + h(id) + '" aria-pressed="' + active + '"' + (full && !active ? " disabled" : "") +
      (hint ? ' title="' + h(genre.name) + '" aria-label="' + h(ordinal + genre.name) + '"' : "") + '>' +
      (active ? icon("check", 14) : "") + h(ordinal + (hint ? genre.shortName : genre?.name || id)) +
      (hint ? icon(hint === "movie" ? "film" : "tv", 13) : "") + '</button>';
  }).join("");
  return '<div class="field"><div class="editor-tags" role="group" aria-labelledby="' + labelId + '">' + chips +
    '<select ' + attrs + ' data-genre="add"' + (full ? " disabled" : "") + '><option value="">All genres…</option>' +
    available.filter(g => !items.includes(g.id)).map(g => '<option value="' + h(g.id) + '">' + h(g.name) + '</option>').join("") +
    '</select></div>' + (full ? '<small>Remove a genre before adding another.</small>' : '') + '</div>';
}

function inputControl(key, definition, value, apiOptions, scope, {labelId, defaultValue} = {}) {
  const attrs = 'data-config="' + key + '" data-scope="' + scope + '"' +
    (labelId ? ' id="' + labelId + '-control" aria-labelledby="' + labelId + '"' : '');
  const field = (control, note) => labelId ? '<div class="field">' + control + (note ? '<small>' + h(note) + '</small>' : '') + '</div>' :
    namedField(definition.label, control, note);
  if (definition.options) {
    const choices = Object.fromEntries(Object.entries(definition.options).map(([id, text]) =>
      [id, id === defaultValue ? text + " (Default)" : text]));
    return field('<select ' + attrs + '>' + options(choices, value) + "</select>");
  }
  if (definition.type === "boolean") return '<label class="toggle-field"><input type="checkbox" role="switch" ' + attrs +
    (definition.note ? ' aria-describedby="' + key + '-note"' : "") + (value ? " checked" : "") +
    '>' + (labelId ? "" : h(definition.label)) + switchState() + '</label>' +
    (definition.note ? '<p class="config-note" id="' + key + '-note">' + h(definition.note) + '</p>' : "");
  if (definition.type === "genres") {
    const items = value || [];
    if (labelId) return genreChoices(key, items, apiOptions, scope, labelId, attrs);
    const list = apiOptions.genres.filter((g) => !items.includes(g.id) && !g.unavailable);
    const name = (id) => apiOptions.genres.find((g) => g.id === id)?.name || id;
    return '<div class="field">' + (labelId ? "" : '<span class="field-label">' + h(definition.label) + '</span>') +
      '<select ' + (labelId ? "" : 'aria-label="' + h(definition.label) + '" ') + attrs + ' data-genre="add">' +
      '<option value="">Add genre…</option>' + options(Object.fromEntries(list.map((g) => [g.id, g.name])), "") +
      '</select><div class="genre-chips">' + items.map((id) => '<button type="button" class="genre" data-builder="remove-genre" data-key="' +
        key + '" data-scope="' + scope + '" data-genre-id="' + id + '" aria-label="Remove ' +
        h(name(id)) + '">' + h(name(id)) + icon("close", 12) + '</button>').join("") + '</div>' +
      (definition.note ? '<small>' + h(definition.note) + '</small>' : '') + '</div>';
  }
  if (definition.type === "textarea") return field('<textarea ' + attrs + ' maxlength="1200" rows="3" placeholder="' +
    h(definition.placeholder) + '">' + h(value) + "</textarea>", "Used when AI guidance is enabled.");
  const numeric = ["range", "number"].includes(definition.type);
  const input = '<input type="' + (definition.type === "ids" ? "text" : definition.type) + '" ' + attrs + ' ' +
    (numeric ? 'min="' + definition.min + '" max="' + definition.max + '" step="' + (definition.step || 1) + '" ' : "") +
    (definition.attrs || "") + ' value="' + h(Array.isArray(value) ? value.join(", ") : value) +
    '" placeholder="' + h(definition.placeholder || (definition.nullable ? "Any" : "")) + '"' + (definition.nullable ? " data-nullable" : "") + ">";
  return field(input + (definition.ends ? '<span class="range-ends"><small>' + definition.ends[0] +
    '</small><small>' + definition.ends[1] + "</small></span>" : ""), definition.note);
}

export function catalogAccess(check, disabled = false) {
  const verified = check?.status === "verified";
  const blocked = check?.status === "blocked";
  const heading = verified ? "Catalog access verified" :
    blocked ? "Catalog access blocked" : "Catalog access unverified";
  return '<section class="aio-publishing' + (blocked ? ' blocked' : '') + '" id="catalog-access" tabindex="-1" aria-live="polite">' +
    '<h3>' + icon(verified ? "checkcircle" : "info", 18) + h(heading) + '</h3>' +
    '<p>' + h(check?.message || "Check that AIOMetadata can retrieve a temporary test shelf from this server.") + '</p>' +
    button("Test catalog access", "test-catalog", {glyph: "refresh", disabled}) + '</section>';
}

export class Builder {
  constructor(profile) {
    this.profile = profile;
    this.history = profile.taste_available && !profile.evaluation ? new RecommendationHistory() : null;
    this.view = "draft";
    this.mobile = "preview";
    this.folded = new Set();
    this.details = new Set();
    this.selected = {};
    this.expandedShelves = new Set();
    this.dirty = false;
    this.edits = 0;
    this.destroyed = false;
    this.preview = {};
    this.publication = {};
    this.publicationRead = 0;
    this.searchResults = null;
    this.editor = null;
    this.job = null;
    this.timer = null;
    this.publicationTimer = null;
    this.selectedSnapshot = "auto";
    this.localeNames = new Map();
    this.localeChoices = new Map();
    this.rotationExamples = new Map();
    this.customFrequency = new Set();
    this.handleClick = this.click.bind(this);
    this.handleChange = this.change.bind(this);
    this.handleInput = this.input.bind(this);
    this.handleSubmit = this.submit.bind(this);
    this.handleDrag = this.drag.bind(this);
    this.handleToggle = this.toggle.bind(this);
    this.handleMenuDismiss = this.dismissStructureMenu.bind(this);
    this.preventLoss = (event) => { if (this.dirty || this.editor?.dirty) event.preventDefault(); };
  }

  async load() {
    const [draft, published] = await Promise.all([request("/api/draft"), request("/api/snapshots")]);
    this.applyDraft(draft);
    this.starterMix = draft.starter_mix;
    this.options = draft.options;
    this.published = published;
    this.selected = {group: this.draft.groups[0]?.id};
    await this.refreshPreview();
    await this.refreshPublication();
    this.attach();
    if (this.draft.groups.length && !this.job && !this.preview.draft) {
      this.run("draft").catch((error) => notice(error.message, true));
    }
  }

  attach() {
    app.addEventListener("click", this.handleClick);
    app.addEventListener("change", this.handleChange);
    app.addEventListener("input", this.handleInput);
    app.addEventListener("submit", this.handleSubmit);
    app.addEventListener("toggle", this.handleToggle, true);
    document.addEventListener("click", this.handleMenuDismiss, true);
    document.addEventListener("keydown", this.handleMenuDismiss, true);
    for (const name of ["dragstart", "dragover", "drop", "dragend", "dragleave"])
      app.addEventListener(name, this.handleDrag);
    window.addEventListener("beforeunload", this.preventLoss);
  }

  destroy() {
    this.cancelEditorJob();
    for (const dialog of this.rotationExamples.keys()) this.unmountRotationExample(dialog);
    this.destroyed = true;
    clearTimeout(this.timer);
    clearTimeout(this.publicationTimer);
    app.removeEventListener("click", this.handleClick);
    app.removeEventListener("change", this.handleChange);
    app.removeEventListener("input", this.handleInput);
    app.removeEventListener("submit", this.handleSubmit);
    app.removeEventListener("toggle", this.handleToggle, true);
    document.removeEventListener("click", this.handleMenuDismiss, true);
    document.removeEventListener("keydown", this.handleMenuDismiss, true);
    for (const name of ["dragstart", "dragover", "drop", "dragend", "dragleave"])
      app.removeEventListener(name, this.handleDrag);
    window.removeEventListener("beforeunload", this.preventLoss);
  }

  applyDraft(data) {
    this.draft = data.draft;
    this.revision = data.revision;
    this.saved = data.saved;
    if (data.backups) this.backups = data.backups;
    this.dirty = false;
  }

  async refreshPreview() {
    const result = await request("/api/preview/latest");
    this.job = result.latest;
    this.preview = result.finished?.result || {};
    this.previewRevision = result.finished?.revision;
    this.previewId = result.finished?.id;
    if (busy(this.job)) this.watch();
  }

  publishReason() {
    if (this.profile.recovery_pending) return "Verify the restored workspace before publishing.";
    if (this.publication.enabled === false) return this.publication.block_reason || "Connect AIOMetadata before publishing.";
    if (!this.publication.enabled) return "Loading publication status.";
    if (this.publication.pending) return "Check the pending publication before making another change.";
    if (this.view !== "draft") return "Open Proposed to review the homepage before publishing.";
    if (this.dirty) return "Save your edits and generate a proposed preview.";
    if (busy(this.job) || busy(this.publication.job)) return "Wait for the current job to finish.";
    if (this.previewRevision !== this.revision) return "Generate a proposed preview for the saved draft.";
    if (this.preview?.draft?.experimental) return "Experimental AI previews are private. Generate a Standard preview to publish.";
    return this.publication.reason || (this.publication.proposed !== this.previewId ? "Checking the reviewed preview." : "");
  }

  async refreshPublication() {
    const read = ++this.publicationRead;
    const previous = this.publication;
    const current = await request("/api/publication");
    if (this.destroyed || read !== this.publicationRead) return;
    this.publication = current;
    if (previous.job?.id === current.job?.id && busy(previous.job) && current.job.status === "done" &&
        current.job.result?.publication === "published" && (current.release !== previous.release ||
        (!previous.direct_active && current.direct_active))) {
      notice(current.job.result.warning || (previous.switch_required ? "Configuration switched. Automatic updates resumed." :
        "Homepage synchronized with AIOMetadata."));
    }
    const changed = previous.release !== current.release ||
      JSON.stringify(previous.rotations) !== JSON.stringify(current.rotations);
    if (changed) {
      this.published = await request("/api/snapshots");
      if (this.view === "history") {
        if (previous.release !== current.release) this.history.refresh();
      } else if (this.view !== "draft") {
        const canvas = app.querySelector(".canvas");
        if (canvas) {
          const scroll = canvas.querySelector(".canvas-content")?.scrollTop || 0;
          canvas.innerHTML = this.canvas();
          canvas.querySelector(".canvas-content").scrollTop = scroll;
          this.bindPosterErrors();
        }
      }
    }
    this.updatePublicationUI();
    this.schedulePublication();
  }

  schedulePublication() {
    clearTimeout(this.publicationTimer);
    const state = this.publication;
    const working = busy(state.job) || busy(state.preparation);
    if (this.destroyed || (!working && !state.release && !state.pending)) return;
    this.publicationTimer = setTimeout(() => this.refreshPublication().catch(() => this.schedulePublication()),
                                      working ? 600 : 5000);
  }

  updatePublicationUI() {
    const publish = app.querySelector('[data-action="builder-publish"]');
    if (publish) {
      const reason = this.publishReason();
      publish.disabled = Boolean(reason);
      publish.title = reason;
    }
    const panel = app.querySelector("#publication-controls");
    if (panel) {
      const html = this.publicationPanel();
      if (panel.innerHTML !== html) panel.innerHTML = html;
    }
    const sync = app.querySelector("#aiometadata-sync");
    if (sync) {
      // Keep the native form, focus and in-progress edits intact while polling.
      const html = this.connectionStatus();
      if (sync.rendered !== html) {
        sync.innerHTML = html;
        sync.rendered = html;
      }
      const disconnect = app.querySelector('[data-action="disconnect"][data-key="aiometadata"]');
      if (disconnect) disconnect.disabled = Boolean(this.publication.pending || this.profile.recovery_pending) || busy(this.publication.job);
    }
  }

  connectionStatus() {
    const state = this.publication;
    if (!state.configuration_hint) {
      if (this.profile.integrations.aiometadata.connected) return '<p class="sync-info">' +
        h(state.block_reason || "Check your AIOMetadata server address and validate the connection again.") + '</p>';
      return state.release ?
        '<p class="sync-info">Automatic updates are paused. Validate the original configuration to resume, or a new one to switch.</p>' : "";
    }
    const pending = Boolean(state.pending);
    const working = busy(state.job);
    let heading, detail, controls = "";
    if (working) {
      heading = "Checking publication";
      detail = state.job.message || "Waiting for AIOMetadata…";
    } else if (pending) {
      heading = state.switch_pending ? "Switch needs verification" : "Publication needs verification";
      detail = state.can_reconcile ? "Check the saved configuration before making another change. This check is read-only." :
        state.block_reason;
      controls = this.pendingControls();
    } else if (this.profile.recovery_pending) {
      heading = "Restored workspace";
      detail = "Publishing and rotations are paused until the server administrator verifies the restored connection.";
    } else if (!state.configuration_approved) {
      heading = "Waiting for approval";
      detail = "Have your Curata server administrator approve this address and the full configuration fingerprint." +
        (state.release ? " Automatic updates are paused." : "");
    } else if (state.switch_required && !state.destination_hint) {
      heading = "Check the server address";
      detail = "Curata can’t display this destination for review. Validate the server address before switching.";
    } else if (state.switch_required) {
      heading = state.switch_token ? "Ready to switch" : "Automatic updates paused";
      detail = state.switch_token ?
        "Rotations are paused. Review the switch to copy your published homepage to this configuration." :
        state.block_reason;
      if (state.switch_token) controls = button("Switch configuration", "switch-homepage", {kind: "primary", glyph: "refresh"});
    } else if (state.direct_active) {
      heading = "Automatic updates active";
      detail = (state.next_refresh ? "Next scheduled rotation · " + formatTime(state.next_refresh) + ". " : "") +
        "To switch to another configuration, disconnect AIOMetadata first.";
    } else if (state.enabled && state.release) {
      heading = "Automatic updates paused";
      detail = "This configuration matches your published homepage. Sync it to resume rotations.";
      controls = button("Sync published homepage", "sync-homepage", {kind: "primary", glyph: "plug"});
    } else {
      heading = "Configuration validated";
      detail = state.enabled ? "Publish a reviewed homepage from Studio to start automatic updates." : state.block_reason;
    }
    const failure = state.job?.status === "failed" && (state.switch_required || pending);
    return '<div class="aio-publishing"><h3>' + (working ? '<span class="spinner"></span>' :
      icon(pending ? "info" : state.direct_active ? "checkcircle" : "server", 18)) + h(heading) + '</h3>' +
      '<p class="aio-destination">' + (state.destination_hint ? h(state.destination_hint) + ' · ' : '') + 'Fingerprint <code>' +
      h(state.configuration_hint) + '</code></p><p>' + h(detail) + '</p>' +
      (failure ? '<p class="form-error">' + h(state.job.message) + '</p>' : '') + controls + '</div>' +
      catalogAccess(state.catalog_check, working);
  }

  pendingControls() {
    const state = this.publication;
    const disabled = !(state.can_reconcile ?? state.enabled) || busy(state.job);
    return '<div class="publication-buttons">' +
      actionButton("Check publication", "reconcile", {disabled}) +
      actionButton("Discard pending attempt", "abandon", {kind: "ghost", disabled}) + "</div>";
  }

  publicationPanel() {
    const state = this.publication;
    const progress = [state.job, state.preparation].find(busy);
    let notice = "";
    if (progress) {
      notice = '<div class="job-line"><span class="spinner"></span><span>' + h(progress.message) +
        '</span><progress max="100" value="' + progress.progress + '"></progress></div>';
    } else if (state.job?.status === "failed" || state.preparation?.status === "failed") {
      const failure = state.job?.status === "failed" ? state.job : state.preparation;
      notice = '<p class="preview-error">' + icon("info", 16) + h(failure.message) + "</p>";
    } else if (this.view === "draft") {
      const reason = this.publishReason();
      notice = '<p class="muted">' + h(reason || "Proposed homepage is ready to publish.") + "</p>";
      if (!this.profile.evaluation && !state.enabled && (!this.profile.integrations.aiometadata.connected || state.switch_required)) {
        notice += button(state.switch_required ? "Review configuration" : "Connect AIOMetadata", "integration-select",
          {kind: "secondary small", glyph: "plug", extra: 'data-key="aiometadata"'});
      }
    }
    if (!progress && !state.pending && state.catalog_check && state.catalog_check.status !== "verified" &&
        !state.job?.message?.includes(state.catalog_check.message)) {
      notice += '<p class="preview-error">' + icon("info", 16) + h(state.catalog_check.message) + '</p>';
    }
    if (state.pending) {
      return notice + '<p class="muted">' + (state.switch_pending ?
        "Check the pending switch before changing the published homepage." :
        "A publication needs verification. The active snapshot advances after verification.") + '</p>' + this.pendingControls();
    }
    if (!state.release || !["published", "next"].includes(this.view)) return notice;
    if (this.view === "next") {
      const unavailable = this.published.groups.filter((g) => state.rotations?.[g.id]?.error || state.rotations?.[g.id]?.hold);
      notice += unavailable.map((g) => '<p class="muted">' +
        h(g.name + " · " + (state.rotations[g.id].hold || state.rotations[g.id].error)) + "</p>").join("");
    }
    const timing = '<p class="muted">' + h(state.direct_active ? "Automatic synchronization active" : "Automatic synchronization paused") +
      (state.last_refresh ? ' · Last publication ' + h(formatTime(state.last_refresh)) : '') +
      (state.direct_active && state.next_refresh ? ' · Next scheduled refresh ' + h(formatTime(state.next_refresh)) : '') + '</p>';
    return notice + timing + '<div class="publication-buttons">' +
      actionButton("Prepare next rotations", "prepare", {disabled: busy(state.preparation) || busy(state.job), glyph: "clock"}) +
      (state.previous ? actionButton("Roll back homepage", "rollback",
        {disabled: !state.direct_active || busy(state.job), glyph: "back"}) : "") + "</div>";
  }

  async publicationAction(action, group = null) {
    const reviewed = this.publication;
    const switching = action === "switch";
    if (switching && (!reviewed.switch_required || !reviewed.switch_token || !reviewed.release ||
        !reviewed.destination_hint || !reviewed.configuration_hint || this.profile.recovery_pending ||
        reviewed.pending || busy(reviewed.job))) throw new Error("Review the current AIOMetadata connection before switching.");
    const messages = {
      publish: ["Publish this homepage?", "Curata will synchronize the reviewed shelves with the connected AIOMetadata configuration. Timed groups keep their own schedules.", "Publish"],
      rotate: ["Publish this group’s next rotation?", "Curata will publish the prepared shelves. Other groups keep their schedules.", "Rotate group"],
      rollback: ["Restore the previous homepage?", "Curata will replace its current catalogs with the previous verified snapshot.", "Roll back"],
      sync: ["Synchronize the published homepage?", "Curata will resume automatic updates through the approved AIOMetadata connection. Your draft stays as saved.", "Synchronize"],
      switch: ["Switch AIOMetadata configuration?",
        "Copy the published homepage to " + reviewed.destination_hint + " (fingerprint " + reviewed.configuration_hint +
        ")? Your draft stays private. Once verified, rotations resume on the same schedule. The old configuration keeps its settings, but its Curata links will stop working.",
        "Switch configuration"],
      abandon: ["Discard the pending publication?", "Curata will check that the remote configuration is still at its pre-write version before discarding the attempt.", "Discard attempt"],
    };
    const revision = this.revision;
    if (action === "publish" && this.publishReason()) throw new Error(this.publishReason());
    if (messages[action] && !await confirmAction(...messages[action])) return false;
    if (switching && (this.destroyed || this.profile.recovery_pending || reviewed.release !== this.publication.release ||
        reviewed.destination_hint !== this.publication.destination_hint || reviewed.configuration_hint !== this.publication.configuration_hint ||
        reviewed.switch_token !== this.publication.switch_token || this.publication.pending || busy(this.publication.job))) {
      throw new Error("The homepage or connection changed. Review the new details before switching.");
    }
    if (action === "publish" && (this.dirty || this.revision !== revision)) {
      throw new Error("The draft changed. Review the proposed homepage again.");
    }
    const job = await request("/api/publication", {action, confirmed: true, release: reviewed.release,
      ...(switching ? {switch_token: reviewed.switch_token} : {group, revision, proposal: reviewed.proposed})});
    ++this.publicationRead;
    if (action === "prepare") this.publication.preparation = job;
    else this.publication.job = job;
    if (["publish", "rotate", "rollback", "sync"].includes(action)) this.view = "published";
    if (action === "prepare") { this.view = "next"; this.selectedSnapshot = "prepared"; }
    this.renderIfOpen();
    this.updatePublicationUI();
    this.schedulePublication();
    return true;
  }

  get group() { return this.editor?.group || this.draft.groups.find((g) => g.id === this.selected.group); }
  get row() { return this.group?.rows.find((r) => r.id === (this.editor ? this.editor.row : this.selected.row)); }

  header(area = "workspace") {
    const tab = (label, action, key, glyph) => button(label, action, {
      kind: area === key ? "nav current" : "nav", glyph,
      extra: area === key ? 'aria-current="page"' : "",
    });
    return '<header class="topbar builder-topbar"><div class="top-inner">' + brand() +
      '<nav class="main-nav" aria-label="Workspace">' + tab("Homepage Studio", "workspace", "workspace", "layout") +
      (this.profile.taste_available ? tab("Taste Profile", "taste-profile", "taste", "spark") : "") +
      tab("Integrations", "integrations", "integrations", "plug") +
      tab("Settings", "settings", "settings", "sliders") +
      '</nav><div class="top-actions"><span class="local-label"><i></i> ' +
      (this.profile.evaluation === "personal" ? "Private evaluation" : this.profile.evaluation_artwork ?
        "Synthetic review" : this.profile.evaluation ? "Offline review" : "Local workspace") +
      '</span><span class="user-sigil" title="' +
      h(this.profile.user) + '">' + h(this.profile.user.slice(0, 1).toUpperCase()) + "</span>" +
      button("Sign out", "logout", {kind: "ghost signout", glyph: "logout", extra: 'aria-label="Sign out"'}) + "</div></div></header>";
  }

  render() {
    const restoreHistory = this.view === "history" && this.history?.preserve();
    const tracker = activeTracker(this.profile);
    const history = this.profile.integrations[tracker]?.synced_at;
    for (const dialog of this.rotationExamples.keys()) this.unmountRotationExample(dialog);
    if (this.revision === 1 && !this.draft.groups.length && !this.published.groups.length) {
      const mixChoice = (key, label) => {
        const {movie, series} = this.starterMix[key];
        const shelves = (count, type) => count + " " + type + (count === 1 ? " shelf" : " shelves");
        const summary = [movie && shelves(movie, "movie"), series && shelves(series, "series")].filter(Boolean).join(", ");
        return '<label class="check-line"><input type="radio" name="starter-format" value="' + key + '"' +
          (key === "personalized" ? " checked" : "") + '><span>' + label + ' · ' + h(summary) + '</span></label>';
      };
      app.innerHTML = this.header() + '<main class="start-home"><h1 tabindex="-1">Design your homepage</h1>' +
        '<div class="start-options"><section class="panel start-option">' + icon("spark", 25) +
          '<h2>Suggested layout</h2>' + (this.starterMix ?
            '<p>Choose how many movie and series shelves appear across For You and Discover. Only For You changes. Trending stays separate.</p>' +
            mixChoice("personalized", "Default") + mixChoice("history", (trackerLabels[tracker] || "Watch") + " history") :
            '<p>' + (history ?
            'For You, Discover and Trending use available history and metadata.' :
            this.profile.questionnaire?.active ?
              'Your taste answers can help choose themes and rank titles on personalized shelves.' :
              'Start with general suggestions. Personalize them with Taste Profile or a tracker.') + '</p>') +
          actionButton("Use layout and preview", "start", {kind: "primary", extra: 'data-key="personalized"'}) +
          (this.profile.integrations.tmdb.connected ? '<small>Creates a private draft</small>' :
            '<small>Only cached titles can appear.</small>' + button("Connect TMDB", "integrations", {kind: "ghost", extra: 'data-key="tmdb"'})) +
          '</section><section class="panel start-option">' + icon("layout", 25) +
        '<h2>Build from scratch</h2><p>Design your homepage exactly the way you want.</p>' +
        actionButton("Build from scratch", "start", {kind: "secondary", extra: 'data-key="scratch"'}) + '</section></div></main>';
      return;
    }
    this.reconcileSelection();
    app.innerHTML = this.header() + '<main class="workspace"><div class="workspace-heading"><div>' +
      '<h1 tabindex="-1">Homepage Studio</h1>' +
      '<p>' + (this.profile.evaluation === "personal" ?
        "Private evaluation · " + (history ? "Saved " + trackerLabels[tracker] + " history available" : "No synced watch history yet") :
        this.profile.evaluation === "synthetic" ? (this.profile.evaluation_artwork ?
          "Synthetic history · TMDB artwork · December 4 fixture" : "Synthetic history · Offline preview · December 4 fixture") :
        this.profile.evaluation ? "Offline review · No connected providers" :
        "Arrange your shelves and preview changes before publishing.") + '</p></div>' +
      '<div class="workspace-actions">' + this.saveMark() +
      '<div class="draft-actions">' + actionButton("Save draft", "save", {kind: "secondary", glyph: "check"}) +
      this.draftOptions() + '</div>' +
      actionButton("Generate preview", "generate", {kind: "secondary", glyph: "refresh", disabled: busy(this.job)}) +
      (this.profile.discovery_comparison === true ?
        actionButton("Compare P16", "compare-p16", {kind: "primary", glyph: "compare", disabled: busy(this.job),
          extra: 'title="Compare Standard Discovery and P16 on the saved draft without publishing."'}) : "") +
      (this.profile.experimental_ai ? actionButton("Experimental AI preview", "experimental", {kind: "secondary", glyph: "spark",
        disabled: busy(this.job) || !this.profile.experimental_ai.ready,
        extra: 'title="' + h(this.profile.experimental_ai.ready ? this.profile.experimental_ai.label + " · about $" +
          this.profile.experimental_ai.typical_usd.toFixed(3) + " per request" :
          "Choose Experimental AI Discovery in Integrations and save an OpenRouter key first") + '"'}) : "") +
      actionButton("Publish", "publish", {kind: "primary", glyph: "upload", disabled: Boolean(this.publishReason()),
        extra: 'title="' + h(this.publishReason()) + '"'}) + '</div></div>' +
      '<div class="workbench show-' + this.mobile + '"><aside class="structure panel" aria-label="Homepage structure">' + this.structure() +
      '</aside><section class="canvas panel" aria-label="Homepage preview">' + this.canvas() + "</section></div></main>" +
      '<footer class="builder-footer"><span>Curata · Local workspace</span><span>' + h(this.profile.attribution) + "</span></footer>";
    this.history?.mount(app.querySelector(".recommendation-history"), this.draft);
    if (restoreHistory) restoreHistory();
    this.bindPosterErrors();
  }

  saveMark() {
    return '<span id="save-mark" class="' + (this.dirty ? "dirty" : "saved") + '" role="status">' +
      icon(this.dirty ? "info" : "checkcircle", 16) + (this.dirty ? "Unsaved changes" : "Draft saved") + "</span>";
  }

  draftOptions() {
    const backupButtons = (this.backups || []).map(({revision, created}) => actionButton(
      `Restore revision ${revision} · ${formatTime(created)}`, "restore-draft",
      {kind: "ghost", extra: 'data-key="' + revision + '"'})).join("");
    return '<details class="structure-menu studio-draft-menu" name="studio-structure-actions"><summary aria-label="Draft options" title="Draft options">' +
      icon("down", 14) + '</summary><div>' + actionButton("Saved feedback", "saved-feedback", {kind: "ghost"}) +
      actionButton("Reset to Curata’s recommended homepage", "starter", {kind: "ghost"}) +
      (backupButtons ? '<strong>Draft backups</strong>' + backupButtons : '') + '</div></details>';
  }

  updateSaveMark() {
    const current = document.querySelector("#save-mark");
    if (current) current.outerHTML = this.saveMark();
  }

  structure() {
    const rendered = new Map(this.displayDraft().flatMap((g) => g.rows.map((r) => [r.id, r.name])));
    const shelves = this.draft.groups.reduce((sum, group) => sum + group.rows.length, 0);
    const groups = this.draft.groups.filter((group) => !group.standalone).length;
    const foldedAll = this.draft.groups.every(group => group.standalone || this.folded.has(group.id));
    const menu = (group, row) => {
      const data = ' data-group="' + group.id + '"' + (row ? ' data-row="' + row.id + '"' : "");
      return '<details class="structure-menu" name="studio-structure-actions"><summary aria-label="' +
        (row ? "Shelf actions" : "Group actions") + '">' + icon("more", 17) + '</summary><div>' +
        actionButton("Edit", row ? "select-row" : "select-group", {kind: "ghost", extra: data}) +
        actionButton("Move up", "structure-up", {kind: "ghost", extra: data, disabled: positionPinned(row)}) +
        actionButton("Move down", "structure-down", {kind: "ghost", extra: data, disabled: positionPinned(row)}) +
        (row ? actionButton(row.position_pinned ? "Unpin position" : "Pin position", "structure-pin", {kind: "ghost", glyph: "pin", extra: data}) : "") +
        actionButton("Duplicate", "structure-duplicate", {kind: "ghost", extra: data}) +
        actionButton("Remove", "structure-remove", {kind: "danger ghost", extra: data}) + '</div></details>';
    };
    return '<div class="panel-heading"><div><h2>' + icon("layer", 17) +
      'Structure</h2><p class="structure-caption">' + groups + " " +
      (groups === 1 ? "group" : "groups") + " · " +
      shelves + (shelves === 1 ? " shelf" : " shelves") + "</p></div>" +
      iconButton("plus", "Add group", "add-group") +
      (groups ? iconButton(foldedAll ? "down" : "up", foldedAll ? "Expand all groups" : "Collapse all groups",
        "collapse-all", 'aria-expanded="' + !foldedAll + '"') : "") +
      actionButton("Close", "mobile", {kind: "ghost structure-toggle", glyph: "close", extra: 'data-key="preview" aria-label="Close structure"'}) +
      '</div><div class="structure-body">' +
      this.draft.groups.map((group) => {
        const folded = this.folded.has(group.id), active = this.selected.group === group.id && !this.row;
        const due = this.published.groups.find((g) => g.id === group.id)?.due;
        const rowText = (row) => {
          const rowName = row.name || row.theme || rendered.get(row.id) || this.recipeName(row.recipe);
          return '<li class="structure-row' + cls(this.selected.row === row.id, "active") +
            '" draggable="' + !row.position_pinned + '"' + (group.standalone ? "" : ' data-drag-row="' + row.id + '"') + ' data-drag-group="' + group.id + '">' +
            '<button type="button" data-builder="select-row" data-group="' + group.id + '" data-row="' + row.id +
            '" title="' + h(rowName) + '"' + (this.selected.row === row.id ? ' aria-current="true"' : "") +
            '>' + icon(isMovie(row) ? "film" : "tv", 15) + '<span>' + h(rowName) + '</span>' +
            (row.position_pinned ? '<i class="pin-mark" title="Position pinned. Titles still follow this shelf’s content settings." aria-label="Position pinned">' +
              icon("pin", 13) + "</i>" : '') +
            (["pinned", "manual"].includes(row.mode) ? '<i class="pin-mark" title="Content pinned">' + icon("lock", 13) + "</i>" :
              row.mode === "dynamic" ? '<i class="dynamic-mark" title="Dynamic"></i>' : '') +
            (!aiSoon(this.profile, "discovery") && ((row.overrides.engine || group.settings.engine) === "ai" &&
              !["pinned", "manual"].includes(row.mode) || row.mode === "ai") ?
              '<i class="ai-accent" title="AI-enabled discovery">' + icon("spark", 13) + '</i>' : '') +
            '</button>' + menu(group, row) + '</li>';
        };
        if (group.standalone) return '<ul class="standalone-entry" data-drag-group="' + group.id + '">' + rowText(group.rows[0]) + '</ul>';
        return '<section class="tree-group' + cls(active, "active") + cls(this.selected.group === group.id, "selected-parent") +
          '" data-drag-group="' + group.id + '">' +
          '<div class="tree-head" draggable="true" data-drag-group="' + group.id + '">' +
          iconButton(folded ? "chevron" : "down", (folded ? "Expand " : "Collapse ") + group.name, "collapse",
            'data-group="' + group.id + '" aria-expanded="' + !folded + '"') +
          '<button class="tree-label" type="button" data-builder="select-group" data-group="' + group.id + '"' +
          (active ? ' aria-current="true"' : "") + '><strong>' + h(group.name) +
          '</strong><small title="' + h(due ? "Next published rotation " + formatTime(due) : "") + '">' +
          smallPolicy(group.settings.policy, group.settings.hours) + "</small></button>" +
          iconButton("plus", "Add shelf to " + group.name, "add-row", 'data-group="' + group.id + '"') +
          menu(group) + "</div>" +
          (folded ? "" : '<ul class="tree-rows">' + group.rows.map(rowText).join("") + '</ul>') + "</section>";
      }).join("") + '<div class="home-drop" data-drop-home>Move shelf to homepage</div></div><div class="structure-add">' +
      actionButton("Add shelf", "add-standalone", {kind: "secondary", glyph: "plus"}) +
      actionButton("Add group", "add-group", {kind: "secondary", glyph: "plus"}) + '</div>';
  }

  displayDraft() {
    const results = new Map((this.preview.draft?.groups || []).map((g) => [g.id, g]));
    return this.draft.groups.map((group) => {
      const match = results.get(group.id), config = group.settings;
      const rendered = new Map((match?.rows || []).map((r) => [r.id, r]));
      return { id: group.id, name: group.name, standalone: group.standalone, policy: config.policy, hours: config.hours, due: match?.due, ai: match?.ai,
        generation: match?.generation || 0, rows: group.rows.map((r) => {
          const old = rendered.get(r.id);
          const manual = r.mode === "manual" || (r.mode === "pinned" && r.items.length);
          const effective = config.target ?? this.options.defaults.target;
          const next = manual ? r.items.slice(0, r.mode === "pinned" ? r.items.length : r.overrides.target ?? effective) :
            old?.items || [];
          return {id: r.id, type: r.type, name: old?.message?.startsWith("General discovery") && r.mode === "seed" ? old.name :
            r.name || r.theme || old?.name || (r.recipe === "composed" && (r.mode === "dynamic" ||
              (r.mode === "inherit" && config.behavior === "dynamic")) ? "Automatic " + labels.types[r.type].toLowerCase() : this.recipeName(r.recipe)),
            mode: manual ? r.mode : old?.mode || r.mode, message: manual ? (next.length ? "" : "Choose titles in shelf settings.") :
              old?.message ?? "Generate a preview for this catalog.",
            status: old?.status, why: old?.why, explanation: manual && next.length ?
              {reason: "This collection contains titles you selected or pinned."} : old?.explanation, items: next,
            // 0.13.1: the experimental AI outcome, request usage and Standard comparison reach Proposed
            ...(manual || !old ? {} : Object.fromEntries(["fill", "attribution", "ai_request", "ai_outcome", "standard_comparison", "mix_genre", "keep_theme"]
              .filter((field) => old[field] !== undefined).map((field) => [field, old[field]])))};
        })};
    });
  }

  canvas() {
    const active = this.view;
    const tabIcons = {draft: "eye", published: "layout", next: "clock", compare: "compare", history: "history"};
    const views = this.history ? {...viewLabels, history: "History"} : viewLabels;
    const rawNext = this.preview.next?.groups;
    const livePrepared = this.published.prepared.length > 0;
    const showPrepared = livePrepared && (this.selectedSnapshot === "prepared" || !rawNext);
    const readyNext = showPrepared ? this.published.groups.map((g) => this.published.prepared.find((p) => p.id === g.id) || g) : rawNext;
    const base = this.published.groups.length ? this.published.groups : this.displayDraft();
    const planned = active === "draft" ? this.displayDraft() : active === "published" ? this.published.groups : readyNext || [];
    const label = active === "draft" ? "PROPOSED" : active === "published" ? (this.published.synced ? "PUBLISHED" : "LOCAL SNAPSHOT") :
      showPrepared ? "PREPARED" : "SIMULATED";
    const text = active === "draft" ? "Homepage preview" : active === "published" ? "Current homepage" :
      active === "next" ? "Next rotation" : "Compare snapshots";
    let contents;
    if (active === "history") {
      contents = '<div class="canvas-content recommendation-history" role="region" aria-label="Recommendation history" tabindex="0"></div>';
    } else if (active === "compare") {
      contents = readyNext?.length ? this.comparison(base, readyNext, showPrepared) : emptyPanel("compare", "A next snapshot is needed",
        "Simulate a rotation to see what changes.", actionButton("Simulate next rotation", "simulate", {glyph: "refresh", disabled: busy(this.job)}));
    } else if (planned.length) {
      contents = planned.map((group) => this.previewGroup(group, active === "draft")).join("");
    } else if (active === "draft") {
      contents = emptyPanel("layout", "Build your homepage", "Start with a shelf, a group, or a personalized template.",
        actionButton("Add shelf", "add-standalone", {glyph: "plus", kind: "primary"}) +
        actionButton("Add group", "add-group", {glyph: "plus", kind: "secondary"}) +
        actionButton("Load personalized template", "starter", {kind: "secondary"}) +
        (this.published.groups.length ? actionButton("Import current", "import", {kind: "ghost"}) : ""));
    } else if (active === "published") {
      contents = this.profile.evaluation ? emptyPanel("lock", "Private evaluation", "Use Proposed and Next rotation to compare. This workspace cannot publish.") :
        emptyPanel("tv", "No published homepage", "Generate a proposal, then connect AIOMetadata and publish the reviewed homepage.");
    } else {
      contents = emptyPanel("clock", "No next snapshot yet", "Simulate the next due groups to see how your draft could change.",
        actionButton("Simulate next rotation", "simulate", {glyph: "refresh", disabled: busy(this.job)}));
    }
    const toolbar = '<div class="canvas-toolbar">' +
      actionButton("Structure", "mobile", {kind: "secondary structure-toggle", glyph: "layer", extra: 'data-key="structure"'}) +
      '<nav class="view-tabs" aria-label="Preview state">' +
      Object.entries(views).map(([key, value]) => '<button type="button" data-builder="view" data-key="' + key + '"' +
        (key === active ? ' class="current" aria-current="true"' : "") + ">" + icon(tabIcons[key], 16) + h(value) + "</button>").join("") + '</nav>' +
      (active === "history" ?
        '<button type="button" class="btn ghost simulate-button" aria-label="Refresh history" data-builder="history-refresh">' +
        icon("refresh", 15) + '<span>Refresh</span></button>' :
      '<button type="button" class="btn ghost simulate-button" aria-label="Simulate next rotation" title="Simulate next rotation" data-builder="simulate"' +
      (busy(this.job) ? " disabled" : "") + ">" + icon("refresh", 15) + "<span>Simulate next</span></button>") + "</div>";
    if (active === "history") return toolbar + contents;
    return toolbar + '<div class="canvas-content" role="region" aria-label="Shelves" tabindex="0"><div class="canvas-heading"><div>' +
      '<h2 class="sr-only">' + text + '</h2><div class="preview-state">' + status(label, active === "published" && this.published.synced ? "good" : "quiet") +
      (active === "draft" ? '<span>Changes stay in your draft</span>' : active === "next" && !showPrepared && this.preview.next ?
        '<span>' + h(formatTime(this.preview.next.at)) + "</span>" : "") +
      // P11.9: which discovery library generated this preview (the selected one, after a switch)
      (sourceNote((active === "next" ? this.preview.next : this.preview.draft)?.source)) + '</div></div>' +
      (livePrepared && rawNext && ["next", "compare"].includes(active) ? '<label class="snapshot-picker"><span class="sr-only">Choose next snapshot</span>' +
        '<select data-snapshot-choice>' + options({auto: "Simulated", prepared: "Prepared"}, showPrepared ? "prepared" : "auto") + "</select></label>" : "") +
      '</div><div id="job-status" aria-live="polite" role="status">' + this.jobStatus() + "</div>" +
      '<div id="publication-controls" aria-live="polite">' + this.publicationPanel() + "</div>" +
      (active === "draft" && this.previewRevision === this.revision ? experimentalBanner(this.preview.draft, this.previewId) : "") +
      contents + '</div>';
  }

  jobStatus() {
    if (busy(this.job)) return '<div class="job-line"><span class="spinner"></span><span>' + h(this.job.message || "Queued") +
      '</span><progress max="100" value="' + (this.job.progress || 0) + '"></progress></div>';
    if (this.job?.status === "failed") return '<p class="preview-error">' + icon("info", 16) + h(this.job.message) + "</p>";
    return "";
  }

  previewGroup(group, editable, showPublication = true) {
    const selectedGroup = this.selected.group === group.id && !this.row;
    const rotation = showPublication && this.view === "published" ? this.publication.rotations?.[group.id] : null;
    const controls = rotation && rotation.policy !== "static" ? '<div class="publication-group">' +
      '<span class="muted">' + h(rotation.hold || (rotation.ready ? "Next rotation ready" : rotation.error || "Next rotation not ready")) + '</span>' +
      actionButton(group.standalone ? "Rotate shelf" : "Rotate group", "rotate", {kind: "small", disabled: !rotation.ready || !this.publication.direct_active ||
        Boolean(rotation.hold) || Boolean(this.publication.pending) || busy(this.publication.job),
        extra: 'data-group="' + h(group.id) + '"'}) + "</div>" : "";
    const runtime = group.ai;
    const planning = runtime ? '<div class="group-ai-status">' + aiStatus(runtime) + '<span class="muted">' +
      h(runtime.active && ["fallback", "disabled"].includes(runtime.plan) ? "Standard discovery supplied this snapshot." : runtime.reason) +
      '</span></div>' : "";
    const editGroup = editable && !group.standalone ? '<button class="preview-edit" type="button" data-builder="select-group" data-group="' +
      h(group.id) + '">' + icon("sliders", 15) + 'Edit group</button>' : "";
    return '<section class="preview-group' + cls(group.standalone, "standalone-preview") + '"><div class="preview-group-title"><span>' + icon(group.standalone ? "clock" : "layer", 18) +
      (group.standalone ? "" : editable ? '<button type="button" data-builder="select-group" data-group="' + group.id + '">' + h(group.name) + "</button>" :
        "<strong>" + h(group.name) + "</strong>") + '</span>' + smallPolicy(group.policy, group.hours) +
      (group.due && !this.publication.rotations?.[group.id]?.hold ? '<span class="preview-timing" title="' + h(formatTime(group.due)) + '">Next ' + h(formatTime(group.due)) + '</span>' : "") +
      (selectedGroup && editable ? '<i class="current-group"></i>' : "") + editGroup + '</div>' + planning + controls +
      (group.rows.length ? group.rows.map((row) => {
        const isSelected = editable && this.selected.row === row.id;
        const target = (shelf) => shelf.fill?.target ?? shelf.target ?? this.shelfTarget(group.id, shelf.id);
        const editShelf = editable ? '<button type="button" class="preview-edit" data-builder="select-row" data-group="' + h(group.id) +
          '" data-row="' + h(row.id) + '">' + icon("sliders", 15) + 'Edit shelf</button>' : "";
        const explain = explainShelf(row);
        const keep = editable && row.keep_theme && !this.dirty && !busy(this.job) && this.previewRevision === this.revision ?
          '<button type="button" class="preview-edit" data-builder="keep-theme" data-group="' + h(group.id) +
          '" data-row="' + h(row.id) + '" title="Keep the theme and refresh its titles on schedule">' +
          icon("layer", 15) + 'Keep theme</button>' : "";
        return '<div class="preview-row' + cls(isSelected, "selected-row") + '"><div class="preview-row-head">' +
          (editable ? '<button type="button" data-builder="select-row" data-group="' + group.id + '" data-row="' + row.id + '">' +
            h(row.name) + "</button>" : '<h3>' + h(row.name) + '</h3>') +
          '<div class="preview-row-tags">' + (editable ? aiFlag(row) : "") + flag(row) + '<span>' + h(labels.types[row.type]) + "</span>" +
          (row.items.length ? '<span class="title-count">' + titleCount(row.items.length, target(row)) + "</span>" : "") +
          '</div></div>' +
          (row.items.length ? posterStrip(row.items, this.shelfKey(row), this.expandedShelves.has(this.shelfKey(row)), row.name,
            this.profile.evaluation==="synthetic" && !this.profile.evaluation_artwork, showPublication, row) :
            '<div class="blank-row">' + icon(row.status === "unavailable" ? "info" : "film", 18) +
            '<span>' + h(row.message || "No titles in this snapshot.") + '</span></div>') +
          (showPublication ? '<div class="shelf-links">' + explain + (keep ? '<div class="shelf-tools">' + keep + editShelf + '</div>' : editShelf) + '</div>' : explain) +
          (row.mix_genre && editable && !this.dirty && this.previewRevision === this.revision ? '<small class="row-note">Shelf mix · ' +
            h(this.options.genres.find(g => g.id === row.mix_genre)?.name) + '</small>' : "") +
          (row.items.length && row.message ? '<small class="row-note">' + h(row.message) + '</small>' : "") +
          (row.items.length && row.items.length < (target(row) || 0) && fillNotes[row.fill?.limited_by] ?
            '<small class="row-note fill-note">' + h(fillNotes[row.fill.limited_by]) + '</small>' : "") + "</div>";
      }).join("") : '<p class="muted no-catalogs">No catalogs in this group.</p>') + '</section>';
  }

  comparison(base, next, prepared) {
    const map = (groups) => new Map(groups.flatMap((g) => g.rows.map((r) => [r.id, {row: r, group: g.name}])));
    const before = map(base), after = map(next);
    const keys = new Set([...before.keys(), ...after.keys()]);
    const leftLabel = this.published.groups.length ? (this.published.synced ? "Published" : "Current local snapshot") : "Draft preview";
    const rightLabel = prepared ? "Prepared rotation" : "Simulated rotation";
    const visual = [];
    const examples = (data, title) => {
      const items = data?.row.items.slice(0, 3);
      return '<div><h4>' + title + '</h4>' + (data ?
        '<p class="muted">' + h(data.group) + " · " + h(data.row.name) + '</p>' : "") +
        (items?.length ? posterStrip(items, "", false, data.row.name,
          this.profile.evaluation === "synthetic" && !this.profile.evaluation_artwork, true, data.row) :
          '<p class="muted">' + (items ? "No titles" : "No shelf") + '</p>') + '</div>';
    };
    const rows = [...keys].map((key) => {
      const a = before.get(key), b = after.get(key);
      const aIds = a?.row.items.map((i) => i.id) || [], bIds = b?.row.items.map((i) => i.id) || [];
      const added = (b?.row.items || []).filter((item) => !aIds.includes(item.id));
      const removed = (a?.row.items || []).filter((item) => !bIds.includes(item.id));
      const moved = a && b && a.group !== b.group;
      const titles = a && b && a.row.name !== b.row.name;
      const order = !added.length && !removed.length && aIds.some((v, i) => v !== bIds[i]);
      const flags = [added.length && "+" + added.length, removed.length && "−" + removed.length,
        moved && "Moved", titles && "Renamed", order && "Reordered"].filter(Boolean);
      if (!this.editor) {
        const change = !a ? "Added" : !b ? "Removed" : flags.length ? flags.join(" · ") : "Unchanged";
        visual.push('<section class="rotation-pair"><div><h3>' + h(b?.row.name || a.row.name) +
          '</h3><small>' + h(change) + '</small></div><div class="rotation-pair-grid">' +
          examples(a, leftLabel) + examples(b, rightLabel) + '</div></section>');
      }
      const titleChanges = [["Added titles", added], ["Removed titles", removed]].filter(([, items]) => items.length)
        .map(([title, items]) => "<div><strong>" + title + "</strong><ul>" +
          items.map((item) => "<li>" + h(item.name) + "</li>").join("") + "</ul></div>").join("");
      return '<tr><td><small>' + h(a?.group || "") + '</small><strong>' + h(a?.row.name || "—") +
        '</strong></td><td><small>' + h(b?.group || "") + '</small><strong>' + h(b?.row.name || "—") +
        '</strong></td><td>' + h(!a ? "Added" : !b ? "Removed" : flags.length ? flags.join(" · ") : "Unchanged") + "</td></tr>" +
        (titleChanges ? '<tr><td colspan="3"><details class="compare-titles"><summary>View title changes</summary><div>' +
          titleChanges + "</div></details></td></tr>" : "");
    });
    const orderA = base.flatMap((g) => g.rows.map((r) => r.id)), orderB = next.flatMap((g) => g.rows.map((r) => r.id));
    const position = orderA.length === orderB.length && orderA.every((id) => orderB.includes(id)) &&
      orderA.some((id, i) => id !== orderB[i]);
    return (position ? '<p class="compare-note">' + icon("info", 15) + " Catalog order changed.</p>" : "") +
      (visual.length ? '<details class="rotation-details"><summary>View all title changes</summary>' : '') +
      '<div class="compare-table"><table><thead><tr><th scope="col">' + leftLabel +
      '</th><th scope="col">' + rightLabel + '</th><th scope="col">Change</th></tr></thead><tbody>' +
      rows.join("") + "</tbody></table></div>" + (visual.length ? '</details>' + visual.join("") : "");
  }

  recipeName(id) { return this.options?.recipes.find((r) => r.id === id)?.name || "Untitled catalog"; }

  feedbackChanged() {
    if (this.destroyed) return;
    if (this.view === "history") {
      this.history.refresh();
      document.querySelector(".td-ledger[open]")?.addEventListener("close", () => {
        app.querySelector('.recommendation-history [data-builder="saved-feedback"]')?.focus({preventScroll:true});
      }, {once:true});
    }
    this.previewRevision = null;
    this.previewId = null;
    this.updatePublicationUI();
    this.refreshPublication().catch(() => this.schedulePublication());
  }

  showTitle(button) {
    const {item, row, kind, heading} = button.dataset;
    const title = button.closest(".poster-card").querySelector("strong").textContent;
    openTitle(button, {item, shelf:row, type:kind, name:heading}, title,
      button.querySelector("img"), request, () => this.feedbackChanged());
  }

  // An expanded shelf stays expanded across re-renders of the same view (Proposed, Current, Next, the editor).
  shelfKey(row) { return (this.editor ? "editor-" + (this.editor.previewView || "draft") : this.view) + ":" + row.id; }

  toggleShelf(key, expand) {
    if (expand) this.expandedShelves.add(key);
    else this.expandedShelves.delete(key);
    for (const strip of app.querySelectorAll(".poster-strip[data-shelf]")) {
      if (strip.dataset.shelf !== key) continue;
      strip.classList.toggle("collapsed", !expand);
      if (!expand) strip.scrollLeft = 0;
      (expand ? strip : strip.querySelector(".see-all-tile:not(.show-less)"))?.focus({preventScroll: true});
    }
  }

  // The titles a generated shelf aims for: its own override, else its group's setting (none for pinned collections).
  shelfTarget(groupId, rowId) {
    const group = this.draft.groups.find((item) => item.id === groupId);
    const row = group?.rows.find((item) => item.id === rowId);
    if (!row || ["manual", "pinned"].includes(row.mode)) return null;
    return row.overrides.target ?? group.settings.target ?? this.options.defaults.target;
  }

  frequencyControl(group, independent = false, compact = false) {
    const config = group.settings;
    const preset = config.policy === "interval" ? this.customFrequency.has(group.id) || !frequencies[config.hours] ? "custom" : String(config.hours) : config.policy;
    return namedField(compact ? "Refresh schedule" : "Refresh frequency", '<select data-frequency="' + (independent ? "schedule" : "group") + '">' + options(frequencies, preset) + '</select>',
      compact ? "" : config.policy === "static" ? "Stays as published until you edit it." : config.policy === "manual" ?
        "Refreshes only when you choose to rotate it." : "Refreshes on its own schedule.") +
      (preset === "custom" ? namedField("Rotation interval", '<input data-config="hours" data-scope="' + (independent ? "schedule" : "group") + '" maxlength="18" value="' +
        h(intervalText(config.hours)) + '">', "Use s for seconds, m for minutes, or h for hours.") : "");
  }

  mixPanel(group) {
    if (!group.theme_mix && ["trending", "themed"].includes(group.settings.intent)) return "";
    return '<section class="mix-panel" aria-labelledby="mix-title">' +
      '<header><h4 id="mix-title">' + icon("layer", 17) + ' Shelf mix</h4>' +
        '<div class="mix-tabs" role="group" aria-label="Shelf mix">' +
      [["auto", "Automatic"], ["custom", "Custom"]].map(([value, label]) =>
        '<button type="button" data-builder="mix-mode" data-key="' + value + '" aria-pressed="' +
        (Boolean(group.theme_mix) === (value === "custom")) + '">' + label + '</button>').join("") + '</div></header>' +
      '<div data-mix-body></div></section>';
  }

  async loadMix(suggest = false, focus = "") {
    const editor = this.editor, body = app.querySelector("[data-mix-body]");
    if (!body || !editor || editor.row) return;
    const group = editor.group;
    const mix = group.theme_mix;
    if (!mix) {
      body.innerHTML = '<p>Curata chooses the themes. Choose Custom to reserve shelves for genres you like.</p>';
      return;
    }
    const requestId = editor.mixRequest = (editor.mixRequest || 0) + 1;
    const current = () => this.editor === editor && editor.mixRequest === requestId && body.isConnected;
    body.setAttribute("aria-busy", "true");
    if (suggest) {
      const button = body.querySelector("[data-builder=mix-suggest]");
      button.disabled = true;
      button.textContent = "Checking your library…";
    }
    if (!body.childElementCount) body.innerHTML = '<p>Checking your shelves…</p>';
    try {
      const info = await request("/api/draft/theme-mix", {group: {...group, name: group.name.trim() || "Group"}, suggest});
      if (!current()) return;
      if (info.conflict) {
        body.innerHTML = '<p role="alert">' + h(info.conflict) + ' Switch to Automatic to leave your other settings as they are.</p>';
        return;
      }
      if (suggest) {
        if (Object.keys(info.suggestion).length) {
          group.theme_mix = info.suggestion;
          for (const id of Object.keys(group.theme_media || {})) {
            if (!group.theme_mix[id]) this.setMixMedia(id, "auto");
          }
          this.mark(group);
          editor.mixHint = info.limited ? "Some genres have few titles in your local library. We left room for other picks." :
            "Suggested from your synced preferences or quiz answers. Adjust any count before saving.";
        } else {
          editor.mixHint = info.limited ? "Your preferred genres have few local matches. You can still choose them below." :
            "No matching preferences yet. Choose genres below, sync a tracker or take the optional quiz.";
          return this.loadMix(false, "suggest");
        }
      }
      const counts = group.theme_mix;
      const used = Object.values(counts).reduce((a, b) => a + b, 0);
      const free = group.rows.filter(r => info.available.includes(r.id));
      const total = free.length, other = group.rows.length - total;
      const movies = free.filter(r => r.type === "movie").length;
      const names = this.options.genres;
      const included = names.filter(g => counts[g.id]);
      const eligible = names.filter(g => !counts[g.id] && info.allowed.includes(g.id) && free.some(r => g.media.includes(r.type)));
      const originals = this.draft.groups.find(g => g.id === group.id)?.rows || [];
      const newSlots = free.filter(r => !originals.some(old => old.id === r.id));
      const formats = group.settings.media.length > 1 && newSlots.length ? '<label class="mix-formats">Movies in new shelves' +
        '<select data-mix-formats data-mix-focus="formats">' +
        Array.from({length: newSlots.length + 1}, (_, i) => '<option value="' + i + '"' +
          selected(newSlots.filter(r => r.type === "movie").length, i) + '>' + i + ' movie ' +
          (i === 1 ? "shelf" : "shelves") + ' · ' + (newSlots.length - i) + ' series ' +
          (newSlots.length - i === 1 ? "shelf" : "shelves") + '</option>').join("") + '</select></label>' : "";
      const status = info.error ? '<p role="alert">' + h(info.error) + '</p>' : "";
      const step = (genre, more) => '<button type="button" data-builder="mix-step" data-key="' + genre.id +
        '" data-delta="' + (more ? 1 : -1) + '" data-mix-focus="' + genre.id + (more ? '-up' : '-down') +
        '" aria-label="' + (more ? 'Add one ' : 'Remove one ') + h(genre.name) + ' shelf"' +
        (more && used >= total ? ' disabled' : '') + '>' + icon(more ? "plus" : "minus", 15) + '</button>';
      const rows = included.map(genre => {
        const kinds = free.filter(r => info.plan?.[r.id] === genre.id).map(r => r.type);
        const kindsText = [...new Set(kinds)].map(k => kinds.filter(t => t === k).length + " " +
          (k === "movie" ? kinds.filter(t => t === k).length === 1 ? "movie" : "movies" : "series")).join(" · ");
        const mixed = group.settings.media.length > 1;
        const media = mixed && genre.media.length > 1 ? segmentedChoices(
          {auto: "Auto", movie: "Movies", series: "Series"}, group.theme_media?.[genre.id] || "auto",
          "mix-media-" + genre.id, 'data-mix-media="' + genre.id + '" data-mix-focus="' + genre.id + '-media"',
          "Media for " + genre.name) : "";
        const detail = mixed && genre.media.length === 1 ?
          (genre.media[0] === "movie" ? "Movies only" : "Series only") : kindsText;
        return '<div class="mix-row"><div><strong>' + h(genre.name) + '</strong>' +
          (detail ? '<small>' + detail + '</small>' : "") + '</div>' + media + '<div class="mix-stepper">' +
          step(genre, false) + '<span>' + counts[genre.id] + '</span>' + step(genre, true) + '</div></div>';
      }).join("");
      const disabled = !eligible.length || used >= total;
      const hint = editor.mixHint || "Suggestions use your synced preferences and any quiz answers that guide themes.";
      const genres = '<label>Choose a genre<select data-mix-add data-mix-focus="add"' + (disabled ? " disabled" : "") +
        '><option value="">' + (used >= total ? "All shelves assigned" : "Add a genre…") + '</option>' +
        eligible.map(g => '<option value="' + g.id + '">' + h(g.name) + (g.media.length === 1 ?
          g.media[0] === "movie" ? " · movies only" : " · series only" : "") + '</option>').join("") + '</select></label>';
      const limited = free.some(r => r.type === "series" && info.plan?.[r.id] === 37);
      body.innerHTML = '<div class="mix-grid"><div><div class="mix-count" role="status" aria-atomic="true">' +
        used + ' of ' + total + ' automatic shelves assigned</div><p>' + movies + ' movie ' + (movies === 1 ? 'shelf' : 'shelves') +
        ' · ' + (total - movies) + ' series ' + (total - movies === 1 ? 'shelf' : 'shelves') +
        (other ? ' · ' + other + ' with separate settings' : '') + '</p>' +
        '<p>Change the shelf count in ' + (editor.panel === "guided" ? "the group details" : "Overview") +
        '. Filters and rotation still apply.</p>' + formats +
        (total ? '<button type="button" class="btn secondary" data-builder="mix-suggest" data-mix-focus="suggest">' +
          icon("spark", 16) + 'Suggest from Taste Profile</button><p>' + h(hint) + '</p>' : "") + '</div><div>' +
        (total ? genres : '<p>Add an automatic shelf to start assigning genres. Shelves with their own subjects stay separate.</p>') +
        rows + '<div class="mix-row mix-surprise"><div><strong>Surprise me</strong>' +
        '<small>Curata chooses the remaining themes.</small></div><strong>' + Math.max(0, total - used) + '</strong></div>' +
        status + (limited ? '<p>Western series can be hard to fill. Add a movie shelf or free one up.</p>' : "") +
        '</div></div>';
      editor.newMixIds = newSlots.map(r => r.id);
      const summary = app.querySelector(".studio-guided [data-creation-summary]");
      if (summary) summary.innerHTML = this.creationSummary(group, null);
      if (focus) (body.querySelector('[data-mix-focus="' + focus + '"]:checked') ||
        body.querySelector('[data-mix-focus="' + focus + '"]:enabled') ||
        body.querySelector("[data-mix-add]:enabled, [data-builder=mix-step]:enabled, [data-builder=mix-suggest]"))?.focus({preventScroll: true});
    } catch (error) {
      if (current()) body.innerHTML = '<p role="alert">' + h(error.message) + '</p>';
    } finally {
      if (editor.mixRequest === requestId) body.removeAttribute("aria-busy");
    }
  }

  setMixMedia(id, value) {
    const group = this.editor.group;
    if (value !== "auto") (group.theme_media ||= {})[id] = value;
    else if (group.theme_media) {
      delete group.theme_media[id];
      if (!Object.keys(group.theme_media).length) delete group.theme_media;
    }
  }

  changeMix(id, delta) {
    const group = this.editor.group, mix = group.theme_mix;
    if (!mix || !this.options.genres.some(g => String(g.id) === id)) return;
    const value = (mix[id] || 0) + delta;
    if (value > 0) mix[id] = value;
    else {
      delete mix[id];
      this.setMixMedia(id, "auto");
    }
    this.editor.mixHint = "";
    this.mark(group);
    this.loadMix(false, value > 0 ? id + (delta > 0 ? "-up" : "-down") : "add");
  }

  keptThemeControls(row) {
    const restore = row.kept_theme.return_to === this.group.id && this.group.theme_mix;
    return '<div class="saved-theme"><strong>' + h(row.theme) + '</strong><p>Curata looks for fresh matches each time this shelf refreshes. ' +
      'The shelf may have fewer titles when matches run low.</p>' +
      (restore && !this.editor.keptNotice ? '<p>Release this theme to put its genre back in your automatic mix.</p>' : "") +
      actionButton("Release theme", "release-theme", {kind: "secondary"}) + '</div>';
  }

  keepTheme(group, id) {
    const card = this.preview.draft?.groups.find(g => g.id === group.id)?.rows.find(r => r.id === id);
    const row = group.rows.find(r => r.id === id);
    if (!row || !card?.keep_theme || this.dirty || busy(this.job) || this.previewRevision !== this.revision) return;
    this.openEditor(group, row);
    const working = this.row;
    working.kept_theme = {...card.keep_theme, previous: working.mode};
    working.mode = "fixed";
    working.theme = card.name;
    const mix = this.group.theme_mix, genre = String(card.mix_genre);
    if (mix?.[genre]) {
      if (this.group.theme_media?.[genre]) working.kept_theme.return_media = this.group.theme_media[genre];
      if (--mix[genre] === 0) {
        delete mix[genre];
        this.setMixMedia(genre, "auto");
      }
      working.kept_theme.return_to = group.id;
      this.editor.keptNotice = "This shelf will take one " + this.options.genres.find(g => g.id === card.mix_genre).name +
        " slot out of your automatic mix.";
    }
    this.mark();
    this.renderEditor({focus: true});
  }

  releaseTheme() {
    const row = this.row;
    const mix = this.group.theme_mix, genre = row.kept_theme.genre;
    if (row.kept_theme.return_to === this.group.id && mix) {
      if (!mix[genre] && row.kept_theme.return_media && this.group.settings.media.length > 1) {
        this.setMixMedia(genre, row.kept_theme.return_media);
      }
      mix[genre] = (mix[genre] || 0) + 1;
    }
    row.mode = row.kept_theme.previous;
    delete row.kept_theme;
    row.theme = "";
    delete this.editor.keptNotice;
    this.mark();
    this.renderEditor({focus: true});
  }

  groupFormat(group) {
    const available = {"movie,series": "Movies & series", movie: "Movies", series: "Series"};
    return namedField("Group name", '<input data-group-name maxlength="100" value="' + h(group.name) + '">') +
      '<div class="field-pair">' + namedField("Number of shelves", '<input type="number" min="0" max="16" data-row-count value="' + group.rows.length + '">') +
      namedField("Allowed media", '<select data-media>' + options(available, [...group.settings.media].sort().join(",")) + '</select>') + '</div>';
  }

  advancedLayout(categories) {
    const editor = this.editor;
    const active = editor.category !== "ai" && categories[editor.category] ? editor.category : "setup";
    const [title, , details, example] = categories[active];
    const isAI = (key) => key === "editorial";
    const short = {setup: "Overview", discovery: "Discovery", rotation: "Rotation", ai: "Instructions"};
    const navigation = '<nav class="visual-nav advanced-tabs" aria-label="Advanced categories">' + Object.entries(categories).map(([key, [label, glyph]]) =>
      navChoice(short[key] || label, "advanced-category", key, active, glyph, "", isAI(key),
        key === "ai" ? 'disabled aria-label="' + h(label + " (locked)") + '"' : "")).join("") + '</nav>';
    const menu = '<label class="editor-category-label" for="editor-category">Settings section</label>' +
      '<select id="editor-category" class="advanced-category-select" aria-label="Advanced category">' +
      Object.entries(categories).map(([key, [label]]) => '<option value="' + key + '"' + selected(active, key) +
        (key === "ai" ? " disabled" : "") + '>' + h((short[key] || label) + (key === "ai" ? " (locked)" : "")) + '</option>').join("") + '</select>';
    const heading = '<h3 class="visual-section-title' + cls(isAI(active), "ai-accent") +
      '" id="advanced-category-title">' + h(title) + '</h3>';
    const context = this.row && ["filters", "availability", "rotation"].includes(active) ?
      this.shelfSectionContext(this.group, this.row, active) : "";
    return '<div class="advanced-layout" data-category="' + active + '"><div class="advanced-nav">' + navigation + menu +
      '</div><div class="advanced-content" role="region" ' +
      'aria-labelledby="advanced-category-title" tabindex="0"><div class="advanced-panel' + cls(example, "visual-with-context") +
      '"><div class="visual-main">' + heading + context + details + '</div>' + (example ? '<aside class="visual-context">' + example + '</aside>' : '') +
      '</div></div></div>';
  }

  // These are the actual titles from the last available preview or manual picks.
  // Never infer titles from the shelf name or start a preview while typing.
  editorShelfName(group, row, previous) {
    return row.name || row.theme || row.subject?.name || previous?.name || this.discoveryShelfName(group, row);
  }

  editorShelfPreview(group, only = null) {
    const snapshot = this.editor.preview?.draft || this.preview.draft;
    const previous = snapshot?.groups?.find(item => item.id === group.id);
    const rows = only ? [only] : group.rows;
    const picker = this.profile.evaluation === "synthetic" && !this.profile.evaluation_artwork;
    const artwork = item => {
      const typeArt = document.documentElement.dataset.art === "type" && (picker || !item.poster ||
        item.poster.startsWith("/assets/posters/") || item.poster.includes(".metahub.space/"));
      const image = typeArt ? sampleCover("", item.name, 92, 138) : item.poster ?
        '<img loading="lazy" alt="" referrerpolicy="no-referrer" src="' + h(item.poster) + '">' : "";
      return '<figure><div class="poster-image">' + image + '<span class="poster-placeholder" aria-hidden="true">' +
        icon(item.type === "series" ? "tv" : "film", 18) + '</span></div><figcaption>' + h(item.name) + '</figcaption></figure>';
    };
    let hasPreview = false;
    const shelf = row => {
      const old = previous?.rows.find(item => item.id === row.id && item.type === row.type);
      const handpicked = ["manual", "pinned"].includes(row.mode);
      const items = handpicked ? row.items : old?.items || [];
      if (items.length && !handpicked) hasPreview = true;
      const name = this.editorShelfName(group, row, old);
      const target = this.shelfSettingValue(group, row, "target");
      const mode = row.mode === "inherit" ? group.settings.behavior : this.shelfMode(row);
      const kind = {dynamic: "Dynamic", fixed: "Fixed theme", keep: "Static", pinned: "Pinned", manual: "Manual"}[mode] ||
        labels.modes[mode] || "Automatic";
      const edit = !only && this.draft.groups.find(g => g.id === group.id)?.rows.some(r => r.id === row.id) ?
        actionButton("Edit", "editor-shelf", {kind: "text-link", extra: 'data-row="' + h(row.id) +
          '" aria-label="Edit ' + h(name) + '"'}) : "";
      return '<div class="editor-shelf"><div><h5>' + h(name) + '</h5>' + edit + '</div><p>' +
        icon(row.type === "movie" ? "film" : "tv", 14) + h(labels.types[row.type]) + ' · ' + h(kind) + ' · ' +
        (items.length || handpicked ? titleCount(items.length) : "Target " + h(target)) + '</p>' +
        (items.length ? '<div class="editor-posters' + cls(!only, "group-posters") + '">' +
          items.slice(0, 6).map(artwork).join("") + '</div>' : "") + '</div>';
    };
    const content = rows.slice(0, 2).map(shelf).join("") +
      (rows.length > 2 ? actionButton("Show all " + rows.length + " shelves", "advanced-category",
        {kind: "text-link editor-all-shelves", extra: 'data-key="overrides"'}) : "");
    const empty = !rows.length ? "Increase the number of shelves to get started." :
      rows.every(row => ["manual", "pinned"].includes(row.mode)) ? "" :
      hasPreview ? "" : this.editor.adding ? "Review the settings to generate a preview before adding to your draft." :
        "Choose Preview to see titles for these settings.";
    return shelfCard(only ? "Shelf preview" : "Shelves in this group",
      content + (empty ? '<p class="editor-empty">' + icon("info", 15) + h(empty) + '</p>' : ""),
      only ? "eye" : "layer", hasPreview ? "Last preview" : "");
  }

  groupSettings(group) {
    const config = group.settings;
    const field = (key) => this.configField(key, config[key], "group");
    const section = (keys) => '<div class="studio-fields">' + keys.map(field).join("") + '</div>';
    const experimental = this.profile?.experimental_editorial;
    const guidance = namedField("Group instructions", '<textarea data-ai-group-instruction rows="3" maxlength="1200">' +
      h(config.instruction) + '</textarea>', 'Applies to shelves using AI guidance unless they override it.');
    const format = this.groupFormat(group) + '<div class="field-pair editor-frequency">' +
      '<div>' + this.frequencyControl(group, false, true) + '</div>' + field("target") + '</div>' +
      field("intent") + this.interestControls(group);
    const defaults = '<p class="muted">Shelves use these settings unless you customize them individually.</p>' +
      (group.theme_mix ? summaryLink("layer", "Shelf mix", "Custom · " + Object.values(group.theme_mix).reduce((n, c) => n + c, 0) + " assigned", "discovery") : "") +
      summaryLink("spark", "Discovery", shortLabels.source[config.source] || "Standard Discovery", "discovery") +
      summaryLink("sliders", "Title popularity", rankingValue("title_popularity", config.title_popularity ?? 50), "discovery") +
      summaryLink("clock", "Rotation", config.policy === "static" ? "Static" : behaviors[config.behavior || "dynamic"], "rotation");
    return this.advancedLayout({
      setup: ["Group setup", "layout", shelfCardColumns(
        shelfCard("Group setup", format, "layout") + shelfCard("Shared defaults", defaults, "sliders"),
        this.editorShelfPreview(group))],
      discovery: ["Discovery & personalization", "spark", this.discoverySettings(group, null)],
      rotation: this.advancedRotation(group),
      filters: this.advancedFilters(group),
      availability: this.advancedAvailability(group),
      overrides: ["Shelf overrides", "layer", this.groupOverrides(group)],
      ai: ["Group instructions", "lock"],
      ...(experimental ? {editorial: ["AI Discovery", "spark", guidance + section(["supplement_with_standard", "ai_minimum"])]} : {}),
    });
  }

  groupDefaultsCard(group, editable = true) {
    const config = group.settings;
    const fact = editable ? summaryLink : (glyph, label, value) =>
      '<div class="editor-summary">' + icon(glyph, 16) + '<div><strong>' + h(label) + '</strong><small>' +
      h(value) + '</small></div></div>';
    return shelfCard(group.standalone ? "Defaults" : "Group defaults",
      fact("layer", "Titles per shelf", titleCount(config.target), "setup") +
      fact("spark", "Personalization", shortLabels.source[config.source] || "Standard Discovery", "discovery") +
      fact("sliders", "Title popularity", rankingValue("title_popularity", config.title_popularity ?? 50), "discovery") +
      fact("clock", "Schedule", policyText(config.policy, config.hours), "rotation"), "sliders");
  }

  groupOverrides(group) {
    const saved = this.draft.groups.find(item => item.id === group.id);
    const snapshot = this.editor.preview?.draft || this.preview.draft;
    const previous = snapshot?.groups?.find(item => item.id === group.id);
    const shelves = group.rows.map(row => {
      const name = this.editorShelfName(group, row, previous?.rows.find(item => item.id === row.id && item.type === row.type));
      const keys = this.visibleOverrideKeys(row);
      const mode = this.shelfMode(row);
      const status = [];
      if (mode !== "inherit") status.push(labels.modes[mode] || "Custom behavior");
      if (keys.includes("target")) status.push("Custom size · " + titleCount(row.overrides.target));
      const count = keys.filter(key => key !== "target").length;
      if (count) status.push(count + (count === 1 ? " custom setting" : " custom settings"));
      const edit = saved?.rows.some(item => item.id === row.id) ? actionButton("Edit shelf", "editor-shelf", {
        kind: "text-link", extra: 'data-row="' + h(row.id) + '" aria-label="Edit shelf ' + h(name) + '"',
      }) : "";
      return '<div class="editor-summary">' + icon(row.type === "movie" ? "film" : "tv", 16) +
        '<div><strong>' + h(name) + '</strong><small>' + h(status.join(" · ") || "Uses group defaults") + '</small></div>' + edit + '</div>';
    }).join("");
    return shelfCardColumns(shelfCard("Shelf overrides",
      '<p class="muted">' + (shelves ? "Overrides apply only to the shelf where you set them." : "This group has no shelves yet.") +
      '</p>' + shelves, "layer"), this.groupDefaultsCard(group));
  }

  discoveryShelfName(group, row) {
    return row.name || row.subject?.name || row.theme || (this.creationRotation(group, row) === "new_themes" ?
      "Automatic shelf " + (group.rows.indexOf(row) + 1) : this.recipeName(row.recipe));
  }

  visibleOverrideKeys(row) {
    const keys = Object.keys(row.overrides);
    return this.profile?.experimental_editorial || !aiSoon(this.profile, "discovery") ? keys :
      keys.filter(key => !["ai_editorial", "supplement_with_standard", "ai_minimum"].includes(key));
  }

  sectionOverrides(row, section) {
    const index = ["discovery", "rotation", "filters", "availability"].indexOf(section);
    if (index < 0) return [];
    return this.visibleOverrideKeys(row).filter(key =>
      buckets[index][1].includes(key) || (section === "rotation" && key === "minimum"));
  }

  shelfSectionContext(group, row, section, note = "") {
    if (group.standalone && !note) return "";
    const custom = this.sectionOverrides(row, section).length;
    const text = custom ? "Customized for this shelf." :
      note || "Using defaults from " + group.name + ". Changes here apply only to this shelf.";
    const reset = custom ? actionButton(group.standalone ? "Use defaults" : "Use group defaults", "reset-section", {
      kind: "text-link", glyph: "refresh", extra: 'data-key="' + section + '"',
    }) : "";
    return '<div class="editor-inheritance"><p class="discovery-intro">' + h(text) + '</p>' + reset + '</div>';
  }

  // 0.13.1: Advanced › Discovery and personalization. A group edits its defaults directly. A shelf shows every
  // effective value with the same widget and where it comes from; changing a value creates a shelf override and
  // "Reset to group" removes it. Rendering, switching categories, previewing and saving never create an override.
  discoverySettings(group, row) {
    const shelf = Boolean(row);
    const scope = shelf ? "row" : "group";
    const inherited = (key) => group.settings[key] ?? this.options.defaults[key];
    const own = (key) => shelf && key in row.overrides;
    const value = (key) => own(key) ? row.overrides[key] : inherited(key);
    const head = (key, inheritedLabel) => '<div class="setting-head"><span class="field-label" id="setting-' + key + '">' +
      h(discoveryLabels[key] || fields[key].label) + '</span>' + shelfSettingOrigin(group, row, key, inheritedLabel) + '</div>';
    const attrs = (key, label = "setting-" + key) => 'data-config="' + key + '" data-scope="' + scope + '" aria-labelledby="' + label + '"';
    const aiState = aiFeature(this.profile, "discovery");
    const select = (key) => {
      const label = (id) => shortLabels[key]?.[id] || fields[key].options[id];
      const lockedAI = key === "engine" && aiState === "coming_soon";
      const defaultValue = lockedAI && inherited(key) === "ai" ? "standard" : inherited(key);
      const current = !shelf || own(key) ? value(key) : defaultValue;
      const suffix = (id) => key === "engine" && id === "ai" ? {coming_soon: " (coming soon)", not_connected: " (not connected)",
        disabled: " (disabled)"}[aiState] || "" : "";
      const choices = Object.keys(fields[key].options).map((id) => '<option value="' + h(id) + '"' +
        selected(current, id) + (lockedAI && id === "ai" ? " disabled" : "") + '>' +
        h(lockedAI && id === "ai" && current === "ai" && (!shelf || own(key)) ? "Standard Discovery · Saved AI paused" :
          label(id) + suffix(id) + (shelf && id === defaultValue ? " (Default)" : "")) + '</option>').join("");
      return '<div class="discovery-setting">' + head(key) + '<div class="discovery-select">' + icon(discoveryIcons[key], 17) +
        '<select ' + attrs(key) + (shelf ? settingDefault(defaultValue) : "") + '>' + choices + '</select></div></div>';
    };
    const switchControl = (key, label, description) => {
      const on = Boolean(value(key));
      return '<label class="setting-switch"><input type="checkbox" role="switch" ' + attrs(key, label) +
        (description ? ' aria-describedby="' + description + '"' : "") + (on ? " checked" : "") + '>' + switchState() + '</label>';
    };
    const inheritedLabel = group.standalone ? "Default" : "Group default";
    const toggle = (key) => {
      const note = switchNotes[key];
      return '<div class="discovery-setting switch-setting">' + icon(discoveryIcons[key], 16) + '<div>' + head(key, inheritedLabel) +
        (note ? '<small class="setting-note" id="' + key + '-note">' + h(note) + '</small>' : "") + '</div>' +
        switchControl(key, undefined, note ? key + '-note' : "") + '</div>';
    };
    const mediaNotes = {
      personalized: "Follow your viewing interests without filtering by country.",
      balanced: "Spread broad shelves across more kinds of media.",
      western: "Give Western titles more weight without filtering by country.",
    };
    const segmented = (key) => '<div class="discovery-setting">' + head(key) +
      segmentedChoices(fields[key].options, value(key), key + "-" + scope,
        'data-config="' + key + '" data-scope="' + scope + '"',
        fields[key].label, shelf ? inherited(key) : undefined) +
      '<p class="setting-note media-note">' + h(mediaNotes[value(key)] || mediaNotes.personalized) + '</p></div>';
    const widget = (key) => fields[key].type === "range" ? rankingRange(group, row, key) : key === "media_balance" ? segmented(key) :
      fields[key].type === "boolean" ? toggle(key) : select(key);
    const card = ([id, title, keys]) => '<section class="discovery-card" aria-labelledby="card-' + id + '">' +
      '<header><h4 id="card-' + id + '">' + icon({direction: "spark", media: "film", history: "clock"}[id], 18) +
      h(title) + '</h4></header>' + keys.map(widget).join("") + '</section>';
    const [direction, media, history] = discoveryCards;
    const count = group.rows.length;
    const intro = shelf ? (group.standalone ? "Uses default settings" : "Uses " + group.name + " defaults") + " unless customized for this shelf." :
      "Default recommendation settings for " + (count ? (count === 1 ? "the shelf" : "all " + count + " shelves") + " in " + group.name + "." : "shelves added to " + group.name + ".");
    return (shelf ? this.shelfSectionContext(group, row, "discovery", intro) : '<p class="discovery-intro">' + h(intro) + '</p>') +
      (shelf ? "" : this.mixPanel(group)) +
      '<div class="discovery-cards"><div class="discovery-column">' +
      card(direction) + card(media) + '</div><div class="discovery-column">' + card(history) +
      this.experimentalCard(group, row, switchControl, value, own, (key) => shelfSettingReset(group, key)) + '</div></div>';
  }

  experimentalCard(group, row, switchControl, value, own, reset) {
    if (!this.profile?.experimental_editorial) {
      return '<section class="discovery-card ai-card ai-unavailable" aria-labelledby="card-ai"><header class="ai-card-heading">' +
        '<h4 id="card-ai">' + icon("lock", 17) + ' Experimental AI Discovery</h4>' +
        '<label class="setting-switch locked-switch"><input type="checkbox" role="switch" aria-labelledby="card-ai" disabled>' +
        aiBadge("coming_soon") + '</label></header></section>';
    }
    const on = Boolean(value("ai_editorial"));
    const options = {...group.settings, ...row?.overrides};
    const blocked = row && on ? experimentalExclusion(group, row, options, this.options.curated_rotations) : "";
    const origin = !row ? "" : own("ai_editorial") ? " · Set for this shelf" : " · Inherited from " + (group.standalone ? "the default" : group.name);
    const state = !row ? (on ? "On · Eligible automatic shelves in this group can be curated in an Experimental AI preview." :
      "Off · Shelves in this group use Standard Discovery.") : (on ? "On" : "Off") + origin + (on && !blocked ?
        " · This shelf can be curated in an Experimental AI preview." : on ? "" : " · This shelf uses Standard Discovery.");
    const ready = this.profile.experimental_ai?.ready;
    return '<section class="discovery-card ai-card discovery-setting" aria-labelledby="card-ai"><header><div class="ai-card-heading">' +
      '<h4 id="card-ai" class="ai-accent">' + icon("spark", 15) + ' Experimental AI Discovery</h4>' +
      switchControl("ai_editorial", "card-ai", "experimental-ai-note") + '</div></header>' +
      '<div class="setting-head"><p class="ai-state" id="experimental-ai-note" data-ai-state="' +
      (on ? (blocked ? "blocked" : "on") : "off") + '">' + h(state) + '</p>' + (own("ai_editorial") ? reset("ai_editorial") : "") + '</div>' +
      '<p class="setting-note">Private preview only · One eligible shelf per homepage</p>' +
      (blocked ? '<p class="setting-warning">' + icon("info", 14) + h(" This shelf can’t use it: " + blocked) + '</p>' : "") +
      (on && !ready ? '<p class="setting-warning">' + icon("info", 14) + ' Before it can run, choose Experimental AI Discovery in ' +
        'Integrations › OpenRouter and save a key and monthly budget.</p>' : "") +
      '<p class="setting-note">Manage guidance, Standard supplements and minimum titles.</p>' +
      '<button type="button" class="btn text-link" data-builder="advanced-category" data-key="editorial">Open AI Discovery settings ' +
      icon("arrow", 14) + '</button></section>';
  }

  configField(key, value, scope, presentation = {}) {
    const field = fields[key];
    if (key === "region" || presentation.labelId && searchableFilters[key]) {
      return this.searchPicker(key, value, scope, presentation.labelId);
    }
    if (field.type === "picker") return this.fieldPicker(key, field, value, scope, presentation.labelId);
    if (key === "engine") {
      const state = aiFeature(this.profile, "discovery");
      const label = {coming_soon: " (coming soon)", not_connected: " (not connected)", disabled: " (disabled)"}[state] || "";
      return namedField(field.label, '<select data-config="engine" data-scope="' + scope + '">' +
        Object.entries(field.options).map(([option, text]) => '<option value="' + option + '"' + selected(value, option) +
          (option === "ai" && state === "coming_soon" ? " disabled" : "") + '>' + h(text) +
          (option === "ai" ? label : "") + '</option>').join("") + '</select>');
    }
    if (key === "exclude_genres") {
      const media = scope === "row" ? [this.row.type] : this.group.settings.media;
      const genres = this.options.genres.map((genre) => {
        const applicable = media.filter((kind) => genre.media.includes(kind));
        const qualifier = !applicable.length ? " (unavailable for this media)" : applicable.length < media.length ?
          (applicable[0] === "movie" ? " (movies only)" : " (series only)") : "";
        return {...genre, name: genre.name + qualifier, unavailable: !applicable.length,
          shortName: genre.name, only: applicable.length < media.length && applicable[0]};
      });
      return inputControl(key, field, value, {genres, genre_limit: this.options.genre_limit}, scope, presentation);
    }
    return inputControl(key, field, value, this.options, scope, presentation);
  }

  inheritedSetting(group, key) {
    return group.settings[key] ?? this.options.defaults[key];
  }

  shelfSettingValue(group, row, key) {
    return key in row.overrides ? row.overrides[key] : this.inheritedSetting(group, key);
  }

  writeShelfSetting(group, row, key, value, inherited = this.inheritedSetting(group, key)) {
    let same = value === inherited;
    if (Array.isArray(value) && Array.isArray(inherited) && value.length === inherited.length) {
      if (key === "fixed_interests") same = value.every((id, index) => id === inherited[index]);
      else {
        // Filters compare membership. The order of recurring interests can affect selection.
        const parentIds = new Set(inherited.map(item => item.id ?? item));
        const choices = new Set(value.map(item => item.id ?? item));
        same = choices.size === parentIds.size && [...choices].every(id => parentIds.has(id));
      }
    }
    if (same) delete row.overrides[key];
    else row.overrides[key] = value;
  }

  detailField(group, row, key) {
    const labelId = "advanced-setting-" + key;
    const field = fields[key];
    const inherited = row ? this.inheritedSetting(group, key) : undefined;
    const value = row ? this.shelfSettingValue(group, row, key) : group.settings[key];
    const mediaKey = key === "exclude_genres" && !row && group.settings.media.length > 1 ?
      '<small class="editor-genre-key">' + icon("film", 13) + ' Movies only ' + icon("tv", 13) + ' Series only</small>' : "";
    const display = {genres: "Allow", exclude_genres: "Exclude", year_from: "From year", year_to: "Through year",
      providers: "Include titles on", repetition: "Previous rotations to consider",
      runtime_min: "Minimum length (min)", runtime_max: "Maximum length (min)"}[key] || field.label;
    const label = field.type === "picker" && !searchableFilters[key] ? '<span class="field-label" id="' + labelId + '">' + h(display) + '</span>' :
      '<label class="field-label" id="' + labelId + '" for="' + (searchableFilters[key] ? key + "-search" : labelId + "-control") +
      '">' + h(display) + '</label>';
    return '<div class="advanced-setting' + cls(field.type === "boolean", "advanced-setting-switch") + '" data-setting="' + key + '">' +
      '<div class="setting-head">' + label + mediaKey +
      shelfSettingOrigin(group, row, key, field.options ? "" : group.standalone ? "Default" : "Group default") + '</div>' +
      this.configField(key, value, row ? "row" : "group", {labelId, defaultValue: inherited}) + '</div>';
  }

  settingsGrid(group, row, keys) {
    return '<div class="studio-fields advanced-settings-grid">' + keys.map(key => this.detailField(group, row, key)).join("") + '</div>';
  }

  advancedRotation(group, row, shelfBehavior) {
    const groupBehavior = group.settings.behavior || "dynamic";
    const behavior = row ? namedField("Shelf behavior", shelfBehavior, this.rotationExplanation(this.creationRotation(group, row)).summary) :
      namedField("What changes on rotation?", '<select data-config="behavior" data-scope="group">' +
        options(behaviors, groupBehavior) + '</select>',
        this.rotationExplanation({keep: "none", fixed: "fixed_themes", dynamic: "new_themes"}[groupBehavior]).summary);
    let frequency = row ? this.shelfFrequency(group, row) : this.frequencyControl(group);
    if (!frequency) {
      const destination = this.draft.groups.find(item => item.id === this.editor.destination) || group;
      frequency = '<p class="muted">' + h(destination.name) + ' refreshes on its group schedule.</p>' +
        '<div class="editor-empty">' + icon("clock", 16) + h(policyText(destination.settings.policy, destination.settings.hours)) + '</div>';
    }
    const schedule = shelfCard("Schedule", frequency + behavior +
      this.settingsGrid(group, row, row?.kept_theme ? ["variation"] : ["variation", "rotate_names"]) +
      this.detailField(group, row, "minimum"), "clock");
    const themes = shelfCard("Theme variety",
      '<p class="muted">Choose how far back Curata looks for repeats and which interests to revisit.</p>' +
      this.detailField(group, row, "repetition") + (row?.kept_theme ? this.keptThemeControls(row) : group.theme_mix && !row && !group.settings.fixed_interests.length ?
        '<p class="muted">Your custom shelf mix sets genre counts. Switch to Automatic in Discovery to use recurring interests instead.</p>' :
        this.detailField(group, row, "fixed_interests")), "refresh");
    return ["Rotation behavior", "clock", shelfCardColumns(schedule, themes +
      '<aside class="visual-context">' + this.rotationIllustration(group, row) + '</aside>')];
  }

  advancedFilters(group, row) {
    const field = key => this.detailField(group, row, key);
    const genres = shelfCard("Genres", '<p class="muted">Leave all genres unselected to include any genre.</p>' +
      field("genres") + field("exclude_genres"), "layer");
    const topics = row?.kept_theme ? shelfCard("Topics",
      '<p class="muted">Release this theme to choose your own keywords.</p>' + this.keptThemeControls(row), "search") :
      shelfCard("Topics", field("keywords"), "search");
    const ranges = shelfCard("Release, rating & length", this.settingsGrid(group, row,
      ["year_from", "year_to", "rating", "rating_max", "runtime_min", "runtime_max"]) + this.ratingsExplanation(), "sliders");
    const origin = shelfCard("Language & origin", field("language") + field("country"), "menu");
    return ["Content filters", "sliders", shelfCardColumns(genres + topics, ranges + origin)];
  }

  advancedAvailability(group, row) {
    if (row?.kept_theme) return ["Availability", "tv", shelfCard("Availability",
      '<p class="muted">Curata cannot verify streaming services for a saved story. Release the theme to use streaming filters.</p>' +
      this.keptThemeControls(row), "tv")];
    const region = shelfCard("Where you watch", this.settingsGrid(group, row, ["region", "availability"]), "tv");
    const services = shelfCard("Streaming services", '<p class="muted">Leave this empty to include all services.</p>' +
      this.detailField(group, row, "providers"), "layer");
    return ["Availability", "tv", shelfCardColumns(region, services)];
  }

  shelfOverrides(group, row) {
    const parent = group.standalone ? "defaults" : group.name + " defaults";
    const keys = this.visibleOverrideKeys(row);
    if (!keys.length) return shelfCard("Custom settings", '<p class="muted">This shelf has no individual setting overrides.</p>', "layer");
    const categories = ["discovery", "rotation", "filters", "availability"];
    const items = keys.map((key) => {
      const category = key === "target" ? "setup" : key === "minimum" ? "rotation" :
        categories[buckets.findIndex(([, settings]) => settings.includes(key))];
      const label = h(discoveryLabels[key] || fields[key]?.label || key);
      const entry = category ? actionButton(label, "advanced-category", {kind: "text-link override-link",
        extra: 'data-key="' + category + '" data-setting-link="' + key + '"'}) : '<span>' + label + '</span>';
      const current = this.shelfOverrideValue(key, row.overrides[key]);
      const inherited = this.shelfOverrideValue(key, this.inheritedSetting(group, key));
      return '<li><div class="shelf-override-value">' + entry + (current ?
        '<small>' + h(current) + (current === inherited ? '' : (group.standalone ? ' · Default ' : ' · Group default ') + h(inherited)) + '</small>' : '') +
        '</div>' + shelfSettingOrigin(group, row, key) + '</li>';
    }).join("");
    return shelfCard("Custom settings", '<p class="muted">Review settings that differ from the ' + h(parent) +
      ' or were set explicitly. Open a setting to see it in context.</p><ul class="visual-overrides shelf-override-list">' + items + '</ul>' +
      actionButton("Reset all overrides", "reset-overrides", {kind: "secondary"}), "layer");
  }

  shelfOverrideValue(key, value) {
    const field = fields[key];
    if (!field || field.type === "textarea") return "";
    if (field.options) return field.options[value] || "Any";
    if (field.type === "boolean") return value ? "On" : "Off";
    if (key === "title_popularity" || key === "balance") return rankingValue(key, value);
    if (field.type === "picker" || field.type === "region") return this.visibleValue(key, value);
    if (field.type === "genres") return value.map((id) => this.options.genres.find((genre) => genre.id === id)?.name || id).join(", ") || "Any";
    if (value === null) return "Any";
    if (["runtime_min", "runtime_max"].includes(key)) return value + " min";
    return String(value);
  }

  shelfSize(group, row) {
    if (group.standalone) return this.detailField(group, row, "target");
    const custom = "target" in row.overrides;
    const choice = (text, action, selected) => '<button type="button" data-builder="' + action +
      '" data-key="target" aria-pressed="' + selected + '"' + (selected ? " disabled" : "") + '>' + h(text) + '</button>';
    return '<div class="advanced-setting editor-size" data-setting="target"><div class="setting-head">' +
      '<span class="field-label" id="editor-size-label">Titles per shelf</span><small class="editor-badge">' +
      (custom ? "Override" : "Group default") + '</small></div>' +
      '<div class="editor-tags" role="group" aria-labelledby="editor-size-label">' +
      choice("Use group · " + titleCount(this.inheritedSetting(group, "target")), "reset-setting", !custom) +
      choice("Custom size", "keep-setting", custom) + '</div>' +
      (custom ? '<label class="field-label" for="advanced-setting-target-control" id="advanced-setting-target">Custom title count</label>' +
        this.configField("target", row.overrides.target, "row", {labelId: "advanced-setting-target"}) : "") + '</div>';
  }

  rowSettings(group, row) {
    const manual = ["manual", "pinned"].includes(row.mode);
    const inherited = row.mode === "inherit" && !this.visibleOverrideKeys(row).length;
    const behavior = manual ? "Pinned · excluded from rotation" : inherited ? "Uses group defaults" : "Custom shelf settings";
    const used = this.options.recipes.filter((r) => r.types.includes(row.type));
    const recognized = Object.fromEntries(used.map((r) => [r.id, r.name]));
    const visibleMode = this.shelfMode(row);
    const parkedMode = visibleMode === "ai" && aiSoon(this.profile, "discovery");
    const choices = {...labels.modes};
    if (row.mode !== "manual") delete choices.manual;
    if (row.mode !== "rules") delete choices.rules;
    if (row.mode !== "ai" || visibleMode === "pool") delete choices.ai;
    if (group.standalone && row.mode !== "inherit") delete choices.inherit;
    const field = (key) => this.detailField(group, row, key);
    const pick = row.mode === "seed" ? "seed" : row.recipe === "studio" ? "company" : ["actor", "director"].includes(row.recipe) ? "person" : "";
    const behaviorChoices = parkedMode ? options(Object.fromEntries(Object.entries(choices).filter(([value]) => value !== "ai")), visibleMode) +
      '<option value="ai" selected disabled>AI-guided · Coming soon</option>' : options(choices, visibleMode);
    const behaviorControl = '<select data-mode' + (row.kept_theme ? " disabled" : "") + '>' + behaviorChoices + '</select>';
    const media = group.standalone ? Object.keys(labels.types) : group.settings.media;
    const mediaChoice = media.length > 1 && !row.kept_theme ? '<div class="field"><span class="field-label">Media type</span>' +
      segmentedChoices(Object.fromEntries(media.map(kind => [kind, labels.types[kind]])), row.type,
        "advanced-media", "data-advanced-media", "Media type") + '</div>' : this.shelfMediaField(group, row);
    const setup = namedField("Shelf name", '<input maxlength="100" placeholder="Use the generated name" data-row-name value="' +
      h(row.name) + '">') + mediaChoice +
      namedField("Shelf behavior", behaviorControl, parkedMode ?
        'This shelf uses Standard Discovery while AI is parked.' : modes[visibleMode]) +
      (group.standalone && !manual ? this.configField("intent", group.settings.intent, "group") + this.interestControls(group, row) : "") +
      (row.kept_theme ? this.keptThemeControls(row) + (this.editor.keptNotice ? '<p class="muted">' + h(this.editor.keptNotice) + '</p>' : "") :
        ["fixed", "rules", "guided", "tracker"].includes(visibleMode) ?
        namedField("Theme", '<select data-recipe>' + options(recognized, row.recipe) + '</select>') : "") +
      (!manual && pick ? namedField(row.mode === "seed" ? "Recommendation seed" : "Theme subject",
        actionButton(row.subject?.name || (row.mode === "seed" ? "Automatic · Choose a title" : "Choose a name"),
          "subject-pick", {kind: "secondary", extra: 'data-key="' + pick + '"'})) : "") +
      (visibleMode === "pool" ? this.themePoolControls(row, recognized) : "");
    const subject = this.subjectLabels(group, row).join(" · ") || (row.mode === "seed" ? "Watched titles" :
      row.recipe === "composed" ? "Automatic" : this.recipeName(row.recipe));
    const source = shortLabels.source[this.shelfSettingValue(group, row, "source")] || "Standard Discovery";
    const summary = summaryLink("layer", "Subject", subject, "subject") +
      summaryLink("spark", "Personalization", source, "discovery") +
      summaryLink("sliders", "Title popularity", rankingValue("title_popularity", this.shelfSettingValue(group, row, "title_popularity") ?? 50), "discovery");
    const categories = {setup: ["Shelf setup", "layout", shelfCardColumns(
      shelfCard("Shelf setup", setup + (manual ? "" : this.shelfSize(group, row)), "layout", behavior) +
        (manual ? shelfCard("Collection titles", this.manual(row), "film") : shelfCard("Discovery", summary, "spark")),
      this.editorShelfPreview(group, row) + shelfCard("Homepage placement", this.editorPlacement(group, row), "layer")
    )]};
    if (manual) return this.advancedLayout({
      ...categories,
      subject: ["Collection titles", "layer", shelfCardColumns(
        shelfCard("Collection order", this.manual(row), "layer"), this.editorShelfPreview(group, row))],
    });
    const from = this.shelfSettingValue(group, row, "year_from");
    const through = this.shelfSettingValue(group, row, "year_to");
    const language = this.shelfSettingValue(group, row, "language");
    const rules = summaryLink("clock", "Release year", from && through ? from + " – " + through :
      from ? "Since " + from : through ? "Through " + through : "Any year", "filters") +
      summaryLink("menu", "Original language", language ? this.visibleValue("language", language) : "Any language", "filters");
    const subjectFields = (pick ? namedField(row.mode === "seed" ? "Recommendation seed" : "Theme subject",
      actionButton(row.subject?.name || (row.mode === "seed" ? "Automatic · Choose a title" : "Choose a name"),
        "subject-pick", {kind: "secondary", extra: 'data-key="' + pick + '"' })) : "") +
      (visibleMode === "pool" ? this.themePoolControls(row, recognized) : this.shelfSubject(group, row));
    const experimental = this.profile?.experimental_editorial;
    const guidance = row.mode === "ai" && !aiSoon(this.profile, "discovery") ?
      namedField("AI instructions", '<textarea data-ai-instruction rows="3" maxlength="1200" placeholder="Guide this shelf’s themes">' +
        h(row.overrides.instruction ?? group.settings.instruction) + "</textarea>",
        "instruction" in row.overrides ? "This shelf has its own instructions." : "This shelf uses the group instructions.") +
      ("instruction" in row.overrides ? actionButton("Use group instructions", "reset-ai-instruction", {kind: "secondary"}) : "") :
      instructionModes.includes(row.mode) ? '<p class="muted">' + h(instructionHelp) + "</p>" + field("instruction") :
      '<p class="muted">This shelf keeps its configured theme. Instructions apply to shelves with automatic themes.</p>';
    return this.advancedLayout({
      ...categories,
      subject: ["Subject", "layer", shelfCardColumns(
        shelfCard(row.mode === "seed" ? "Because You Watched" : "Subject", subjectFields, "layer") +
          shelfCard("Content rules", rules, "sliders"), this.editorShelfPreview(group, row))],
      discovery: ["Discovery & personalization", "spark", this.discoverySettings(group, row)],
      rotation: this.advancedRotation(group, row, behaviorControl),
      filters: this.advancedFilters(group, row),
      availability: this.advancedAvailability(group, row),
      overrides: ["Shelf overrides", "layer", shelfCardColumns(this.shelfOverrides(group, row), this.groupDefaultsCard(group, false))],
      ai: ["Shelf instructions", "lock"],
      ...(experimental ? {editorial: ["AI Discovery", "spark", visibleMode === "pool" ?
        '<p class="muted">Shelves that rotate through a predefined theme pool stay Standard.</p>' :
        guidance + field("supplement_with_standard") + field("ai_minimum")]} : {}),
    });
  }

  shelfPool(row) {
    if (["pool", "guided", "ai"].includes(row.mode) && row.pool?.length) return row.pool;
    return row.mode === "dynamic" && this.options.curated_rotations.includes(row.recipe) ? [row.recipe] : [];
  }

  shelfMode(row) {
    if (this.shelfPool(row).length) return "pool";
    return row.mode === "auto" ? "dynamic" : row.mode;
  }

  themePoolControls(row, recipes = null) {
    const choices = recipes || Object.fromEntries(this.options.recipes.filter((recipe) => recipe.types.includes(row.type)).map((recipe) => [recipe.id, recipe.name]));
    const pool = this.shelfPool(row);
    return '<div class="field"><label class="field-label" for="shelf-pool-theme">Themes in rotation</label>' +
      '<select id="shelf-pool-theme" data-theme-pool><option value="">Add a theme…</option>' +
      options(Object.fromEntries(Object.entries(choices).filter(([id]) => !pool.includes(id))), "") + '</select>' +
      '<div class="genre-chips">' + pool.map((id) => actionButton((choices[id] || id) + " ×", "pool-remove",
        {kind: "small secondary", extra: 'data-key="' + id + '"'})).join("") + '</div>' +
      '<small>Curata chooses among these themes when the shelf refreshes. Some themes include variants, such as different decades.</small></div>';
  }

  manual(row) {
    const content = row.items.map((card, index) => '<li><span>' + h(card.name) + '</span><div class="title-order">' +
      (index ? iconButton("up", "Move " + card.name + " up", "title-up", 'data-index="' + index + '"') : "") +
      (index + 1 < row.items.length ? iconButton("down", "Move " + card.name + " down", "title-down", 'data-index="' + index + '"') : "") +
      iconButton("close", "Remove " + card.name, "remove-title", 'data-id="' + h(card.id) + '"') + '</div></li>').join("");
    const results = this.searchResults?.row === row.id ? '<div class="media-results">' +
      (this.searchResults.items.length ? this.searchResults.items.map((card, i) => '<div><span><strong>' + h(card.name) +
        '</strong> <small>' + h(card.year) + '</small></span>' + iconButton("plus", "Add " + card.name, "add-title",
          'data-index="' + i + '"') + "</div>").join("") : '<p class="muted">No matching titles.</p>') + '</div>' : "";
    return '<section class="manual-picker"><div class="manual-label"><strong>' + (row.mode === "pinned" ? "Pinned snapshot" : "Selected titles") +
      '</strong><span>' + row.items.length + '</span></div>' + (content ? '<ul>' + content + "</ul>" : "") +
      (row.mode === "pinned" && !row.items.length ? actionButton("Pin preview snapshot", "pin-preview", {kind: "secondary", glyph: "pin"}) : "") +
      '<form id="title-search"><label class="sr-only" for="find-title">Find a title</label><input id="find-title" minlength="2" maxlength="100" required placeholder="Find a title…">' +
      '<button class="icon-button" type="submit" aria-label="Search">' + icon("search", 17) + '</button></form>' + results + "</section>";
  }

  bindPosterErrors() {
    for (const item of app.querySelectorAll(".poster-image img")) {
      const fallback = () => { item.hidden = true; };
      item.addEventListener("error", fallback, {once: true});
      if (item.complete && !item.naturalWidth) fallback();
    }
  }

  mark(group = this.group) {
    if (this.editor) {
      const editor = this.editor;
      editor.dirty = true;
      editor.version++;
      editor.preview = null;
      editor.previewId = null;
      editor.pending = false;
      editor.error = "";
      this.cancelEditorJob();
      return;
    }
    this.edits += 1;
    this.dirty = true;
    this.updateSaveMark();
    this.updatePublicationUI();
  }

  select(group, row) {
    this.selected = {group, row};
    this.folded.delete(group);
    this.searchResults = null;
    this.render();
  }

  // The selection always names an item of the current draft. A removed shelf hands the selection to its group; a
  // removed group to the group that took its place (else the one before it). Expanding or collapsing never changes it.
  reconcileSelection() {
    const groups = this.draft.groups;
    let {group, row, index} = this.selected;
    let current = groups.find((item) => item.id === group);
    if (!current) {
      current = groups[Math.min(index ?? 0, groups.length - 1)];
      row = undefined;
    }
    if (current && row && !current.rows.some((item) => item.id === row)) row = undefined;
    if (current?.standalone) row = current.rows[0]?.id;
    this.selected = current ? {group: current.id, row, index: groups.indexOf(current)} : {};
  }

  openGroupPicker() {
    if (this.draft.groups.filter((group) => !group.standalone).length >= 16) throw new Error("A homepage supports up to 16 groups.");
    this.groupChoice = "for-you";
    this.groupInterest = "anime";
    this.showGroupPicker();
  }

  showGroupPicker() {
    const dialog = this.builderDialog();
    const id = this.groupChoice;
    const template = this.options.group_templates[id];
    const list = '<nav class="template-grid" aria-label="Group templates">' + Object.entries(this.options.group_templates).map(([key, item]) =>
      templateTile({id: key, name: item.name, detail: item.description}, id, true)).join("") + '</nav>';
    const interest = id === "themed" ? namedField("Illustrate an interest", '<select data-browser-interest>' +
      options(Object.fromEntries(Object.entries(this.options.group_interests).map(([key, item]) => [key, item.name])), this.groupInterest) +
      '</select>', "You can refine the interest in the editor.") : "";
    const details = '<header class="visual-title"><h3>' + h(template.name) + '</h3><p>' + h(template.description) + '</p></header>' +
      interest + groupExample(id, id === "themed" ? this.groupInterest : "movie", id === "for-you" ? "mixed" : "movie",
        this.rotationExplanation(id === "trending" ? "fixed_themes" : id === "collections" ? "none" : "new_themes")) +
      '<div class="visual-defaults"><span>' + h(template.count + (template.count === 1 ? " shelf" : " shelves")) + '</span><span>' +
      h(policyText(template.policy || "interval", template.hours)) + '</span><span>' +
      h(id === "trending" ? "Stable themes" : id === "collections" ? "Handpicked titles" : id === "for-you" ? "Personalized" :
        id === "custom" ? "Choose your own settings" : "Automatic themes") + '</span></div>' +
      actionButton("Use this group", "group-template", {kind: "primary", extra: 'data-key="' + h(id) + '"'});
    dialog.classList.add("template-picker", "simple-picker");
    dialog.innerHTML = this.header() + '<div class="builder-dialog-heading"><div><h2 id="builder-dialog-title">Add group</h2>' +
      '<p>Choose a starting point for a set of shelves.</p></div>' + actionButton("Cancel", "dialog-close") +
      '</div>' + visualLayout(list, details);
    if (!dialog.open) dialog.showModal();
    this.mountRotationExample(dialog, "group:" + id);
  }

  async groupTemplate(id) {
    const interest = id === "themed" ? this.groupInterest : undefined;
    const media = this.options.group_interests[interest]?.media;
    const {group} = await request("/api/draft/group-template", {template: id, interest, media});
    this.closePicker();
    this.openEditor(group, null, {adding: true, template: id});
  }

  openEditor(group, row, {adding = false, template = null} = {}) {
    if (this.draft.groups.some((item) => item.id === group.id)) {
      // Editing (or adding a shelf to) an existing group selects it, so the Structure panel and the canvas show the
      // item being edited; the dialog opens over the re-rendered workspace.
      this.selected = {group: group.id, row: adding ? undefined : row?.id};
      this.folded.delete(group.id);
      this.render();
    }
    const working = structuredClone(group);
    this.editor = {group: working, row: row?.id, original: adding ? null : row?.id, groupId: group.id,
      newGroup: !this.draft.groups.some((item) => item.id === group.id), adding, template, step: 0, panel: adding ? "choice" : "advanced",
      setup: adding ? "guided" : "advanced", previewView: "draft", inspect: row?.id, version: 0,
      method: "guided", category: "setup", farthest: 0};
    this.searchResults = null;
    const dialog = document.createElement("dialog");
    dialog.className = "builder-dialog studio-dialog";
    dialog.setAttribute("aria-labelledby", "studio-editor-title");
    dialog.addEventListener("cancel", (event) => { event.preventDefault(); this.closeEditor(); });
    this.bindDialogHeader(dialog);
    app.append(dialog);
    this.renderEditor();
    dialog.showModal();
    dialog.querySelector("h2").focus();
  }

  bindDialogHeader(dialog) {
    dialog.addEventListener("click", async event => {
      const button = event.target.closest(".topbar [data-action]");
      if (!button) return;
      event.stopPropagation();
      if (this.editor) await this.closeEditor();
      else this.closePicker();
      if (this.editor || this.destroyed || button.dataset.action === "workspace") return;
      const target = Array.from(app.querySelectorAll(":scope > .topbar [data-action]"))
        .find(item => item.dataset.action === button.dataset.action);
      target?.click();
    });
  }

  renderEditor({focus = false, resetScroll = focus} = {}) {
    const editor = this.editor;
    const dialog = app.querySelector(".studio-dialog");
    if (!editor || !dialog) return;
    const scroll = (dialog.querySelector(".advanced-content") || dialog.querySelector(".studio-edit"))?.scrollTop || 0;
    const {group, panel, adding} = editor, row = this.row;
    dialog.classList.toggle("studio-advanced", panel === "advanced");
    dialog.classList.toggle("studio-guided-shelf", panel === "guided" && Boolean(row));
    const subject = row ? "shelf" : "group";
    const title = (adding ? "Add " : "Edit ") + subject;
    const name = row ? row.name || row.theme || shelfIntentions[editor.template]?.[0] ||
      this.options.templates.find((template) => template.id === editor.template)?.name || this.recipeName(row.recipe) : group.name;
    const creationModes = {
      guided: ["Guided", "layout", "Build your shelves through a few simple choices. Curata takes care of the details."],
      advanced: ["Advanced", "sliders", "Fine-tune discovery, content filters, schedules, and shelf behavior."],
      ai: ["Build with AI", "spark", "Describe what you want in your own words and let AI help build it."],
    };
    const buildState = aiFeature(this.profile, "build");
    if (editor.method === "ai" && buildState === "coming_soon") editor.method = "guided";
    const [methodTitle, methodGlyph, methodDetail] = creationModes[editor.method];
    const methods = '<nav class="visual-nav" aria-label="Creation methods">' + Object.entries(creationModes).map(([key, [label, glyph, detail]]) =>
      navChoice(label, "method-select", key, editor.method, glyph, key === "guided" ? "Recommended" : detail, key === "ai", "",
        key === "ai" ? buildState : "available")).join("") + '</nav>';
    const choices = visualLayout(methods, '<header class="visual-title' + cls(editor.method === "ai", "ai-accent") + '"><h3>' +
      icon(methodGlyph, 19) + h(methodTitle) + '</h3><p>' + h(methodDetail) + '</p></header>' + methodExample(editor.method, subject) +
      actionButton("Continue with " + methodTitle, "editor-mode", {kind: "primary", glyph: "arrow", extra: 'data-key="' + editor.method + '"'}));
    const modes = '<nav class="studio-mode-tabs" aria-label="Editor mode">' + ["guided", "advanced"].map((key) =>
      actionButton(creationModes[key][0], "editor-mode", {kind: editor.setup === key ? "secondary current" : "ghost", disabled: editor.guidedBusy || editor.saving || editor.proposing,
        extra: 'data-key="' + key + '" aria-pressed="' + (editor.setup === key) + '"'})).join("") + '</nav>';
    const pages = panel === "guided" && editor.guided ? this.guidedPages(group, row) : [];
    const page = pages[Math.min(editor.step, pages.length - 1)];
    const ranking = page?.title.includes("ranked");
    const customization = page ? this.guidedCustomization(group, row) : "";
    const body = panel === "choice" ? choices : panel === "preview" ? this.editorPreview() : panel === "ai" ? this.aiBuilder(row) :
      panel === "review" ? '<div class="review-layout"><div class="studio-guided"><h3 tabindex="-1">Review your ' + subject + '</h3>' +
        this.creationReview(group, row) + '</div>' + this.rotationIllustration(group, row) + '</div>' : panel === "advanced" ?
      (row ? this.rowSettings(group, row) : this.groupSettings(group)) :
      page ? visualLayout(this.guidedNavigation(pages), '<div class="studio-guided"><p class="example-kicker">Step ' + (Math.min(editor.step, pages.length - 1) + 1) + ' of ' + pages.length +
        '</p><h3 tabindex="-1">' + h(page.title) + '</h3>' + (page.leadFields || "") +
        (!page.review ? '<div data-creation-summary>' + this.creationSummary(group, row, !ranking) + '</div>' : '') +
        (ranking ? page.fields + customization : customization + page.fields) + '</div>', this.guidedExample(page, group, row)) :
        '<p class="muted" role="status">' + (editor.guidedBusy ? "Updating Guided settings…" : "Open Advanced to continue editing.") + '</p>';
    const back = panel === "preview" || panel === "review" ? actionButton(panel === "review" ? "Back to settings" : "Back to review", "editor-back", {kind: "ghost"}) :
      panel === "guided" && editor.step ? actionButton("Back", "editor-back", {kind: "ghost"}) :
      actionButton("Cancel", "editor-close", {kind: panel === "advanced" ? "secondary" : "ghost"});
    const next = panel === "guided" && editor.step < pages.length - 1;
    const reviewBefore = panel === "advanced" && adding;
    const preview = ["guided", "review", "advanced"].includes(panel) && !next && !reviewBefore && group.rows.length ? actionButton("Preview",
      "editor-preview", {kind: "secondary", glyph: "eye", extra: 'title="Generate a real example of your configuration."'}) : "";
    const commit = panel === "ai" ? "" : reviewBefore ? actionButton("Review " + subject, "editor-review", {kind: "primary"}) :
      next ? actionButton("Next", "editor-next", {kind: "primary"}) : actionButton(editor.saving ? "Saving…" : adding ?
      (row ? "Add shelf" : "Add group") : "Save changes", "editor-commit", {kind: "primary", glyph: "check", disabled: editor.saving});
    const headerName = row && panel === "advanced" ? this.discoveryShelfName(group, row) : name;
    const overrides = row && !["manual", "pinned"].includes(row.mode) ? this.visibleOverrideKeys(row).length : 0;
    const context = '<div class="editor-context"><span class="editor-tag" title="' + h(headerName) + '">' +
      h(headerName) + '</span>' + (panel === "advanced" && row && overrides ? '<button type="button" class="setting-source custom editor-override-link" ' +
        'data-builder="advanced-category" data-key="overrides" aria-label="Review shelf overrides">' + overrides +
        (overrides === 1 ? ' override' : ' overrides') + '</button>' : '') + '</div>';
    const advanced = panel === "advanced";
    const close = actionButton("Cancel", "editor-close", {extra: 'data-builder="editor-close"', disabled: editor.saving});
    const actions = advanced ? preview + close + commit : (panel === "choice" ? close :
      modes + iconButton("close", "Close editor", "editor-close"));
    const footer = advanced ? modes + '<span class="muted">Changes stay in your draft until you publish.</span>' :
      back + '<span></span>' + (panel === "guided" && !page ? "" : preview + commit);
    const intro = row ? "Choose what appears here and where it sits on your homepage." :
      "Set the defaults for how your shelves look and refresh.";
    dialog.innerHTML = this.header() + '<header class="builder-dialog-heading"><div class="editor-heading">' +
      '<h2 id="studio-editor-title" tabindex="-1">' +
      (panel === "choice" ? "How do you want to build your " + subject + "?" : panel === "ai" ? '<span class="ai-accent">' + icon("spark", 19) + ' Build with AI</span>' : title) +
      '</h2>' + (panel === "choice" || panel === "ai" ? '<p class="muted">' + h(name) + '</p>' : context) +
      (advanced ? '<p class="editor-intro">' + intro + '</p>' : "") + '</div>' +
      '<div class="editor-actions">' + actions + '</div></header>' +
      (editor.error ? '<p class="form-error" role="alert">' + h(editor.error) + '</p>' : "") +
      '<div class="studio-edit"' + (editor.saving ? ' inert' : "") + '>' + body + '</div>' +
      (panel === "choice" ? "" : '<div class="dialog-actions studio-footer">' + footer + '</div>');
    for (const input of dialog.querySelectorAll('.discovery-card input[type="range"], .ranking-range input')) {
      input.style.setProperty("--range-fill", input.value + "%");
    }
    for (const picker of dialog.querySelectorAll("[data-search-filter]")) this.bindSearchPicker(picker);
    const section = panel === "advanced" ? panel + ":" + editor.category :
      panel === "guided" ? panel + ":" + editor.step : panel;
    this.mountRotationExample(dialog, section);
    if (dialog.querySelector("[data-mix-body]")) this.loadMix();
    if (focus) (dialog.querySelector(".studio-guided h3") || dialog.querySelector("h2"))?.focus();
    (dialog.querySelector(".advanced-content") || dialog.querySelector(".studio-edit")).scrollTop = resetScroll ? 0 : scroll;
    this.bindPosterErrors();
  }

  unmountRotationExample(dialog) {
    const previous = this.rotationExamples.get(dialog)?.();
    this.rotationExamples.delete(dialog);
    return previous;
  }

  mountRotationExample(dialog, section) {
    const previous = this.unmountRotationExample(dialog);
    const stop = mountExample(dialog.querySelector("[data-rotation-example]"), section, previous);
    if (stop) this.rotationExamples.set(dialog, stop);
  }

  interestControls(group, row = null) {
    const settings = row && !group.standalone ? row.overrides : group.settings;
    const scope = row && !group.standalone ? "row" : "group";
    if (group.settings.intent !== "themed" && this.editor?.template !== "themed") return "";
    const presets = this.options.group_interests;
    const current = this.editor.interest || Object.keys(presets).find((id) => ["genres", "language", "country"].every((key) =>
      JSON.stringify(settings[key] || this.options.defaults[key]) === JSON.stringify(presets[id].settings[key] || this.options.defaults[key]))) || "custom";
    return namedField("What should Curata explore?", '<select data-interest>' + options({
      ...Object.fromEntries(Object.entries(presets).filter(([, entry]) => !row || !entry.media || entry.media.includes(row.type)).map(([id, entry]) => [id, entry.name])),
      custom: "Choose my own filters",
    }, current) + '</select>', "Every generated theme stays within these filters.") + (current === "custom" ?
      '<div class="studio-fields">' + ["genres", "language", "country"].map((key) => this.configField(key, settings[key], scope)).join("") + '</div>' : "");
  }

  async editorMode(mode) {
    if (this.editor.guidedBusy || this.editor.saving || this.editor.proposing) return;
    if (mode === "ai" && aiSoon(this.profile, "build")) return;
    this.editor.panel = this.editor.setup = mode;
    if (mode === "guided") await this.updateGuided();
    else this.renderEditor({focus: true});
  }

  guidedNavigation(pages) {
    return '<nav class="visual-nav guided-nav" aria-label="Guided steps">' + pages.map((page, index) => {
      const [label, glyph] = page.review ? ["Review", "eye"] : page.title.includes("evolve") ? ["Rotation", "clock"] :
        page.title.includes("ranked") ? ["Discovery", "spark"] :
        page.title.includes("collection") ? ["Collection", "layer"] : ["Your interests", "layer"];
      return navChoice(label, "editor-step", index, this.editor.step, index < this.editor.step ? "checkcircle" : glyph, "", false,
        index > this.editor.farthest ? "disabled" : index === this.editor.step ? 'aria-current="step"' : "");
    }).join("") + '</nav>';
  }

  illustrativeSettings(group, row) {
    const config = {...group.settings, ...row?.overrides};
    const media = row?.type || (group.settings.media.length === 1 ? group.settings.media[0] : "movie");
    const template = this.editor.template || (row?.mode === "seed" ? "watched" : group.settings.intent === "trending" ? "trending" : "");
    const scope = exampleScope(config, media, template, row?.mode === "seed" ? null : row?.subject);
    return {config, media, template, scope};
  }

  rotationExplanation(rotation) {
    const choices = this.options.explanations.choices;
    return rotation === "pool" ? choices.theme_source.pool : choices.rotation[rotation];
  }

  ratingsExplanation() {
    return '<details class="example-details"><summary>About ratings</summary><p>' +
      h(this.options.explanations.ratings_note) + '</p></details>';
  }

  discoveryIllustration(group, row, {method, balance} = {}) {
    const {config, scope} = this.illustrativeSettings(group, row);
    const effective = config.engine === "ai" || row?.mode === "ai" && row.overrides.engine !== "standard" ? "ai" :
      config.source === "tracker" || ["tracker", "seed"].includes(row?.mode) ? "required" :
        config.source === "metadata" ? "standard" : "personalized";
    const constrained = usesChartOrder(group, row) || row?.recipe === "hidden_gems";
    const subject = this.subjectLabels(group, row).join(" · ") || (constrained && row ? this.recipeName(row.recipe) : "");
    return discoveryExample(this.options.explanations.choices, constrained ? "custom" : scope,
      !method || method === "custom" ? effective : method,
      balance === undefined || balance === "custom" ? config.balance : balance, subject, config.title_popularity);
  }

  rotationIllustration(group, row) {
    const {config, media, template, scope} = this.illustrativeSettings(group, row);
    const rotation = this.creationRotation(group, row);
    const guide = this.rotationExplanation(rotation);
    if (row && ["manual", "pinned"].includes(row.mode) && row.items.length) {
      return examplePanel("Your collection stays in order", "<p>" + h(row.items.map((item) => item.name).join(" · ")) + "</p>",
        "These are the titles you selected. They're kept until you edit this collection.");
    }
    if (!row && !group.rows.length) return groupExample(this.editor.template === "collections" ? "collections" : "custom", scope, media, guide);
    if (!row && group.settings.intent === "for_you" && rotation === "new_themes") {
      return groupExample("for-you", scope, group.settings.media.length > 1 ? "mixed" : media, guide);
    }
    const [now, next] = rotationRows(template, scope, media, rotation, {current: row?.subject?.name || this.subjectLabels(group, row).join(" · "),
      seed: row?.mode === "seed" ? row.subject?.name : null, balance: balanceLevel(config.balance),
      pool: row ? this.shelfPool(row).map((key) => [key, this.recipeName(key)]) : []});
    return examplePanel("See what changes", rotationExample(now, next) +
      behaviorDetails(guide, rotation === "new_themes" ? this.options.explanations.choices.theme_source.dynamic : null), guide.summary);
  }

  guidedExample(page, group, row) {
    const {media, scope} = this.illustrativeSettings(group, row);
    if (page.title.includes("ranked")) return this.discoveryIllustration(group, row,
      {method: this.editor.guided.discovery, balance: this.editor.guided.balance});
    if (page.title.includes("evolve") || page.review || row?.mode === "seed" || row && ["manual", "pinned", "pool"].includes(row.mode)) {
      return this.rotationIllustration(group, row);
    }
    if (!row && group.settings.intent === "for_you") return interestsExample(group.settings.strategy_preferences, scope, media);
    return this.rotationIllustration(group, row);
  }

  async updateGuided(choices = {}) {
    const editor = this.editor;
    const {group} = editor, row = this.row;
    const settings = {...group.settings, ...row?.overrides};
    if (row?.mode === "ai" && row.overrides.engine !== "standard") settings.engine = "ai";
    const changes = Object.keys(choices).length > 0;
    editor.guidedBusy = true;
    editor.guided = null;
    editor.error = "";
    this.renderEditor();
    try {
      const result = await request("/api/editor-guided", {settings, choices});
      if (this.editor !== editor) return;
      if (changes) {
        Object.assign(row ? row.overrides : group.settings, result.changes);
        if (choices.discovery && choices.discovery !== "ai" && row?.mode === "ai") row.mode = "guided";
        this.mark(group);
      }
      editor.guided = result.view;
    } catch (error) {
      if (this.editor !== editor) return;
      editor.error = error.message;
    } finally {
      if (this.editor !== editor) return;
      editor.guidedBusy = false;
      this.renderEditor({focus: !changes && editor.panel === "guided"});
    }
  }

  guidedChoice(key, label, choices, value, attrs = "", note = "") {
    const visible = value === "custom" ? {...choices, custom: "Customized in Advanced"} : choices;
    return namedField(label, '<select data-guided-choice="' + key + '" ' + attrs + '>' + options(visible, value) + '</select>', note);
  }

  balanceChoices() {
    return '<fieldset class="balance-choices"><legend>How far should Curata explore?</legend><div>' +
      Object.entries(this.options.explanations.choices.balance).map(([id, {label, summary}]) =>
      '<label title="' + h(summary) + '"><input type="radio" name="guided-balance" data-guided-choice="balance" value="' + id + '"' +
      (this.editor.guided.balance === id ? " checked" : "") + '><span>' + h(label) + '</span></label>').join("") +
      '</div>' + (this.editor.guided.balance === "custom" ? '<small>Customized in Advanced</small>' : "") + '</fieldset>';
  }

  guidedCustomization(group, row) {
    const effective = {...group.settings, ...row?.overrides};
    const shown = ["hours", "media", "intent", "instruction", "exclude_genres", "title_popularity"];
    if (group.settings.intent === "themed" || this.editor.template === "themed") shown.push("genres", "country", "language");
    if ([8, this.options.defaults.target].includes(effective.target)) shown.push("target");
    if (effective.minimum === this.options.defaults.minimum) shown.push("minimum");
    const custom = this.editor.guided.advanced.filter((key) => !shown.includes(key));
    if (!custom.length) return "";
    return '<div class="settings-summary guided-customization"><strong>Customized in Advanced</strong><small>' +
      h(custom.map((key) => key === "behavior" ? "Rotation behavior" : fields[key]?.label || key).join(", ")) + '</small></div>';
  }

  discoveryControls(group, row) {
    const effective = {...group.settings, ...row?.overrides};
    const view = this.editor.guided;
    const choices = this.options.explanations.choices.discovery;
    const methods = Object.fromEntries(["standard", "personalized", ...(view.discovery === "ai" ? ["ai"] : [])].map((id) =>
      [id, [choices[id].label + " Discovery", choices[id].summary]]));
    if (view.discovery === "custom") methods.custom = ["Customized in Advanced", "Keep the discovery settings you already chose."];
    return choiceCards("How should Curata choose titles?", "discovery-method", methods, view.discovery, 'data-guided-choice="discovery"') + (view.discovery === "ai" ?
      aiStatus(this.profile.ai_runtime) + (this.profile.ai_rotation_available ? "" :
        '<p class="muted">' + aiBadge(aiFeature(this.profile, "discovery")) + ' Curata uses standard discovery while the rotation planner is inactive. Your AI settings are kept.</p>') +
      namedField("What would you like Curata to discover?", '<textarea rows="3" disabled>' + h(effective.instruction) +
        '</textarea>', "Instruction editing is locked.") +
      this.guidedChoice("ai_freedom", "Creative freedom", guidedFreedom, view.ai_freedom) +
      '<label class="toggle-field"><input type="checkbox" role="switch" data-guided-choice="personalization" data-watch-preferences' +
      (view.personalization ? " checked" : "") + '>Use viewing preferences' + switchState() + '</label>' :
      "");
  }

  strategyControls(group) {
    if (group.settings.intent !== "for_you") return "";
    const picked = group.settings.strategy_preferences || {};
    const guide = this.options.explanations;
    return '<fieldset class="strategy-choices"><legend>What would you like to see more or less often?</legend>' +
      '<p class="muted">' + h(guide.strategy_note) + '</p><div class="strategy-list">' + Object.entries(guide.choices.strategy_preferences).map(([key, entry]) =>
        '<div class="strategy-choice"><strong>' + h(entry.label) + '</strong><small>' + h(entry.summary) + '</small>' +
        segmentedChoices({less: "Less often", balanced: "Balanced", more: "More often"}, picked[key] || "balanced",
          "strategy-" + key, 'data-strategy="' + key + '"', entry.label) + '</div>'
      ).join("") + '</div>' + this.configField("prefer_watched_seed", group.settings.prefer_watched_seed, "group") +
      behaviorDetails(...Object.values(guide.choices.strategy_preferences)) + '</fieldset>';
  }

  subjectLabels(group, row) {
    const config = {...group.settings, ...row?.overrides};
    const genres = config.genres.map((id) => this.options.genres.find((item) => item.id === id)?.name).filter(Boolean);
    return [row?.subject?.name, ...genres, ...(config.keywords || []).map((it) => it.name),
      config.country && this.visibleValue("country", config.country), config.language && this.visibleValue("language", config.language),
      config.year_from && config.year_to ? `${config.year_from}–${config.year_to}` : config.year_from ? `Since ${config.year_from}` : config.year_to ? `Through ${config.year_to}` : "",
      config.runtime_max ? `Up to ${config.runtime_max} minutes` : ""].filter(Boolean);
  }

  shelfSubject(group, row) {
    if (row.kept_theme) return this.keptThemeControls(row);
    const subjects = {actor: "Actor", ...(row.type === "movie" ? {director: "Director"} : {}), studio: "Studio"};
    const choices = Object.entries(subjects).map(([key, label]) => actionButton(row.recipe === key && row.subject ? row.subject.name : "Choose " + label.toLowerCase(),
      "creation-subject", {kind: "secondary", extra: 'data-key="' + key + '"'})).join("");
    const config = {...group.settings, ...row.overrides};
    return '<p class="muted">Choose a genre, topic, place, era, or creator to give this shelf a subject.</p>' +
      '<div class="studio-fields">' + this.configField("genres", config.genres, "row") + this.configField("keywords", config.keywords, "row") + '</div>' +
      '<div class="creation-inline">' + actionButton("Focus on anime", "creation-anime", {kind: "secondary", glyph: "tv"}) +
      (row.subject ? actionButton("Clear selected subject", "creation-clear-subject", {kind: "ghost"}) : "") + '</div>' +
      '<details class="creation-subject-more"' + (this.details.has("creation-subject") ? ' open' : '') + ' data-detail="creation-subject">' +
      '<summary>Places, eras, people and studios</summary><div class="studio-fields">' + ["country", "language", "year_from", "year_to"].map((key) =>
        this.configField(key, config[key], "row")).join("") + '</div><div class="creation-inline">' + choices + '</div></details>';
  }

  creationRotation(group, row, compact = false) {
    if (row && ["manual", "pinned"].includes(row.mode)) return "none";
    const selectedGroup = this.draft.groups.find((item) => item.id === this.editor.destination);
    const timing = selectedGroup?.settings || (this.editor.destination === "standalone" ? row?.schedule || group.settings : group.settings);
    if (timing.policy === "static") return "none";
    const rotateNames = row ? this.shelfSettingValue(group, row, "rotate_names") : group.settings.rotate_names;
    if (row) {
      if (rotateNames && this.shelfMode(row) === "pool") return "pool";
      if (row.subject || ["fixed", "rules"].includes(row.mode) || rotateNames === false) return "fixed_themes";
      if (row.mode !== "inherit" || compact) return "new_themes";
    }
    if (group.settings.behavior === "keep") return "none";
    return group.settings.behavior === "fixed" || rotateNames === false ? "fixed_themes" : "new_themes";
  }

  rotationControls(group, row) {
    if (row?.kept_theme) return this.keptThemeControls(row) + this.placement(group, row) + this.shelfFrequency(group, row);
    const selected = this.creationRotation(group, row);
    const fixed = this.editor.template === "trending" || this.editor.template === "fixed" || Boolean(row?.subject) ||
      (row?.mode === "seed" && Boolean(row.subject));
    const optionsForShelf = fixed ? ["fixed_themes", ...(group.standalone ? ["none"] : [])] : row?.mode === "seed" ? ["new_themes"] :
      ["new_themes", ...(this.subjectLabels(group, row).length ? ["fixed_themes"] : []), "pool", ...(group.standalone ? ["none"] : [])];
    const keys = row ? optionsForShelf : (group.settings.intent === "trending" ? ["fixed_themes", "none"] :
      ["new_themes", ...(group.settings.intent === "themed" ? ["fixed_themes"] : []), "none"]);
    const available = Object.fromEntries([...new Set([selected, ...keys])].map((key) => [key,
      [rotationLabels[key], this.rotationExplanation(key).summary]]));
    return choiceCards("What should change on a refresh?", "creation-rotation", available, selected, 'data-creation-rotation') +
      (selected === "pool" && row && this.editor.template !== "theme-pool" ? this.themePoolControls(row) : "") +
      (row ? this.placement(group, row) + (selected === "none" ? "" : this.shelfFrequency(group, row)) :
        selected === "none" ? "" : this.frequencyControl(group));
  }

  creationSummary(group, row, showPopularity = true) {
    const settings = {...group.settings, ...row?.overrides};
    const rotation = this.creationRotation(group, row);
    const destination = this.draft.groups.find((item) => item.id === this.editor.destination);
    const timing = destination?.settings || (this.editor.destination === "standalone" ? row?.schedule || group.settings : group.settings);
    const label = row ? row.name || row.subject?.name || shelfIntentions[this.editor.template]?.[0] || "Automatic shelf name" : group.name;
    const media = row ? labels.types[row.type] : group.settings.media.map((key) => labels.types[key].toLowerCase()).join(" and ");
    const method = !aiSoon(this.profile, "discovery") && (settings.engine === "ai" || row?.mode === "ai") ? "AI-enhanced" :
      settings.source !== "metadata" || row?.mode === "seed" || row?.mode === "tracker" ? "Personalized" : "Standard discovery";
    const meta = [row ? media : group.rows.length + (group.rows.length === 1 ? " shelf" : " shelves") + " · " + media,
      ...(!row || !["pinned", "manual"].includes(row.mode) ? [method] : []), rotationLabels[rotation],
      ...(rotation === "none" ? [] : [policyText(timing.policy, timing.hours)])];
    const subject = this.subjectLabels(group, row).slice(0, 3);
    const popularity = showPopularity && (row ? !["manual", "pinned"].includes(row.mode) : group.rows.length > 0);
    return '<div class="creation-summary"><strong>' + h(label || (row ? "Your shelf" : "Your group")) + '</strong><span>' +
      h(meta.join(" · ")) + '</span>' + (popularity ? '<span>Title popularity · ' +
        h(rankingValue("title_popularity", settings.title_popularity ?? 50)) + '</span>' : "") +
      (!row && group.theme_mix ? '<span>Shelf mix · ' + h(this.options.genres.filter(g => group.theme_mix[g.id])
        .map(g => group.theme_mix[g.id] + " " + g.name + (group.theme_media?.[g.id] ?
          " (" + labels.types[group.theme_media[g.id]] + ")" : "")).join(" · ") || "Surprise me") + '</span>' : "") +
      (subject.length ? '<span>' + h(subject.join(" · ")) + '</span>' : "") + '</div>';
  }

  creationReview(group, row) {
    const subject = this.subjectLabels(group, row);
    const active = {...group.settings, ...row?.overrides};
    const pinned = row && ["manual", "pinned"].includes(row.mode);
    const canFilter = row ? !pinned : group.rows.length > 0;
    const interests = active.fixed_interests.map((id) => this.options.genres.find((item) => item.id === id)?.name).filter(Boolean);
    const sourceLabel = {simulation: "AI configuration simulation", ai: "AI-assisted configuration",
      deterministic: "Standard configuration suggestion"};
    const suggestions = this.editor.suggestions || [];
    const optional = suggestions.length ? '<section class="settings-summary ai-accent"><strong>Optional suggestions</strong>' +
      suggestions.map(({id, label, reason, settings}) => {
        const supported = !settings.exclude_genres || (row ? row.type === "movie" : active.media.includes("movie"));
        const applied = settings.exclude_genres ? settings.exclude_genres.every((genre) => active.exclude_genres.includes(genre)) :
          Object.entries(settings.strategy_preferences).every(([key, value]) => group.settings.strategy_preferences[key] === value);
        return '<div class="proposal-suggestion"><div><strong>' + h(label) + '</strong><small>' + h(reason) + '</small></div>' +
          actionButton(applied ? "Applied" : "Apply suggestion", "apply-suggestion", {kind: "small secondary", disabled: applied || !supported,
            extra: 'data-key="' + h(id) + '"'}) + '</div>';
      }).join("") + '</section>' : "";
    const description = pinned ? `${row.items.length} title${row.items.length === 1 ? "" : "s"} you chose. Their order stays fixed.` :
      row?.mode === "seed" ? (row.subject ? "Find titles similar to " + row.subject.name + "." : "Choose eligible titles from your viewing history and find similar recommendations.") :
      subject.length ? "Explore " + subject.join(", ") + ". New themes stay within your filters." : group.settings.intent === "for_you" || this.editor.template === "for-you" ?
      "Explore different aspects of your viewing preferences, with a mix of familiar recommendations and new discoveries." :
      group.settings.intent === "trending" || this.editor.template === "trending" ? "Refresh popular and recent titles using the current metadata." :
      "Explore a variety of matching themes using your discovery settings.";
    return '<div class="creation-review"><div data-creation-summary>' + this.creationSummary(group, row) + '</div><p>' + h(description) + '</p>' +
      (this.editor.proposalSource ? '<p class="muted">The configuration below reflects your request and current settings. Optional suggestions apply only when you choose them.</p>' : '') +
      (interests.length ? '<p class="muted">Interests to favour · ' + h(interests.join(", ")) + '</p>' : "") +
      (this.editor.proposalSource ? '<div class="settings-summary' + cls(this.editor.proposalSource !== "deterministic", "ai-accent") + '"><strong>' +
        h(sourceLabel[this.editor.proposalSource]) + '</strong>' +
        this.editor.proposalNotes.map((note) => '<small>' + h(note) + '</small>').join("") + '</div>' : "") +
      this.proposalReview() + optional +
      (canFilter ? this.configField("exclude_genres", active.exclude_genres, row ? "row" : "group") : "") +
      (!row && this.editor.proposalSource ? namedField("Proposed group name", '<input data-group-name maxlength="100" value="' + h(group.name) + '">') : "") +
      (row && !pinned ? namedField("Shelf display name", '<input data-row-name maxlength="100" placeholder="Use the current theme name" value="' + h(row.name) + '">',
        "Leave blank to show the current theme. A custom display name stays the same even when themes change.") : "") +
      '<p class="muted">Preview shows a real example. Adding saves the configuration to your draft, ready to publish separately.</p></div>';
  }

  proposalReview() {
    // the proposer's validated reading: settings taken from the owner's own words, applied above and still editable
    const review = this.editor.review, notes = this.editor.proposalNotes || [];
    if (!review) return "";
    const genre = (id) => this.options.genres.find((item) => item.id === id)?.name || String(id);
    const describe = ({field, value}) => {
      const parts = field.split(".");
      const name = field === "media" ? "Media" : parts[1] === "strategy_preferences" ? "More shelves " + (parts[2] || "").replace("_", " ") :
        fields[parts[1]]?.label || parts[parts.length - 1].replace("_", " ");
      const shown = Array.isArray(value) ? value.map((item) => typeof item === "number" ? genre(item) : labels.types[item] || item).join(", ") :
        String(value);
      return name + ": " + shown;
    };
    const checks = (review.ambiguous || []).filter((item) => !notes.some((note) => note.includes(item.slice(0, 40))));
    if (!review.requested?.length && !checks.length) return "";
    return '<div class="settings-summary' + cls(this.editor.proposalSource !== "deterministic", "ai-accent") + '">' +
      (review.requested?.length ? '<strong>Read from your description</strong>' + review.requested.map((item) =>
        '<small>' + h(describe(item)) + ' · “' + h(item.excerpt) + '”</small>').join("") : "") +
      (checks.length ? '<strong>Check these readings</strong>' + checks.map((item) => '<small>' + h(item) + '</small>').join("") : "") +
      '</div>';
  }

  aiBuilder(row) {
    const editor = this.editor, status = this.profile.configuration_proposal;
    const inactive = status === "inactive";
    const kind = row ? "shelf" : "group";
    const usage = {build: ["Help me build once", "Use AI to propose the configuration. Standard discovery manages future rotations."],
      evolve: ["Keep evolving with AI", "AI can suggest themes on later refreshes when enabled. Those requests may incur costs and use your integration limits."]};
    const message = {inactive: "Curata can suggest settings locally using the terms it recognizes.",
      simulation: "The proposal and rotation planner use simulated responses.",
      available: "Curata sends your description to OpenRouter and uses your integration budget."};
    const provider = this.profile.integrations?.openrouter?.connected;
    const details = [["OpenRouter", provider ? "Connected" : "Disconnected"],
      ["Configuration proposer", inactive ? "Local suggestions" : status === "simulation" ? "Simulation" : "Available"],
      ["Rotation planner", this.profile.ai_rotation_available ? status === "simulation" ? "Simulation" : "Available" : "Inactive"],
      ["Live AI", status === "available" ? "Enabled for eligible requests" : "Inactive"]];
    const statusPanel = '<h3 class="visual-section-title ai-accent">' + icon("spark", 17) + ' AI availability</h3><dl class="visual-status">' +
      details.map(([label, value]) => '<div><dt>' + h(label) + '</dt><dd>' + h(value) + '</dd></div>').join("") +
      '</dl><p class="muted">' + h(this.profile.configuration_proposal_reason) + '</p>' +
      (inactive ? button("Open Integrations", "integrations", {kind: "text-link"}) : "");
    const controls = '<div class="studio-guided ai-creation"><h3 tabindex="-1">Describe your ' + kind + '</h3>' +
      '<p class="muted">' + h(message[status]) + '</p>' +
      namedField("What do you want Curata to build?", '<textarea rows="4" maxlength="1200" data-creation-prompt placeholder="Describe the subjects you want, how often to refresh, and what to keep out.">' + h(editor.prompt || "") + '</textarea>') +
      '<details class="creation-subject-more"><summary>Try an illustrative prompt</summary><div class="creation-prompt-list">' + examplePrompts[kind].map((prompt, index) =>
        actionButton(prompt, "editor-prompt", {kind: "secondary", extra: 'data-key="' + index + '"'})).join("") + '</div></details>' +
      choiceCards("How should AI be used?", "configuration-ai", usage, editor.usage === "evolve" && aiSoon(this.profile, "discovery") ?
        "build" : editor.usage || "build", 'data-creation-ai-usage', {evolve: aiFeature(this.profile, "discovery")}) +
      actionButton(editor.proposing ? "Preparing configuration…" : inactive ? "Propose without AI" : "Propose configuration", "editor-propose",
        {kind: inactive ? "primary" : "ai-button", glyph: inactive ? "sliders" : "spark", disabled: editor.proposing}) + '</div>';
    return visualLayout(statusPanel, controls, methodExample("ai", kind, editor.usage === "evolve"));
  }

  async proposeConfiguration() {
    const editor = this.editor;
    if ((editor.prompt || "").trim().length < 8) {
      editor.error = "Describe what you want to discover before requesting a proposal.";
      this.renderEditor();
      return;
    }
    const group = structuredClone(editor.group);
    const row = group.rows.find((item) => item.id === editor.row);
    if (row?.mode === "pool" && !row.pool?.length) row.mode = "dynamic";
    editor.proposing = true;
    editor.error = "";
    this.renderEditor();
    try {
      const result = await request("/api/editor-proposal", {group, row: editor.row, prompt: editor.prompt, usage: editor.usage || "build",
        offline: this.profile.configuration_proposal === "inactive"});
      if (this.editor !== editor) return;
      editor.group = result.group;
      editor.row = result.row;
      editor.inspect = result.row;
      editor.template = null;
      editor.proposalNotes = result.notes;
      editor.proposalSource = result.source;
      editor.suggestions = result.suggestions;
      editor.review = result.review || null;
      editor.guided = null;
      editor.step = 0;
      editor.setup = "advanced";
      editor.panel = "review";
      this.mark(result.group);
    } catch (error) {
      if (this.editor === editor) editor.error = error.message;
    } finally {
      if (this.editor === editor) { editor.proposing = false; this.renderEditor({focus: true}); }
    }
  }

  guidedPages(group, row) {
    const pinned = row && ["manual", "pinned"].includes(row.mode);
    const seed = row?.mode === "seed";
    const pool = row && this.shelfMode(row) === "pool";
    const template = this.editor.template;
    const trending = template === "trending" || row?.recipe === "trending" || row?.recipe === "new_releases";
    const review = {title: row ? "Review your shelf" : "Review your group", review: true, fields: this.creationReview(group, row)};
    if (row) {
      const media = this.shelfMediaField(group, row);
      if (pinned) return [{title: "Make your collection", fields: media + namedField("Collection name", '<input data-row-name maxlength="100" value="' +
        h(row.name) + '">') + this.manual(row) + this.placement(group, row)}, review];
      const seedControls = choiceCards("Where should recommendations start?", "creation-seed", {
        history: ["Choose from my viewing history", "Curata rotates among eligible watched titles."],
        selected: ["Use a specific title", "Keep the same title as the source for this shelf."],
      }, row.subject || this.editor.seedSpecific ? "selected" : "history", 'data-creation-seed') +
        (row.subject || this.editor.seedSpecific ? actionButton(row.subject?.name || "Choose a movie or series", "subject-pick",
          {kind: "secondary", extra: 'data-key="seed"'}) : "");
      const intention = seed ? seedControls : pool ? this.themePoolControls(row) : trending ?
        '<p class="muted">Curata finds titles from TMDB’s trending lists or recent releases.</p>' +
        choiceCards("Which titles?", "creation-trending", {trending: ["Trending now", "Popular with audiences right now."],
          new_releases: ["Recently released", "Titles from the current release window."]}, row.recipe, 'data-creation-releases') :
        (template === "surprise" || template === "for-you" ? '<p class="muted">' +(template === "surprise" ?
          "Curata can explore across genres, eras and places. You can optionally narrow the subject below." :
          "Curata can draw from viewing history, favourite genres, creators and similar titles. Add an interest if you want to guide the search.") + '</p>' : "") + this.shelfSubject(group, row);
      const ranked = !seed && !pool && !trending;
      return [{title: seed ? "What did you watch?" : pool ? "Choose the themes you want" : trending ? "What’s popular or new?" : "What interests you?", fields: media + intention},
        ...(ranked ? [{title: "Choose how titles are ranked", fields: this.discoveryControls(group, row) +
          this.balanceChoices() + this.mediaControls(group, row) +
          (this.editor.guided.discovery !== "ai" && instructionModes.includes(row.mode) ? shelfInstructionField(row) : "")}] : []),
        {title: "How should your shelf evolve?", fields: this.rotationControls(group, row) + (ranked ? "" : this.mediaControls(group, row))}, review];
    }
    const collection = this.editor.template === "collections" && !group.rows.length;
    if (collection) return [{title: "Name your collection group", fields: namedField("Group name",
      '<input data-group-name maxlength="100" value="' + h(group.name) + '">', "Add the shelves and titles you want to keep after creating the group.")}, review];
    const focus = this.strategyControls(group) || this.interestControls(group) || (group.settings.intent === "trending" ?
      '<p class="muted">This group keeps trending and recent-release subjects. It refreshes the matching titles on your schedule.</p>' :
      '<p class="muted">Curata can explore across eras, genres and places. Choose the kinds of shelves you want and how far they should explore.</p>');
    return [{title: group.settings.intent === "themed" ? "What interest should the group explore?" : "What should Curata recommend?",
      leadFields: this.groupFormat(group), fields: this.mixPanel(group) + focus},
      ...(!trending && group.settings.intent !== "trending" ? [{title: "Choose how titles are ranked", fields: this.discoveryControls(group, null) +
        this.balanceChoices() + this.mediaControls(group, null)}] : []),
      {title: "How should the group evolve?", fields: this.rotationControls(group, null) +
        (!trending && group.settings.intent !== "trending" ? "" : this.mediaControls(group, null))}, review];
  }

  shelfMediaField(group, row) {
    const kinds = group.standalone ? Object.keys(labels.types) : group.settings.media;
    return namedField("Media", '<select data-shelf-media' + (kinds.length === 1 || row.kept_theme ? " disabled" : "") + '>' +
      options(Object.fromEntries(kinds.map(kind => [kind, labels.types[kind]])), row.type) + '</select>');
  }

  async changeShelfMedia(group, row, kind) {
    if (row.kept_theme) throw new Error("Release the saved theme before changing its media type.");
    if (row.type === kind) return false;
    if (!Object.hasOwn(labels.types, kind) || (!group.standalone && !group.settings.media.includes(kind))) {
      throw new Error("Choose a media type the group allows.");
    }
    const editor = this.editor;
    if (!editor.adding) {
      const accepted = await confirmAction("Replace this catalog?",
        "Curata will create a new catalog identity for " + labels.types[kind].toLowerCase() + " and clear the selected titles.",
        "Replace catalog");
      if (this.editor !== editor) return false;
      if (!accepted) {
        this.refreshEditorField(app.querySelector(".studio-dialog [data-shelf-media], .studio-dialog [data-advanced-media]:checked"));
        return false;
      }
    }
    const replacement = {...row, id: makeId("r"), type: kind, items: []};
    delete replacement.subject;
    if (editor.adding) {
      const supports = (id) => this.options.recipes.find(recipe => recipe.id === id)?.types.includes(kind);
      if (!supports(replacement.recipe)) replacement.recipe = "composed";
      if (replacement.pool) replacement.pool = replacement.pool.filter(supports);
      if (replacement.overrides.genres) replacement.overrides.genres = replacement.overrides.genres.filter(
        id => this.options.genres.find(genre => genre.id === id)?.types?.includes(kind) ?? true);
    } else {
      Object.assign(replacement, {recipe: "popular", theme: "", pool: []});
    }
    group.rows[group.rows.indexOf(row)] = replacement;
    if (group.standalone) group.settings.media = [kind];
    if (editor.destination && editor.destination !== "standalone" &&
        !this.draft.groups.find(item => item.id === editor.destination)?.settings.media.includes(kind)) {
      delete editor.destination;
      delete editor.position;
    }
    editor.row = editor.inspect = replacement.id;
    this.searchResults = null;
    return true;
  }

  // P13: Media balance and Include anime. A group sets the default; a shelf inherits it unless it chooses its own.
  mediaControls(group, row) {
    const balances = fields.media_balance.options;
    const groupBalance = group.settings.media_balance ?? this.options.defaults.media_balance ?? "personalized";
    const groupAnime = group.settings.include_anime ?? this.options.defaults.include_anime ?? true;
    const scope = row ? "row" : "group";
    const head = (key, note) => '<div class="setting-head"><span class="field-label">' + fields[key].label + '</span>' +
      shelfSettingOrigin(group, row, key, note) + '</div>';
    const attrs = (key) => 'data-config="' + key + '" data-scope="' + scope + '"';
    const balance = '<div class="field">' + head("media_balance") +
      segmentedChoices(balances, row?.overrides.media_balance ?? groupBalance, "guided-media-balance",
        attrs("media_balance"), "Media balance", row ? groupBalance : undefined) +
      '<small>' + h(fields.media_balance.note) + '</small></div>';
    const anime = row?.overrides.include_anime ?? groupAnime;
    const animeControl = !row ? '<label class="toggle-field"><input type="checkbox" role="switch" data-config="include_anime" data-scope="group"' +
      (anime ? " checked" : "") + '>Include anime' + switchState() + '</label><p class="muted field-note">' + h(fields.include_anime.note) + '</p>' :
      '<div class="field"><div class="guided-media-switch">' + head("include_anime", group.standalone ? "Default" : "Group default") +
      '<label class="toggle-field"><input type="checkbox" role="switch" aria-label="Include anime" ' + attrs("include_anime") +
      (anime ? " checked" : "") + '>' + switchState() + '</label></div><small>' + h(fields.include_anime.note) + '</small></div>';
    return rankingRange(group, row, "title_popularity") +
      '<div class="media-preferences">' + balance + animeControl + '</div>';
  }

  placement(group, row) {
    const groups = this.draft.groups.filter((item) => !item.standalone && item.settings.media.includes(row.type));
    const original = group.standalone ? "standalone" : group.id;
    const value = this.editor?.destination ?? original;
    const destination = groups.find((item) => item.id === value);
    const own = group.standalone ? group.settings : row.schedule || group.settings;
    const note = value === "standalone" ? "Uses an independent schedule. " + policyText(own.policy, own.hours) + "." :
      "Uses the group schedule. " + policyText((destination || group).settings.policy, (destination || group).settings.hours) + "." +
      (group.standalone ? " Curata remembers this shelf’s independent schedule if you move it out later." : "");
    return namedField(this.editor.panel === "advanced" ? "Group" : "Placement",
      '<select data-move-group' + ((row.position_pinned || this.editor.pinAfterMove) ? " disabled" : "") + '>' +
      options({standalone: "On the homepage", ...Object.fromEntries(groups.map((item) => [item.id, item.name]))}, value) +
      '</select>', row.position_pinned || this.editor.pinAfterMove ? "Unpin the position to move this shelf." : note);
  }

  editorPlacement(group, row) {
    const current = group.standalone ? "standalone" : group.id;
    const destination = this.editor.destination ?? current;
    const onPage = destination === "standalone";
    const target = onPage ? this.draft.groups : destination === current ? group.rows :
      this.draft.groups.find(item => item.id === destination)?.rows || [];
    const original = destination !== current ? -1 :
      target.findIndex(item => item.id === (onPage ? group.id : row.id));
    const count = target.length + (original < 0 ? 1 : 0);
    const pinned = Boolean(row.position_pinned || this.editor.pinAfterMove);
    const position = this.editor.position ?? (original >= 0 ? original : onPage && !group.standalone ?
      this.draft.groups.findIndex(item => item.id === group.id) + 1 : count - 1);
    const positions = Array.from({length: count}, (_, index) => {
      const label = (index === 0 ? "First" : index === count - 1 ? "Last" : "Position " + (index + 1)) +
        (onPage ? " on homepage" : " in group");
      const unavailable = index !== original && positionPinned(target[index] || {});
      return '<option value="' + index + '"' + selected(position, index) + (unavailable ? " disabled" : "") + '>' +
        h(label) + (unavailable ? " (pinned)" : "") + '</option>';
    }).join("");
    return '<div class="field-pair">' + this.placement(group, row) +
      namedField("Position", '<select data-editor-position' + (pinned || count < 2 ? " disabled" : "") + '>' + positions + '</select>') +
      '</div><div class="editor-pin">' + icon("pin", 16) + '<div><strong id="editor-pin-label">Pin position</strong>' +
      '<small>Keep this shelf in place when others move.</small></div><label class="setting-switch">' +
      '<input type="checkbox" role="switch" data-editor-pin aria-labelledby="editor-pin-label"' + (pinned ? " checked" : "") +
      '>' + switchState() + '</label></div>';
  }

  shelfFrequency(group, row) {
    const destination = this.editor.destination ?? (group.standalone ? "standalone" : group.id);
    if (destination !== "standalone") return "";
    return group.standalone ? this.frequencyControl(group) : this.frequencyControl({id: row.id, settings: row.schedule || group.settings}, true);
  }

  editorDraft() {
    const editor = this.editor;
    const draft = structuredClone(this.draft);
    const working = structuredClone(editor.group);
    const at = draft.groups.findIndex((group) => group.id === working.id);
    let group = working;
    if (at < 0) draft.groups.push(working);
    else draft.groups[at] = working;
    let row = working.rows.find((item) => item.id === editor.row);
    if (row && editor.destination && editor.destination !== (group.standalone ? "standalone" : group.id)) {
      ({group, row} = this.relocate(draft, working, row.id, editor.destination, editor.standaloneKey ||= makeId("g")));
    }
    if (row && editor.position != null) {
      const list = group.standalone ? draft.groups : group.rows;
      const item = group.standalone ? group : row;
      if (row.position_pinned || !list[editor.position] || positionPinned(list[editor.position])) {
        throw new Error("Choose a position that is not pinned.");
      }
      const before = [...list];
      const movable = list.filter(entry => !positionPinned(entry) && entry !== item);
      const offset = list.slice(0, editor.position).filter(entry => !positionPinned(entry)).length;
      movable.splice(offset, 0, item);
      list.splice(0, list.length, ...movable, ...before.filter(positionPinned));
      preservePositions(before, list);
    }
    if (row && editor.pinAfterMove) row.position_pinned = true;
    if (group.standalone) group.name = row.name.trim() || row.theme || this.recipeName(row.recipe);
    const scope = group.standalone ? {...group.settings, ...row.overrides} : group.settings;
    const discovers = group.rows.some((shelf) => !["manual", "pinned"].includes(shelf.mode));
    if (discovers && group.settings.intent === "themed" && !(scope.genres.length || scope.country || scope.language ||
        scope.keywords.length || scope.year_from || scope.year_to || (group.standalone && row.subject))) {
      throw new Error("Choose an interest or add a genre, country, language, keyword, or release year.");
    }
    if (row?.mode === "pool" && !row.pool?.length) throw new Error("Choose at least one theme for this shelf’s rotation.");
    return {draft, group, row};
  }

  relocate(draft, from, rowId, destination, newKey, position = null) {
    const row = from.rows.find((item) => item.id === rowId);
    const target = draft.groups.find((item) => item.id === destination && !item.standalone);
    if (!row || (destination !== "standalone" && !target?.settings.media.includes(row.type))) {
      throw new Error("Choose a group that allows this shelf’s media type.");
    }
    if (row.position_pinned) throw new Error("Unpin the shelf position before moving it.");
    if (target?.rows.length >= 16) throw new Error("The destination group already has 16 shelves.");
    const pinned = ["pinned", "manual"].includes(row.mode);
    if (target && row.mode === "inherit" && from.settings.behavior === "keep") {
      throw new Error("Pin this shelf’s preview before moving it to keep its titles unchanged.");
    }
    const originalRows = [...from.rows];
    from.rows.splice(from.rows.indexOf(row), 1);
    preservePositions(originalRows, from.rows);
    const at = draft.groups.indexOf(from);
    const originalGroups = [...draft.groups];
    if (from.standalone) {
      row.schedule = {policy: from.settings.policy, hours: from.settings.hours};
      draft.groups.splice(at, 1);
    }
    if (target) {
      const originalTarget = [...target.rows];
      row.overrides = {...Object.fromEntries(this.options.overrides.map((key) => [key, from.settings[key]])), ...row.overrides};
      if (row.mode === "inherit") row.mode = from.settings.behavior;
      target.rows.splice(position ?? target.rows.length, 0, row);
      preservePositions(originalTarget, target.rows);
      preservePositions(originalGroups, draft.groups);
      return {group: target, row};
    }
    const group = {id: newKey, standalone: true, name: row.name || row.theme || this.recipeName(row.recipe),
      settings: {...from.settings, ...(row.schedule || {}), media: [row.type]}, rows: [row]};
    if (pinned) group.settings.policy = "static";
    draft.groups.splice(at + 1, 0, group);
    preservePositions(originalGroups, draft.groups);
    return {group, row};
  }

  async commitEditor() {
    const editor = this.editor;
    if (editor.saving || editor.guidedBusy) return;
    try {
      const {draft, group, row} = this.editorDraft();
      editor.saving = true;
      this.renderEditor();
      await this.cancelEditorJob();
      const saved = await request("/api/draft", {revision: this.revision, draft});
      this.closeEditor(true);
      this.applyDraft(saved);
      this.select(group.id, row?.id);
      notice(editor.adding ? (row ? "Shelf added to your draft." : "Group added to your draft.") : "Changes saved to your draft.");
    } catch (error) {
      if (this.editor !== editor) return;
      editor.saving = false;
      editor.error = error.message;
      this.renderEditor();
    }
  }

  async closeEditor(force = false) {
    if (!this.editor) return;
    if (this.editor.saving && !force) return;
    if (!force && this.editor.dirty && !await confirmAction("Discard editor changes?", "Your homepage draft stays as saved.", "Discard changes")) return;
    this.cancelEditorJob();
    this.editor = null;
    this.searchResults = null;
    this.closePicker();
    const dialog = app.querySelector(".studio-dialog");
    this.unmountRotationExample(dialog);
    dialog?.remove();
    if (!force) this.renderIfOpen();
  }

  async cancelEditorJob() {
    const editor = this.editor;
    if (!editor?.job) return;
    const id = editor.job.id;
    editor.job = null;
    await request("/api/editor-preview/cancel", {id}).catch(() => {});
  }

  async runEditor(action) {
    const editor = this.editor;
    if (editor.saving || editor.guidedBusy) return;
    const version = editor.version;
    if (editor.panel !== "preview") {
      editor.fromPreview = editor.panel;
      if (editor.panel === "guided" || editor.panel === "advanced") editor.setup = editor.panel;
    }
    editor.panel = "preview";
    editor.error = "";
    editor.previewView = action === "simulate" ? "next" : "draft";
    editor.pending = true;
    editor.partial = null;
    this.renderEditor({focus: true});
    const current = () => this.editor === editor && version === editor.version;
    try {
      const {group, row} = this.editorDraft();
      const job = await request("/api/editor-preview", {revision: this.revision, group, row: row?.id, action, prior: editor.previewId});
      if (!current()) {
        await request("/api/editor-preview/cancel", {id: job.id}).catch(() => {});
        return;
      }
      editor.job = job;
      while (current() && editor.job?.id === job.id) {
        const progress = await request("/api/jobs/" + job.id);
        if (!current() || editor.job?.id !== job.id) return;
        if (!busy(progress)) {
          editor.job = null;
          editor.pending = false;
          if (progress.status !== "done") throw new Error(progress.message);
          editor.preview = progress.result;
          editor.previewId = progress.id;
          this.renderEditor();
          return;
        }
        if (progress.result?.partial && progress.result.partial.ready !== editor.partial?.ready) {
          editor.partial = progress.result.partial;
          this.renderEditor();
        }
        const bar = app.querySelector("[data-editor-progress]");
        if (bar) bar.textContent = progress.message;
        await new Promise((resolve) => setTimeout(resolve, 300));
      }
    } catch (error) {
      if (!current()) return;
      editor.pending = false;
      editor.job = null;
      editor.error = error.message;
      this.renderEditor();
    }
  }

  editorPreview() {
    const editor = this.editor, data = editor.preview;
    const current = data?.draft?.groups || [], next = data?.next?.groups || [];
    const view = editor.previewView;
    const narrow = (groups) => editor.inspect ? groups.map((group) => ({...group, rows: group.rows.filter((row) => row.id === editor.inspect)})) : groups;
    const tabs = '<nav class="view-tabs" aria-label="Editor preview state">' + Object.entries({draft: "Proposed", next: "Next rotation", compare: "Compare"}).map(([key, label]) =>
      actionButton(label, "editor-view", {kind: view === key ? "secondary" : "ghost", disabled: key !== "draft" && !next.length,
        extra: 'data-key="' + key + '" aria-pressed="' + (view === key) + '"'})).join("") + '</nav>';
    const active = view === "next" ? next : current;
    const inspected = editor.inspect && next.length && view === "compare";
    const content = inspected ? '<div class="verified-comparison">' + [["Proposed", current], ["Next rotation", next]].map(([label, groups]) =>
      '<section><h3>' + label + '</h3>' + narrow(groups).map((group) => this.previewGroup(group, false, false)).join("") + '</section>').join("") + '</div>' :
      view === "compare" && next.length ? this.comparison(narrow(current), narrow(next), false) :
      narrow(active).map((group) => this.previewGroup(group, false, false)).join("");
    const partial = editor.pending && editor.partial;
    const progressive = partial ? '<div class="studio-provisional"><p class="muted">' + h(partial.ready + " of " + partial.total + " shelves ready · Verifying the preview") +
      '</p>' + narrow(partial.groups).map((group) => this.previewGroup(group, false, false)).join("") + '</div>' : "";
    const rows = (current[0]?.rows.length ? current[0].rows : editor.group.rows);
    const sidebar = '<h3 class="visual-section-title">Inspect shelf</h3><nav class="visual-nav" aria-label="Preview shelves">' +
      navChoice("All shelves", "editor-inspect", "", editor.inspect || "", "layer") + rows.map((row) =>
        navChoice(row.name || this.recipeName(row.recipe), "editor-inspect", row.id, editor.inspect, row.type === "movie" ? "film" : "tv")).join("") +
      '</nav><div data-creation-summary>' + this.creationSummary(editor.group, this.row) +
      '</div><p class="muted">Temporary preview. Publish separately from Homepage Studio.</p>';
    const main = '<div class="actual-preview"><h3>Review &amp; preview</h3><p class="muted">Compare verified results before adding them to your draft.</p>' +
      '<div class="studio-preview-controls">' + tabs + '</div>' +
      (editor.pending ? '<div class="job-line" role="status"><span class="spinner"></span><span data-editor-progress>Preparing preview…</span>' +
        actionButton("Cancel preview", "editor-cancel-preview", {kind: "ghost"}) + '</div>' : '<div class="studio-preview-controls">' +
        actionButton(current.length ? "Regenerate preview" : "Preview", "editor-other", {kind: "secondary", glyph: current.length ? "refresh" : "eye",
          extra: current.length ? 'title="Generate another example using the same settings."' : 'title="Generate a real example of your configuration."'}) +
        actionButton("Simulate next rotation", "editor-simulate", {kind: "secondary", glyph: "clock", disabled: !current.length,
          extra: 'title="See what would change at the next scheduled refresh."'}) + '</div>') + (partial ? progressive : content) + '</div>';
    return visualLayout(sidebar, main);
  }

  async startHome(template) {
    const useHistory = template === "personalized" && this.starterMix &&
      app.querySelector('input[name="starter-format"]:checked')?.value === "history";
    const saved = await request("/api/draft/start", useHistory ?
      {template: "history", mix: this.starterMix.history} : {template});
    this.applyDraft(saved);
    this.selected = {group: this.draft.groups[0]?.id};
    this.render();
    if (template === "personalized") await this.run("draft");
  }

  closePicker() {
    this.picker = null;
    app.querySelector(".builder-picker")?.close();
  }

  builderDialog() {
    let dialog = app.querySelector(".builder-picker");
    if (!dialog) {
      dialog = document.createElement("dialog");
      dialog.className = "builder-dialog builder-picker";
      this.bindDialogHeader(dialog);
      dialog.setAttribute("aria-labelledby", "builder-dialog-title");
      app.append(dialog);
      dialog.addEventListener("close", () => {
        this.picker = null;
        this.unmountRotationExample(dialog);
        dialog.remove();
      }, {once: true});
    }
    return dialog;
  }

  openLibrary(group) {
    if (group?.rows.length >= 16) throw new Error("A group supports up to 16 shelves.");
    this.dialogGroup = group;
    this.libraryState = {simple: true, category: "", query: "", template: "for-you", media: null};
    this.showLibrary();
  }

  showLibrary() {
    const group = this.dialogGroup, selection = this.libraryState;
    const dialog = this.builderDialog();
    const scroll = dialog.querySelector(".shelf-template-list")?.scrollTop || 0;
    const media = group?.settings.media || ["movie", "series"];
    const library = this.options.templates.filter((card) => card.media.some((kind) => media.includes(kind)));
    const categories = Object.fromEntries([...new Set(library.map((card) => card.category))].map((value) => [value, value]));
    const source = selection.simple ? Object.entries(shelfIntentions).flatMap(([id, [name, detail]]) => {
      const card = library.find((entry) => entry.id === id);
      return card ? [{...card, name, detail}] : [];
    }) : library;
    const query = selection.query.trim().toLowerCase();
    const cards = source.filter((card) => (selection.simple || !selection.category || card.category === selection.category) &&
      (!query || (card.name + " " + card.detail + " " + card.category).toLowerCase().includes(query)));
    const card = cards.find((item) => item.id === selection.template) || cards[0];
    selection.template = card?.id || "";
    const glyphs = {"for-you": "layer", watched: "tv", themed: "search", surprise: "compare", trending: "clock", manual: "pin", custom: "sliders"};
    const filter = selection.simple ? "" : namedField("Search templates", '<input type="search" data-library-search value="' +
      h(selection.query) + '" placeholder="Search templates">') + namedField("Category", '<select data-library-filter>' +
      options({"": "All categories", ...categories}, selection.category) + '</select>');
    const nav = selection.simple ? '<nav class="template-grid shelf-template-list" aria-label="Shelf templates">' +
      cards.map(entry => templateTile(entry, selection.template)).join("") + '</nav>' :
      filter + '<nav class="visual-nav shelf-template-list" aria-label="Shelf templates">' + cards.map((entry) =>
      navChoice(entry.name, "library-select", entry.id, selection.template, glyphs[entry.id] || (entry.requires_ai ? "spark" : "film"),
        "", entry.requires_ai, "", entry.requires_ai ? aiFeature(this.profile, "discovery") : "available")).join("") + '</nav>';
    let details = '<p class="muted">No templates match your search.</p>';
    if (card) {
      const kinds = card.media.filter((kind) => media.includes(kind));
      if (!kinds.includes(selection.media)) selection.media = kinds[0];
      const behavior = card.pool?.length ? "pool" : ({fixed: "fixed_themes", pinned: "none", pool: "pool"}[card.mode] || "new_themes");
      const scope = exampleScope(card.settings || {}, selection.media, card.id);
      const [now, next] = rotationRows(card.id, scope, selection.media, behavior,
        {pool: (card.pool || []).map((key) => [key, this.recipeName(key)])});
      const guide = this.rotationExplanation(behavior);
      const disabled = card.requires_ai && (!this.profile.ai_runtime?.configured || aiSoon(this.profile, "discovery"));
      details = '<header class="visual-title"><h3' + (card.requires_ai ? ' class="ai-accent"' : '') + '>' +
        h(card.name) + '</h3><p>' + h(card.detail) + '</p></header>' +
        examplePanel("How this shelf evolves", rotationExample(now, next) + behaviorDetails(guide), guide.summary) +
        '<fieldset class="visual-media"><legend>Media type</legend>' + kinds.map((kind) =>
          '<label><input type="radio" name="shelf-library-media" data-library-media value="' + kind + '"' +
          (selection.media === kind ? ' checked' : '') + '>' + h(labels.types[kind]) + '</label>').join("") + '</fieldset>' +
        (card.requires ? '<p class="muted">' + h(card.requires) + '</p>' : "") +
        (card.id === "watched" ? '<p class="muted">In the editor, choose a rotating watched title or pick a specific seed.</p>' : "") +
        actionButton("Use template", "library-choose", {kind: "primary", disabled,
          extra: 'data-key="' + h(card.id) + '" data-media="' + h(selection.media) + '"'});
    }
    dialog.classList.add("template-picker");
    dialog.classList.toggle("simple-picker", selection.simple);
    dialog.innerHTML = this.header() + '<div class="builder-dialog-heading"><div><h2 id="builder-dialog-title">' +
      (selection.simple ? "Add shelf" : "Shelf templates") + '</h2><p>' +
      (selection.simple ? "Choose a starting point. You can adjust the details next." : "Search the full library of shelf templates.") +
      '</p></div>' + actionButton("Cancel", "dialog-close") +
      '</div>' + visualLayout(nav, details) + '<div class="visual-picker-footer">' +
      actionButton(selection.simple ? "Browse all templates" : "Back to shelf intentions", "library-toggle", {kind: "text-link"}) +
      '<span class="ai-entry' + cls(aiSoon(this.profile, "build"), "ai-unavailable") + '">' +
      actionButton("Build with AI", "library-ai", {kind: "ai-button", glyph: "spark", disabled: aiSoon(this.profile, "build")}) +
      aiBadge(aiSoon(this.profile, "build") ? "coming_soon" : "available") + '</span></div>';
    if (!dialog.open) dialog.showModal();
    this.mountRotationExample(dialog, "shelf:" + selection.simple + ":" + selection.template);
    dialog.querySelector(".shelf-template-list").scrollTop = scroll;
  }

  addTemplate(group, id, type, buildWithAI = false) {
    if (group?.rows.length >= 16) throw new Error("A group supports up to 16 shelves.");
    const card = this.options.templates.find((candidate) => candidate.id === id);
    if (!card || (card.requires_ai && (!this.profile.ai_runtime?.configured || aiSoon(this.profile, "discovery"))) ||
        !card.media.includes(type) || (group && !group.settings.media.includes(type))) return;
    if (buildWithAI && aiSoon(this.profile, "build")) return;
    const row = {...newRow(type), mode: card.mode, recipe: card.recipe, overrides: structuredClone(card.settings || {})};
    if (card.pool) row.pool = [...card.pool];
    if (card.mode === "pool") row.overrides.rotate_names = true;
    if (["shorter", "scifi", "mysteries", "thrillers", "trending"].includes(id)) {
      row.name = id === "trending" ? "Trending " + labels.types[type] : card.name;
    }
    if (id === "manual") row.name = "My Collection";
    const working = group ? structuredClone(group) : {id: makeId("g"), standalone: true, name: row.name || card.name, rows: [],
      settings: {...structuredClone(this.options.defaults), media: [type], target: 10, minimum: 5,
        policy: row.mode === "pinned" ? "static" : "interval", hours: id === "trending" ? 24 : 12,
        intent: {surprise: "discover", "for-you": "for_you", themed: "themed"}[id] || ""}};
    if (id === "themed") {
      row.mode = "dynamic";
    }
    this.closePicker();
    working.rows.push(row);
    this.openEditor(working, row, {adding: true, template: id});
    if (buildWithAI) this.editorMode("ai");
  }

  visibleValue(key, value) {
    const values = Array.isArray(value) ? value : value ? [value] : [];
    if (!values.length) return "Any";
    const type = key === "language" ? "language" : ["country", "region"].includes(key) ? "region" : null;
    return values.map((entry) => {
      if (typeof entry === "object") return entry.name;
      if (type) return new Intl.DisplayNames(["en"], {type}).of(entry) || entry;
      return this.localeNames.get("providers:" + entry) || "Saved service " + entry;
    }).join(", ");
  }

  fieldPicker(key, definition, value, scope, labelId) {
    const topics = key === "keywords";
    return '<div class="field">' + (labelId ? "" : '<span class="field-label">' + h(definition.label) + '</span>') +
      actionButton(topics && !value?.length ? (labelId ? "Search keywords, e.g. time travel" : "Search keywords") : this.visibleValue(key, value), "filter-pick",
        {kind: topics ? "secondary editor-keywords" : "secondary", glyph: topics ? "search" : "", extra: 'data-key="' + key +
        '" data-scope="' + scope + '" aria-label="' + h(definition.label + " · " + this.visibleValue(key, value)) + '"'}) + '</div>';
  }

  searchPicker(key, value, scope, labelId) {
    const {label} = searchableFilters[key];
    const inputId = key + "-search";
    const multi = key === "providers";
    const display = !multi && value ? this.visibleValue(key, value) : "";
    return '<div class="field" data-search-filter="' + key + '" data-scope="' + scope + '">' +
      (labelId ? "" : '<label class="field-label" for="' + inputId + '">' + h(fields[key].label) + '</label>') +
      '<div class="search-picker"><input id="' + inputId + '" type="text" role="combobox" ' +
      (labelId ? 'aria-labelledby="' + labelId + '" ' : '') + 'aria-expanded="false" aria-controls="' + key + '-results" ' +
      'aria-autocomplete="list" autocomplete="off" spellcheck="false" value="' + h(display) + '" placeholder="Search ' + h(label) + '">' +
      '<div class="search-menu" hidden><div id="' + key + '-results" role="listbox" aria-label="' + h(fields[key].label) + ' choices"' +
      (multi ? ' aria-multiselectable="true"' : '') + '></div><p class="muted" role="status"></p></div></div>' +
      (multi ? '<div class="editor-tags" role="group" aria-label="Streaming services" data-selected-services></div>' +
        '<small role="status" data-service-note></small>' : '') + '</div>';
  }

  filterChoices(key, group, row) {
    const {kind} = searchableFilters[key];
    if (kind !== "providers") {
      if (!this.localeChoices.has(kind)) {
        this.localeChoices.set(kind, request("/api/filter-options", {kind}).then(({options}) =>
          options.length ? options : fallbackLocales(kind), () => {
          this.localeChoices.delete(kind);
          return fallbackLocales(kind);
        }));
      }
      return this.localeChoices.get(kind);
    }
    const media = row ? [row.type] : group.settings.media;
    const region = row ? this.shelfSettingValue(group, row, "region") : this.inheritedSetting(group, "region");
    const cache = this.editor.providerChoices ||= new Map();
    const cacheKey = [region, ...media].join(":");
    if (!cache.has(cacheKey)) {
      cache.set(cacheKey, Promise.all(media.map(type => request("/api/filter-options", {kind, media: type, region}))).then(results => {
        for (const {options} of results) {
          for (const {id, name} of options) this.localeNames.set("providers:" + id, name);
        }
        return results[0].options.filter(option => results.every(({options}) => options.some(item => item.id === option.id)));
      }).catch(error => {
        cache.delete(cacheKey);
        throw error;
      }));
    }
    return cache.get(cacheKey);
  }

  bindSearchPicker(picker) {
    const {searchFilter: key, scope} = picker.dataset;
    const {label, empty} = searchableFilters[key];
    const group = this.group, row = scope === "row" ? this.row : null;
    const input = picker.querySelector("input");
    const menu = picker.querySelector(".search-menu");
    const list = menu.querySelector('[role="listbox"]');
    const status = menu.querySelector('[role="status"]');
    const chips = picker.querySelector('[data-selected-services]');
    const serviceNote = picker.querySelector('[data-service-note]');
    const multi = Boolean(chips);
    let refocus = multi && this.editor.focusService;
    if (multi) delete this.editor.focusService;
    let current = row ? this.shelfSettingValue(group, row, key) : group.settings[key];
    current = current ?? (multi ? [] : "");
    if (key === "region" && !current) current = group.settings.region || this.options.defaults.region;
    const display = () => multi || !current ? "" : this.visibleValue(key, current);
    let choices, error = "", pending, matches = [], active = -1, suggested = [];
    const isSelected = (id) => multi ? current.includes(id) : current === id;
    const searchText = (text) => text.toLowerCase().normalize("NFD").replace(/\p{Diacritic}/gu, "").trim();
    const renderChips = () => {
      if (!chips) return;
      const unavailable = choices && current.filter(id => !choices.some(option => option.id === id));
      chips.innerHTML = current.map(id => {
        const name = this.visibleValue("providers", id);
        return '<button type="button" class="genre" aria-pressed="true" data-remove-service="' + h(id) +
          '" data-service="' + h(id) + '" aria-label="Remove ' + h(name) + '">' + icon("check", 14) + h(name) +
          (unavailable?.includes(id) ? " (unavailable)" : "") + '</button>';
      }).join("") + suggested.filter(({id}) => !isSelected(id)).map(({id, name}) => {
        return '<button type="button" aria-pressed="false" data-service="' + h(id) + '"' +
          (current.length >= 12 ? " disabled" : "") + '>' + h(name) + '</button>';
      }).join("");
      serviceNote.textContent = error || (!choices ? "Loading services…" : unavailable.length ?
        "Some saved services are unavailable for this region or media. Choose a different service or remove them." :
        current.length >= 12 ? "Remove a service before adding another." :
        choices.length ? "" : "No services are listed for this region and media.");
    };
    const draw = () => {
      active = -1;
      input.removeAttribute("aria-activedescendant");
      const query = searchText(input.value);
      matches = (choices || []).filter(({id, name}) => searchText(name).includes(query) || String(id).toLowerCase().startsWith(query));
      if (empty && searchText(empty).includes(query)) matches.unshift({id: "", name: empty});
      list.innerHTML = matches.map(({id, name}, index) => '<div id="' + key + '-option-' + index + '" role="option" data-index="' + index +
        '" aria-selected="' + isSelected(id) + '">' + h(name) + (multi && isSelected(id) ? icon("check", 15) : '') + '</div>').join("");
      list.scrollTop = 0;
      status.textContent = error || (!choices ? "Loading " + label + "…" : matches.length ? "" : "No matching " + label + ".");
    };
    const load = () => {
      if (choices || pending) return;
      error = "";
      pending = this.filterChoices(key, group, row).then(options => {
        suggested = options.slice(0, 8);
        choices = [...options].sort((a, b) => a.name.localeCompare(b.name, "en"));
      }, failure => { error = failure.message; }).finally(() => {
        pending = null;
        if (!picker.isConnected) return;
        renderChips();
        if (refocus && menu.hidden) (chips.querySelector('[data-service="' + refocus + '"]') || input).focus();
        refocus = null;
        if (!menu.hidden) draw();
      });
    };
    const open = (clear = true) => {
      if (!menu.hidden) return;
      if (clear) input.value = "";
      const viewport = picker.closest(".advanced-content")?.getBoundingClientRect();
      const control = input.getBoundingClientRect();
      const below = Math.min(innerHeight, viewport?.bottom ?? innerHeight) - control.bottom;
      const above = control.top - Math.max(0, viewport?.top ?? 0);
      const openAbove = below < 244 && above > below;
      menu.toggleAttribute("data-open-above", openAbove);
      menu.style.setProperty("--picker-space", Math.max(30, (openAbove ? above : below) - 14) + "px");
      input.setAttribute("aria-expanded", "true");
      menu.hidden = false;
      load();
      draw();
    };
    const close = () => {
      menu.hidden = true;
      input.value = display();
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
    };
    const choose = ({id}) => {
      if (!multi && current === id) { close(); return; }
      if (multi && current.length >= 12 && !isSelected(id)) {
        status.textContent = "Remove a service before selecting more than 12.";
        return;
      }
      const search = multi && !menu.hidden ? input.value : null;
      current = multi ? isSelected(id) ? current.filter(value => value !== id) : [...current, id] : id;
      if (row) this.writeShelfSetting(group, row, key, current);
      else group.settings[key] = current;
      this.mark(group);
      close();
      if (row || multi || key === "region") {
        if (multi && search === null) this.editor.focusService = id;
        this.renderEditor();
        if (search === null) {
          if (!multi) this.focusShelfSetting(key);
        }
        else {
          const next = app.querySelector("#" + input.id);
          next.focus({preventScroll: true});
          next.value = search;
          next.dispatchEvent(new Event("input"));
        }
      }
    };
    input.value = display();
    renderChips();
    if (multi) load();
    input.addEventListener("focus", () => open());
    input.addEventListener("click", () => open());
    input.addEventListener("input", () => {
      if (menu.hidden) open(false);
      else draw();
    });
    input.addEventListener("blur", close);
    input.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        open();
        if (!matches.length) return;
        list.children[active]?.removeAttribute("data-active");
        active = event.key === "ArrowDown" ? Math.min(active + 1, matches.length - 1) :
          active < 0 ? matches.length - 1 : Math.max(active - 1, 0);
        const option = list.children[active];
        option.setAttribute("data-active", "");
        input.setAttribute("aria-activedescendant", option.id);
        option.scrollIntoView({block: "nearest"});
      } else if (!menu.hidden && (event.key === "Escape" || event.key === "Enter")) {
        event.preventDefault();
        if (event.key === "Escape") {
          close();
          input.select();
        } else if (matches[active] || matches.length === 1) {
          choose(matches[active] || matches[0]);
          if (input.isConnected) input.select();
        }
      }
    });
    menu.addEventListener("mousedown", (event) => {
      if (event.target.closest('[role="option"]')) event.preventDefault();
    });
    menu.addEventListener("click", (event) => {
      const option = event.target.closest('[role="option"]');
      if (option) choose(matches[Number(option.dataset.index)]);
    });
    chips?.addEventListener("click", (event) => {
      const chip = event.target.closest('[data-service]');
      if (chip) choose({id: Number(chip.dataset.service)});
    });
  }

  openFilter(key, scope, kind = fields[key]?.list) {
    const record = scope === "group" ? this.group.settings : scope === "subject" ? this.row : this.row.overrides;
    const multi = key === "keywords";
    const dialog = this.builderDialog();
    const value = scope === "row" ? this.shelfSettingValue(this.group, this.row, key) : record[key];
    const state = {key, kind, scope, value, record, multi, group: this.group, row: this.row, results: []};
    this.picker = state;
    const label = fields[key]?.label || (kind === "seed" ? "Choose a seed title" : kind === "company" ? "Choose a studio" : "Choose a person");
    dialog.innerHTML = '<div class="builder-dialog-heading"><h2 id="builder-dialog-title">' + h(label) + '</h2>' +
      iconButton("close", "Close selection", "dialog-close") + '</div><form class="filter-search" id="filter-search">' +
      '<input type="search" name="query" aria-label="Search ' + h(label.toLowerCase()) + '" placeholder="Search by name">' +
      '<button type="submit" class="btn secondary">Search</button></form><div class="filter-results" aria-live="polite"></div>';
    if (!dialog.open) dialog.showModal();
    if (searchableFilters[key]) this.findFilter("").catch((error) => this.filterError(state, error));
    else this.renderFilter(state);
  }

  filterError(state, error) {
    if (this.picker !== state) return;
    this.renderFilter(state);
    const note = document.createElement("p");
    note.className = "muted";
    note.textContent = error.message;
    app.querySelector(".filter-results").append(note);
  }

  async findFilter(query) {
    const state = this.picker;
    if (!state) return;
    const {key, kind, row, group} = state;
    let results;
    if (kind === "seed") {
      if (query.length < 2) return;
      results = (await request("/api/search", {type: row.type, query})).results.filter((card) => card.id.startsWith("tmdb:"))
        .map((card) => ({id: Number(card.id.slice(5)), name: card.name, detail: card.year}));
    } else if (searchableFilters[key]) {
      results = await this.filterChoices(key, group, row);
      state.all = results;
    } else {
      const media = row?.type || group.settings.media[0];
      ({options: results} = await request("/api/filter-options", {kind, media, region: row?.overrides.region || group.settings.region, query}));
    }
    if (this.picker !== state) return;
    state.results = state.all ? results.filter((item) => item.name.toLowerCase().includes(query.toLowerCase())) : results;
    this.renderFilter(state);
  }

  renderFilter(state) {
    const {value: saved, key, results, multi} = state;
    const items = multi ? (saved || []) : saved ? [saved] : [];
    app.querySelector(".filter-results").innerHTML = (items.length ? '<div class="filter-chips">' + items.map((item, index) =>
      actionButton((key === "subject" ? item.name : this.visibleValue(key, item)) + ' ×', "filter-remove", {kind: "small secondary",
        extra: 'data-key="' + index + '"'})).join("") + '</div>' : '') + results.slice(0, 100).map((item, index) =>
        actionButton(item.name + (item.detail ? ' · ' + item.detail : ''), "filter-choose", {kind: "secondary",
          extra: 'data-key="' + index + '"'})).join("") + (results.length ? '' : '<p class="muted">Search by name to find an option.</p>');
  }

  chooseFilter(index, remove = false) {
    const state = this.picker;
    const {key, scope, record, multi, group, row, results} = state;
    let value = state.value;
    if (remove) {
      value = multi ? value.filter((_, i) => i !== index) : key === "subject" ? undefined : "";
    } else {
      const item = results[index];
      const picked = ["keywords", "subject"].includes(key) ? {id: item.id, name: item.name} : item.id;
      if (!multi) value = picked;
      else if (!(value || []).some((entry) => (entry.id ?? entry) === item.id)) value = [...(value || []), picked];
    }
    if (scope === "row") this.writeShelfSetting(group, row, key, value);
    else if (value === undefined) delete record[key];
    else record[key] = value;
    state.value = value;
    this.mark(group);
    if (multi) this.renderFilter(this.picker);
    else this.closePicker();
    this.renderEditor();
  }

  reorder(list, from, to) {
    if (from === to || from < 0 || to < 0 || to >= list.length || positionPinned(list[from])) return;
    const original = [...list];
    list.splice(to, 0, ...list.splice(from, 1));
    preservePositions(original, list);
    this.mark();
    if (this.editor) this.renderEditor();
    else this.render();
  }

  async moveRow(from, destination, id, position = null) {
    const target = this.draft.groups.find((g) => g.id === destination && !g.standalone);
    const row = from.rows.find((item) => item.id === id);
    if (!row) return;
    const schedule = target?.settings || row.schedule || from.settings;
    const message = target ? "This shelf will use the schedule for " + target.name + ". " : "This shelf will have its own schedule. ";
    if (!await confirmAction("Move this shelf?", message + policyText(schedule.policy, schedule.hours) + ".", "Move shelf")) return;
    await this.checkMixRemoval(from, id);
    const moved = this.relocate(this.draft, from, id, destination, makeId("g"), position);
    this.mark(from);
    this.mark(moved.group);
    this.select(moved.group.id, moved.row.id);
  }

  async checkMixRemoval(group, id) {
    if (!group.theme_mix) return;
    const remaining = group.rows.filter(row => row.id !== id);
    const result = await request("/api/draft/theme-mix", {group: {...group, rows: remaining}});
    if (result.error || result.conflict) throw new Error("Adjust the shelf mix in Discovery first. " + (result.error || result.conflict));
  }

  async structureAction(group, rowId, action) {
    if (!group) return;
    const row = group.rows.find((item) => item.id === rowId);
    const top = !row || group.standalone;
    const list = top ? this.draft.groups : group.rows;
    const index = list.indexOf(top ? group : row);
    if (action === "pin" && row) {
      if (row.position_pinned) delete row.position_pinned;
      else row.position_pinned = true;
      this.mark(group);
      this.render();
      return;
    }
    if (action === "up" || action === "down") {
      const step = action === "up" ? -1 : 1;
      let target = index + step;
      while (positionPinned(list[target])) target += step;
      this.reorder(list, index, target);
      return;
    }
    const original = [...list];
    if (action === "remove") {
      const target = row ? "shelf" : "group";
      if (!await confirmAction("Remove this " + target + "?", "This will remove the " + target + " from the draft.", "Remove " + target)) return;
      if (!top) await this.checkMixRemoval(group, rowId);
      list.splice(index, 1);
    } else {
      const copy = structuredClone(top ? group : row);
      delete copy.position_pinned;
      copy.id = makeId(top ? "g" : "r");
      copy.name = (copy.name ? copy.name + " copy" : "Shelf copy").slice(0, 100);
      if (top) for (const shelf of copy.rows) {
        shelf.id = makeId("r");
        delete shelf.position_pinned;
      }
      if (copy.standalone) copy.rows[0].name = copy.name;
      list.splice(index + 1, 0, copy);
    }
    preservePositions(original, list);
    this.mark(group);
    this.render();
  }

  async save() {
    if (!this.dirty) return;
    const edits = this.edits;
    const result = await request("/api/draft", {revision: this.revision, draft: this.draft});
    if (edits !== this.edits) {
      this.revision = result.revision;
      this.saved = result.saved;
      return;
    }
    this.applyDraft(result);
    this.renderIfOpen();
    notice("Draft saved.");
  }

  // 0.13: the only Studio action that sends an AI request. Opening Studio and normal previews never do.
  async experimentalPreview() {
    const ai = this.profile.experimental_ai;
    if (!ai?.ready) throw new Error("Choose Experimental AI Discovery in Integrations and save an OpenRouter key first.");
    const money = (value) => "$" + Number(value || 0).toFixed(3);
    const used = "This month: " + money(ai.month_spent_usd) + " of your " + money(ai.budget_usd) + " budget.";
    if (!await confirmAction("Generate an experimental AI preview?",
      "Curata sends one request to " + ai.label + " for your experimental shelf (about " + money(ai.typical_usd) +
      ", at most " + money(ai.max_usd) + "). " + used + " The result is a private preview; your published homepage " +
      "does not change.", "Generate AI preview")) return;
    await this.run("experimental");
  }

  async run(action, group = null, row = null) {
    await this.save();
    if (this.dirty) throw new Error("The draft changed while saving. Generate a preview after saving the latest edits.");
    if (busy(this.job)) return;
    if ((action === "simulate" || action === "regenerate") &&
        (!this.preview.draft || this.previewRevision !== this.revision)) {
      await this.run("draft");
      this.followUp = [action, group, row];
      return;
    }
    if (action === "draft" || action === "experimental") this.view = "draft";
    this.job = await request("/api/preview", {action, revision: this.revision, group, row});
    this.job.revision = this.revision;
    this.afterView = action === "draft" || action === "experimental" ? "draft" : "next";
    this.selectedSnapshot = "auto";
    this.renderIfOpen();
    this.watch();
  }

  watch() {
    clearTimeout(this.timer);
    if (!busy(this.job)) return;
    const id = this.job.id;
    this.timer = setTimeout(async () => {
      if (id !== this.job?.id) return;
      try {
        const progress = await request("/api/jobs/" + id);
        if (this.destroyed || id !== this.job?.id) return;
        this.job = progress;
        if (progress.status === "done") {
          if (progress.revision === this.revision) {
            this.preview = progress.result || {};
            this.previewRevision = progress.revision;
            this.previewId = progress.id;
            // A background preview can finish while the owner is browsing past recommendations.
            if (this.view !== "history") this.view = this.afterView || this.view;
          }
          this.renderIfOpen();
          await this.refreshPublication();
          if (this.followUp) {
            const pending = this.followUp;
            this.followUp = null;
            await this.run(...pending);
          }
        } else if (progress.status === "failed") {
          this.followUp = null;
          this.renderIfOpen();
          notice(progress.message, true);
        } else {
          const statusNode = app.querySelector("#job-status");
          if (statusNode) statusNode.innerHTML = this.jobStatus();
          this.watch();
        }
      } catch (error) {
        this.job = null;
        this.followUp = null;
        this.renderIfOpen();
        notice(error.message, true);
      }
    }, 650);
  }

  renderIfOpen() {
    if (!this.destroyed && app.querySelector(".workbench") && !app.querySelector("dialog[open]")) this.render();
  }

  click(event) {
    const el = event.target.closest("[data-builder], [data-action^='builder-']");
    if (!el) return;
    const menu = el.closest(".structure-menu[open]");
    if (menu) this.closeStructureMenu(menu, true);
    const action = el.dataset.builder || el.dataset.action.slice(8);
    const {group: groupId, row: rowId, key} = el.dataset;
    const group = this.group, row = this.row;
    const target = this.draft.groups.find((g) => g.id === groupId);
    const act = {
      "title-details": () => this.showTitle(el),
      "saved-feedback": () => openFeedback(menu?.querySelector("summary") || el, request, () => this.feedbackChanged()),
      "shelf-expand": () => this.toggleShelf(key, true),
      "shelf-collapse": () => this.toggleShelf(key, false),
      "add-group": () => this.openGroupPicker(),
      "group-template-select": () => {
        this.groupChoice = key;
        this.showGroupPicker();
        app.querySelector('[data-builder=group-template-select][aria-pressed=true]')?.focus();
      },
      "group-template": () => this.groupTemplate(key),
      "add-row": () => this.openLibrary(target),
      "add-standalone": () => this.openLibrary(null),
      "start": () => this.startHome(key),
      "library-toggle": () => {
        this.libraryState.simple = !this.libraryState.simple;
        this.libraryState.category = this.libraryState.query = "";
        this.showLibrary();
        app.querySelector("[data-library-search], [data-builder=library-select][aria-pressed=true]")?.focus();
      },
      "library-select": () => {
        this.libraryState.template = key;
        this.showLibrary();
        app.querySelector('[data-builder=library-select][aria-pressed=true]')?.focus();
      },
      "library-choose": () => this.addTemplate(this.dialogGroup, key, el.dataset.media),
      "library-ai": () => this.addTemplate(this.dialogGroup, "custom", this.libraryState.media || this.dialogGroup?.settings.media[0] || "movie", true),
      "dialog-close": () => this.closePicker(),
      "editor-close": () => this.closeEditor(),
      "editor-shelf": async () => {
        const parent = this.draft.groups.find(item => item.id === group.id);
        const shelf = parent?.rows.find(item => item.id === rowId);
        if (!shelf || row) return;
        await this.closeEditor();
        if (!this.editor && !this.destroyed) this.openEditor(parent, shelf);
      },
      "method-select": () => {
        if (key === "ai" && aiSoon(this.profile, "build")) return;
        this.editor.method = key;
        this.renderEditor();
        app.querySelector('[data-builder=method-select][aria-pressed=true]')?.focus();
      },
      "editor-mode": () => this.editorMode(key),
      "advanced-category": () => {
        if (key === "ai") return;
        this.editor.category = key;
        this.renderEditor({resetScroll: true});
        const target = el.dataset.settingLink;
        if (target) this.focusShelfSetting(target);
        else app.querySelector('.advanced-tabs [data-builder=advanced-category][aria-pressed=true]')?.focus({preventScroll: true});
      },
      "editor-step": () => {
        if (Number(key) > this.editor.farthest) return;
        this.editor.step = Number(key);
        this.editor.error = "";
        this.renderEditor({focus: true});
      },
      "editor-prompt": () => {
        this.editor.prompt = examplePrompts[row ? "shelf" : "group"][Number(key)];
        this.renderEditor();
        app.querySelector('[data-creation-prompt]')?.focus();
      },
      "editor-propose": () => this.proposeConfiguration(),
      "editor-review": () => {
        try {
          this.editorDraft();
          this.editor.panel = "review";
          this.editor.error = "";
        } catch (error) { this.editor.error = error.message; }
        this.renderEditor({focus: true});
      },
      "editor-next": () => {
        const needsInterest = row && ["themed", "fixed"].includes(this.editor.template) && !this.subjectLabels(group, row).length;
        const needsTitle = row && ((row.mode === "seed" && this.editor.seedSpecific) || ["actor", "director", "studio"].includes(row.recipe)) && !row.subject;
        const needsPool = row?.mode === "pool" && !row.pool?.length;
        if ((this.editor.step === 0 && (needsInterest || needsTitle)) || needsPool) {
          this.editor.error = needsPool ? "Choose at least one theme for this shelf’s rotation." : needsTitle ? "Choose a title or a subject to continue." : "Choose a subject for this shelf to continue.";
          this.renderEditor();
          return;
        }
        this.editor.error = "";
        this.editor.step++;
        this.editor.farthest = Math.max(this.editor.farthest, this.editor.step);
        this.renderEditor({focus: true});
      },
      "editor-back": () => {
        if (this.editor.panel === "preview") this.editor.panel = this.editor.fromPreview || this.editor.setup;
        else if (this.editor.panel === "review") this.editor.panel = this.editor.setup;
        else this.editor.step--;
        this.renderEditor({focus: true});
      },
      "editor-commit": () => this.commitEditor(),
      "apply-suggestion": () => {
        const suggestion = this.editor.suggestions.find((option) => option.id === key);
        const changes = suggestion.settings;
        if (changes.exclude_genres) {
          const scope = row ? row.overrides : group.settings;
          const genres = [...new Set([...(scope.exclude_genres ?? group.settings.exclude_genres), ...changes.exclude_genres])];
          const limit = this.options.genre_limit;
          if (genres.length > limit) throw new Error(`Remove one of the ${limit} excluded genres before adding this suggestion.`);
          scope.exclude_genres = genres;
        } else {
          Object.assign(group.settings.strategy_preferences, changes.strategy_preferences);
        }
        this.mark(group);
        this.renderEditor();
      },
      "editor-preview": () => this.runEditor("draft"),
      "editor-simulate": () => this.runEditor("simulate"),
      "editor-other": () => this.runEditor(this.editor.previewId ? "regenerate" : "draft"),
      "editor-view": () => { this.editor.previewView = key; this.renderEditor(); },
      "editor-inspect": () => {
        this.editor.inspect = key || null;
        this.renderEditor();
        app.querySelector('[data-builder=editor-inspect][aria-pressed=true]')?.focus();
      },
      "editor-cancel-preview": async () => {
        this.editor.version++;
        this.editor.pending = false;
        await this.cancelEditorJob();
        this.renderEditor();
      },
      "filter-pick": () => this.openFilter(key, el.dataset.scope),
      "subject-pick": () => this.openFilter("subject", "subject", key),
      "creation-subject": () => {
        if (row.recipe !== key) delete row.subject;
        row.recipe = key;
        row.mode = "fixed";
        this.details.add("creation-subject");
        this.mark(group);
        this.renderEditor();
        this.openFilter("subject", "subject", key === "studio" ? "company" : "person");
      },
      "creation-clear-subject": () => {
        delete row.subject;
        row.recipe = "composed";
        row.mode = this.editor.template === "fixed" ? "fixed" : "dynamic";
        this.mark(group);
        this.renderEditor();
      },
      "creation-anime": () => {
        row.overrides.genres = [16];
        row.overrides.language = "ja";
        this.mark(group);
        this.renderEditor();
      },
      "filter-choose": () => this.chooseFilter(Number(key)),
      "filter-remove": () => this.chooseFilter(Number(key), true),
      "reset-section": () => {
        if (!row || this.editor.category !== key) return;
        for (const setting of this.sectionOverrides(row, key)) delete row.overrides[setting];
        this.mark(group);
        this.renderEditor();
        app.querySelector(".studio-dialog .advanced-content")?.focus();
      },
      "reset-overrides": () => {
        for (const key of this.visibleOverrideKeys(row)) delete row.overrides[key];
        this.mark(group);
        this.renderEditor();
      },
      "keep-setting": () => {
        if (!row || group.standalone || !this.options.overrides.includes(key) || key === "engine") return;
        row.overrides[key] = structuredClone(this.inheritedSetting(group, key));
        this.mark(group);
        this.renderEditor();
        this.focusShelfSetting(key);
      },
      "reset-setting": () => {          // 0.13.1: remove one shelf override; the shelf inherits the group value again
        delete row.overrides[key];
        this.mark(group);
        this.renderEditor();
        this.focusShelfSetting(key);
      },
      "reset-ai-instruction": () => { delete row.overrides.instruction; this.mark(group); this.renderEditor(); },
      "pool-remove": () => {
        row.pool = this.shelfPool(row).filter((entry) => entry !== key);
        row.mode = "pool";
        this.mark(group);
        this.renderEditor();
      },
      "title-up": () => { const from = Number(el.dataset.index); this.reorder(row.items, from, from - 1); },
      "title-down": () => { const from = Number(el.dataset.index); this.reorder(row.items, from, from + 1); },
      "select-group": () => this.openEditor(target, null),
      "mix-mode": () => {
        if ((key === "custom") === Boolean(group.theme_mix)) return;
        if (key === "custom") {
          group.theme_mix = this.editor.previousMix || {};
          if (this.editor.previousMedia) group.theme_media = this.editor.previousMedia;
        } else {
          this.editor.previousMix = group.theme_mix;
          this.editor.previousMedia = group.theme_media;
          delete group.theme_mix;
          delete group.theme_media;
        }
        this.mark(group);
        this.renderEditor();
        app.querySelector('.mix-tabs [aria-pressed="true"]')?.focus({preventScroll: true});
      },
      "mix-suggest": () => this.loadMix(true, "suggest"),
      "mix-step": () => this.changeMix(key, Number(el.dataset.delta)),
      "keep-theme": () => this.keepTheme(target, rowId),
      "release-theme": () => this.releaseTheme(),
      "select-row": () => this.openEditor(target, target.rows.find((item) => item.id === rowId)),
      "structure-duplicate": () => this.structureAction(target, rowId, "duplicate"),
      "structure-pin": () => this.structureAction(target, rowId, "pin"),
      "structure-remove": () => this.structureAction(target, rowId, "remove"),
      "structure-up": () => this.structureAction(target, rowId, "up"),
      "structure-down": () => this.structureAction(target, rowId, "down"),
      "collapse": () => { if (!this.folded.delete(groupId)) this.folded.add(groupId); this.render(); },
      "collapse-all": () => {
        const groups = this.draft.groups.filter(item => !item.standalone);
        this.folded = groups.every(item => this.folded.has(item.id)) ? new Set() : new Set(groups.map(item => item.id));
        this.render();
        app.querySelector('[data-builder="collapse-all"]')?.focus({preventScroll: true});
      },
      "mobile": () => {
        this.mobile = key;
        this.render();
        app.querySelector('.workbench [data-action="builder-mobile"][data-key="' +
          (key === "structure" ? "preview" : "structure") + '"]')?.focus({preventScroll: true});
      },
      "history-refresh": () => this.history?.refresh(),
      "view": async () => {
        this.view = key;
        this.render();
        if (key === "history") {
          app.querySelector('.view-tabs [data-key="history"]')?.focus({preventScroll:true});
          return this.history.refresh();
        }
        if (key === "published" || key === "next" || key === "compare") {
          this.published = await request("/api/snapshots");
          this.renderIfOpen();
        }
      },
      "save": () => this.save(),
      "generate": () => this.run("draft"),          // always the entire saved draft, whatever is selected
      "compare-p16": async () => {
        if (this.profile.discovery_comparison !== true) return;
        if (this.dirty) throw new Error("Save your homepage draft before comparing it.");
        const {compareDiscovery} = await import("./review.js");
        compareDiscovery(app, this.revision, this.profile, () => this.renderIfOpen());
      },
      "experimental": () => this.experimentalPreview(),
      "publish": () => this.publicationAction("publish"),
      "prepare": () => this.publicationAction("prepare"),
      "rotate": () => this.publicationAction("rotate", groupId),
      "rollback": () => this.publicationAction("rollback"),
      "reconcile": () => this.publicationAction("reconcile"),
      "abandon": () => this.publicationAction("abandon"),
      "simulate": () => this.run("simulate"),
      "starter": () => this.loadDraft("starter"),
      "restore-draft": () => this.loadDraft("restore", Number(key)),
      "import": () => this.loadDraft("import"),
      "pin-preview": () => {
        const snapshot = this.editor.preview?.draft || this.preview.draft || {groups: this.published.groups};
        const current = snapshot.groups.find((g) => g.id === group.id)?.rows.find((r) => r.id === row.id);
        if (!current?.items.length) throw new Error("Generate this catalog before pinning a snapshot.");
        row.items = structuredClone(current.items);
        row.theme = current.name.slice(0, 160);
        this.mark(group);
        this.renderEditor();
      },
      "remove-title": () => {
        row.items = row.items.filter((i) => i.id !== el.dataset.id);
        if (!row.items.length) row.theme = "";
        this.mark(group);
        this.renderEditor();
      },
      "add-title": () => {
        const card = this.searchResults.items[Number(el.dataset.index)];
        if (!row.items.some((item) => item.id === card.id)) row.items.push(card);
        this.mark(group);
        this.renderEditor();
      },
      "toggle-genre": () => {
        const shelf = el.dataset.scope === "row";
        const current = shelf ? this.shelfSettingValue(group, row, key) : group.settings[key];
        const id = Number(el.dataset.genreId);
        const value = current.includes(id) ? current.filter(item => item !== id) : [...current, id];
        if (value.length > this.options.genre_limit) return;
        if (shelf) this.writeShelfSetting(group, row, key, value);
        else group.settings[key] = value;
        this.mark(group);
        this.renderEditor();
        const field = app.querySelector('.studio-dialog [data-setting="' + key + '"]');
        (field?.querySelector('[data-genre-id="' + id + '"]') || field?.querySelector('select'))?.focus();
      },
      "remove-genre": () => {
        const shelf = el.dataset.scope === "row";
        const current = shelf ? this.shelfSettingValue(group, row, key) : group.settings[key];
        const value = current.filter((id) => id !== Number(el.dataset.genreId));
        if (shelf) this.writeShelfSetting(group, row, key, value);
        else group.settings[key] = value;
        this.mark(group);
        this.renderEditor();
      },
    }[action];
    if (act) withButton(el, act).catch((error) => notice(error.message, true));
  }

  async loadDraft(name, backup = null) {
    const restoring = name === "restore";
    if (name !== "import") {
      if (busy(this.job)) throw new Error("Wait for the current preview to finish.");
      const title = restoring ? "Restore this draft backup?" : "Reset to Curata’s recommended homepage?";
      const detail = restoring ? "Curata will restore revision " + backup + " as a new draft." :
        "Curata will load the ten-shelf Personalized Experience with the recommended rotation and discovery settings.";
      if (!await confirmAction(title, detail + " Your current draft will be backed up, including any unsaved changes.",
        restoring ? "Restore backup" : "Reset draft")) return;
      await this.save();
      if (this.dirty) throw new Error("Save your latest draft edits before continuing.");
    }
    const result = await request("/api/draft/" + name, {revision: this.revision, confirmed: true, backup});
    this.applyDraft(result);
    this.preview = {};
    this.view = "draft";
    this.folded.clear();
    this.selected = {group: this.draft.groups[0]?.id};
    this.render();
    if (this.draft.groups.length) await this.run("draft");
  }

  input(event) {
    const el = event.target, group = this.group, row = this.row;
    if (el.matches('.discovery-card input[type="range"], .ranking-range input')) el.style.setProperty("--range-fill", el.value + "%");
    if (el.matches('.ranking-range input')) {
      el.setAttribute("aria-valuetext", rankingValue(el.dataset.config, Number(el.value)));
      el.closest(".ranking-range").querySelector("output").value = el.value;
    }
    if (el.matches("[data-library-search]")) {
      const start = el.selectionStart, end = el.selectionEnd;
      this.libraryState.query = el.value;
      this.showLibrary();
      const field = app.querySelector("[data-library-search]");
      field.focus();
      field.setSelectionRange(start, end);
      return;
    }
    if (this.editor && el.matches("[data-creation-prompt]")) this.editor.prompt = el.value;
    if (group && el.matches("[data-group-name]")) {
      group.name = el.value;
      this.mark(group);
    }
    if (row && el.matches("[data-row-name]")) {
      row.name = el.value;
      this.mark(group);
    }
    if (row && el.matches("[data-ai-instruction]")) {
      row.overrides.instruction = el.value;
      this.mark(group);
    }
    if (group && el.matches("[data-ai-group-instruction]")) {
      group.settings.instruction = el.value;
      this.mark(group);
    }
    if (this.editor && el.matches("[data-row-name], [data-group-name]")) {
      const summary = app.querySelector("[data-creation-summary]");
      if (summary) summary.innerHTML = this.creationSummary(group, row);
      const tag = app.querySelector(".editor-tag");
      if (tag) tag.title = tag.textContent = row ? this.discoveryShelfName(group, row) : group.name;
      const title = row && app.querySelector(".studio-dialog .editor-shelf h5");
      if (title) {
        const snapshot = this.editor.preview?.draft || this.preview.draft;
        const previous = snapshot?.groups?.find(item => item.id === group.id)?.rows.find(item => item.id === row.id && item.type === row.type);
        title.textContent = this.editorShelfName(group, row, previous);
      }
    }
  }

  async change(event) {
    const el = event.target, group = this.group, row = this.row;
    try {
      if (el.matches("[data-mix-add]")) {
        if (el.value) this.changeMix(el.value, 1);
        return;
      }
      if (el.matches("[data-mix-media]")) {
        const id = el.dataset.mixMedia;
        this.setMixMedia(id, el.value);
        this.editor.mixHint = "";
        this.mark(group);
        this.loadMix(false, id + "-media");
        return;
      }
      if (el.matches("[data-mix-formats]")) {
        const original = this.draft.groups.find(g => g.id === group.id)?.rows || [];
        const fresh = group.rows.filter(r => this.editor.newMixIds.includes(r.id) && !original.some(old => old.id === r.id));
        const count = Number(el.value);
        for (let i = 0; i < fresh.length; i++) {
          const movie = Math.ceil((i + 1) * count / fresh.length) > Math.ceil(i * count / fresh.length);
          const type = movie ? "movie" : "series";
          if (type !== fresh[i].type) Object.assign(fresh[i], {type, id: makeId("r")});
        }
        this.mark(group);
        this.loadMix(false, "formats");
        return;
      }
      if (el.matches("[data-browser-interest]")) {
        this.groupInterest = el.value;
        this.showGroupPicker();
        app.querySelector("[data-browser-interest]")?.focus();
        return;
      }
      if (el.matches("[data-library-media], [data-library-filter]")) {
        const key = el.matches("[data-library-media]") ? "media" : "category";
        this.libraryState[key] = el.value;
        this.showLibrary();
        app.querySelector(key === "media" ? "[data-library-media]:checked" : "[data-library-filter]")?.focus();
        return;
      }
      if (el.matches("[data-snapshot-choice]")) { this.selectedSnapshot = el.value; this.render(); return; }
      if (!this.editor || !el.closest(".studio-edit")) return;
      if (el.matches(".advanced-category-select")) {
        if (el.value === "ai") { this.renderEditor(); return; }
        this.editor.category = el.value;
        this.renderEditor({resetScroll: true});
        app.querySelector(".advanced-category-select")?.focus({preventScroll: true});
        return;
      }
      if (el.matches("[data-guided-choice]")) {
        await this.updateGuided({[el.dataset.guidedChoice]: el.type === "checkbox" ? el.checked : el.value});
        return;
      } else if (el.matches("[data-creation-ai-usage]")) {
        this.editor.usage = el.value;
        this.renderEditor();
        app.querySelector("[data-creation-ai-usage]:checked")?.focus();
        return;
      } else if (el.matches("[data-strategy]")) {
        if (el.value !== "balanced") group.settings.strategy_preferences[el.dataset.strategy] = el.value;
        else delete group.settings.strategy_preferences[el.dataset.strategy];
      } else if (el.matches("[data-shelf-media], [data-advanced-media]")) {
        if (!await this.changeShelfMedia(group, row, el.value)) return;
      } else if (el.matches("[data-creation-seed]")) {
        this.editor.seedSpecific = el.value === "selected";
        if (!this.editor.seedSpecific) delete row.subject;
      } else if (el.matches("[data-creation-releases]")) {
        row.recipe = el.value;
        row.name = "";
      } else if (el.matches("[data-creation-rotation]")) {
        if (!row) { await this.updateGuided({rotation: el.value}); return; }
        const selected = el.value;
        if (selected === "none") {
          this.editor.activePolicy = group.settings.policy;
          group.settings.policy = "static";
        } else {
          if (group.settings.policy === "static" && group.standalone) group.settings.policy = this.editor.activePolicy || "interval";
          if (row.mode !== "seed") {
            const pool = this.shelfPool(row);
            if (pool.length) this.editor.previousPool = [...pool];
            if (selected === "pool") row.pool = this.editor.previousPool || [];
            else delete row.pool;
            row.mode = selected === "fixed_themes" ? "fixed" : selected === "pool" ? "pool" : "dynamic";
            row.overrides.rotate_names = selected !== "fixed_themes";
          }
        }
      } else if (el.matches("[data-interest]")) {
        this.editor.interest = el.value;
        const preset = this.options.group_interests[el.value];
        if (preset) {
          const settings = row && !group.standalone ? row.overrides : group.settings;
          Object.assign(settings, {genres: [], language: "", country: ""}, structuredClone(preset.settings));
          if (!row && preset.media && this.editor.newGroup && group.rows.some((item) => !preset.media.includes(item.type))) {
            group.settings.media = [...preset.media];
            group.rows = group.rows.map((item, index) => preset.media.includes(item.type) ? item : newRow(preset.media[index % preset.media.length]));
          }
        }
      } else if (el.matches("[data-frequency]")) {
        const value = el.value;
        const own = el.dataset.frequency === "schedule";
        const settings = own ? (row.schedule ||= {policy: group.settings.policy, hours: group.settings.hours}) : group.settings;
        const id = own ? row.id : group.id;
        settings.policy = value === "static" || value === "manual" ? value : "interval";
        if (value === "custom") this.customFrequency.add(id);
        else {
          this.customFrequency.delete(id);
          if (settings.policy === "interval") settings.hours = Number(value);
        }
      } else if (el.matches("[data-config]")) {
        const key = el.dataset.config;
        const record = el.dataset.scope === "schedule" ? (row.schedule ||= {policy: "interval", hours: group.settings.hours}) :
          el.dataset.scope === "row" ? row.overrides : group.settings;
        if (!el.checkValidity()) { el.reportValidity(); return; }
        let value = el.value;
        if (el.type === "checkbox") value = el.checked;
        if (el.type === "number" || el.type === "range") value = el.value === "" && el.hasAttribute("data-nullable") ? null : Number(el.value);
        if (key === "hours") {
          value = intervalHours(value, this.options.interval);
          el.value = intervalText(value);
        }
        if (el.dataset.genre) {
          if (!value) return;
          value = [...new Set([...(record[key] ?? group.settings[key] ?? []), Number(value)])];
        }
        if (fields[key]?.type === "ids") value = value.split(",").map((part) => part.trim()).filter(Boolean).map(Number);
        if (key === "language") value = value.toLowerCase().trim();
        if (key === "country" || key === "region") value = value.toUpperCase().trim();
        if (el.dataset.scope === "row") this.writeShelfSetting(group, row, key, value,
          key === "engine" ? el.dataset.defaultValue : undefined);
        else record[key] = value;
      } else if (el.matches("[data-media]")) {
        const media = el.value.split(",");
        if (group.rows.some((r) => !media.includes(r.type))) {
          if (!this.editor.newGroup) throw new Error("Move or replace shelves using the type you want to remove.");
          group.rows = group.rows.map((r, index) => {
            if (media.includes(r.type)) return r;
            const type = media[index % media.length];
            const supports = this.options.recipes.find((recipe) => recipe.id === r.recipe)?.types.includes(type);
            const next = {...r, id: makeId("r"), type, items: [], recipe: supports ? r.recipe : "composed"};
            if (r.recipe === "trending" || r.recipe === "new_releases") next.name = (r.recipe === "trending" ? "Trending " : "Recently Released ") + labels.types[type];
            delete next.subject;
            return next;
          });
        }
        group.settings.media = media;
        if (media.length === 1) {
          delete group.theme_media;
          delete this.editor.previousMedia;
        }
      } else if (el.matches("[data-row-count]")) {
        if (!el.checkValidity()) { el.reportValidity(); return; }
        const size = Math.max(0, Math.min(16, Number(el.value)));
        if (group.theme_mix && group.rows.slice(size).some(r => r.mode !== "inherit" || r.name || r.theme ||
            r.recipe !== "composed" || r.schedule || r.items.length || Object.keys(r.overrides).length)) {
          throw new Error("This would remove a customized shelf. Move it above the shelves you want to remove first.");
        }
        if (group.rows.slice(size).some(positionPinned)) throw new Error("Unpin the shelves you want to remove, or remove them individually.");
        const removed = group.rows.length - size;
        if (removed > 0 && !await confirmAction("Reduce the row count?",
          (removed === 1 ? "The last catalog" : "The last " + removed + " catalogs") +
          " in this group will be removed from the draft.", "Reduce row count")) {
          el.value = group.rows.length;
          return;
        }
        group.rows.splice(size);
        while (group.rows.length < size) group.rows.push(newRow(group.settings.media[group.rows.length % group.settings.media.length]));
      } else if (el.matches("[data-mode]")) {
        const before = this.shelfPool(row);
        if (before.length && el.value !== "pool") {
          this.editor.previousPool = [...before];
          delete row.pool;
        }
        if (el.value === "pool") row.pool = before.length ? [...before] : this.editor.previousPool || [];
        if (row.mode === "pinned" && el.value !== "pinned") row.theme = "";
        if (row.mode === "seed" || ["seed", "dynamic", "pool", "manual", "pinned"].includes(el.value)) delete row.subject;
        if (group.standalone && el.value === "pinned" && row.mode !== "pinned") {
          row.schedule = {policy: group.settings.policy, hours: group.settings.hours};
          group.settings.policy = "static";
        } else if (group.standalone && row.mode === "pinned" && el.value !== "pinned" && row.schedule) {
          Object.assign(group.settings, row.schedule);
        }
        row.mode = el.value;
        if (row.mode === "dynamic") row.recipe = "composed";
        if (["dynamic", "pool"].includes(row.mode)) row.overrides.rotate_names = true;
        if (row.mode === "seed") row.recipe = "more_like";
      } else if (el.matches("[data-recipe]")) {
        delete row.subject;
        row.recipe = el.value;
      } else if (el.matches("[data-theme-pool]")) {
        if (!el.value) return;
        row.pool = [...this.shelfPool(row), el.value];
        row.mode = "pool";
      } else if (el.matches("[data-move-group]")) {
        this.editor.destination = el.value;
        delete this.editor.position;
      } else if (el.matches("[data-editor-position]")) {
        this.editor.position = Number(el.value);
      } else if (el.matches("[data-editor-pin]")) {
        if (el.checked) this.editor.pinAfterMove = true;
        else {
          delete this.editor.pinAfterMove;
          delete row.position_pinned;
        }
      } else if (!el.matches("[data-group-name], [data-row-name], [data-ai-instruction]")) {
        return;
      }
      this.mark(group);
      if (!el.matches("[data-group-name], [data-row-name], [data-ai-instruction]") && (el.dataset.scope === "row" && el.dataset.config ||
          el.tagName === "SELECT" || ["checkbox", "radio", "range"].includes(el.type) || el.matches("[data-row-count]"))) {
        this.refreshEditorField(el);
      } else if (this.editor.panel === "guided") {
        const summary = app.querySelector("[data-creation-summary]");
        if (summary) summary.innerHTML = this.creationSummary(group, this.row);
      }
    } catch (error) {
      notice(error.message, true);
      this.refreshEditorField();
    }
  }

  refreshEditorField(el) {
    const selector = el?.dataset.config ? '[data-config="' + el.dataset.config + '"]' + (el.type === "radio" ? ":checked" : "") :
      el?.dataset.strategy ? '[data-strategy="' + el.dataset.strategy + '"]:checked' :
      el?.matches("[data-advanced-media]") ? "[data-advanced-media]:checked" :
      el?.matches("[data-editor-pin]") ? "[data-editor-pin]" :
      el?.matches("[data-editor-position]") ? "[data-editor-position]" :
      el?.matches("[data-shelf-media]") ? "[data-shelf-media]" : el?.matches("select[data-mode], select[data-frequency]") ?
        (el.hasAttribute("data-mode") ? "select[data-mode]" : "select[data-frequency]") : null;
    this.renderEditor();
    if (selector) app.querySelector(".studio-dialog")?.querySelector(selector)?.focus();
  }

  focusShelfSetting(key) {
    const dialog = app.querySelector(".studio-dialog");
    const field = dialog?.querySelector('[data-setting="' + key + '"]');
    if (searchableFilters[key] && field?.querySelector('[data-search-filter]')) {
      field.setAttribute("tabindex", "-1");
      field.focus();
      return;
    }
    const control = dialog?.querySelector('[data-config="' + key + '"][data-scope=row]' + (key === "media_balance" ? ":checked" : "")) ||
      field?.querySelector('[data-action="builder-filter-pick"], [data-builder="keep-setting"]:enabled');
    (control || dialog?.querySelector(".advanced-content"))?.focus();
  }

  submit(event) {
    if (event.target.id === "filter-search") {
      event.preventDefault();
      const state = this.picker;
      this.findFilter(new FormData(event.target).get("query").trim()).catch((error) => this.filterError(state, error));
      return;
    }
    if (event.target.id !== "title-search") return;
    event.preventDefault();
    const input = event.target.querySelector("input");
    withButton(event.submitter, async () => {
      const row = this.row;
      const result = await request("/api/search", {type: row.type, query: input.value});
      if (this.row?.id !== row.id) return;
      this.searchResults = {row: row.id, items: result.results};
      this.refreshEditorField();
      const newInput = app.querySelector("#find-title");
      newInput.value = input.value;
      newInput.focus();
    }).catch((error) => notice(error.message, true));
  }

  toggle(event) {
    const detail = event.target.dataset?.detail;
    if (!detail || !event.target.isConnected) return;
    if (event.target.open) {
      this.details.add(detail);
      this.details.delete("closed-" + detail);
    } else {
      this.details.delete(detail);
      this.details.add("closed-" + detail);
    }
  }

  closeStructureMenu(menu, restoreFocus = false) {
    menu.open = false;
    if (restoreFocus) menu.querySelector("summary").focus();
  }

  dismissStructureMenu(event) {
    const menu = app.querySelector(".structure-menu[open]");
    if (!menu) return;
    if (event.type === "click" && !menu.contains(event.target)) this.closeStructureMenu(menu);
    if (event.type === "keydown" && event.key === "Escape") {
      event.preventDefault();
      this.closeStructureMenu(menu, true);
    }
  }

  drag(event) {
    if (event.type === "dragend") {
      this.dragged = null;
      app.querySelectorAll(".drop-target").forEach((item) => item.classList.remove("drop-target"));
      app.querySelector(".structure")?.classList.remove("moving-shelf");
      return;
    }
    const target = event.target.closest("[data-drag-group], [data-drop-home]");
    if (!target) return;
    if (event.type === "dragstart") {
      const origin = event.target.closest("[draggable=true]");
      if (!origin) return;
      this.dragged = {group: origin.dataset.dragGroup, row: origin.dataset.dragRow};
      if (this.dragged.row) app.querySelector(".structure")?.classList.add("moving-shelf");
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", this.dragged.row || this.dragged.group);
      return;
    }
    if (!this.dragged || (target.hasAttribute("data-drop-home") && !this.dragged.row)) return;
    if (event.type === "dragleave") { target.classList.remove("drop-target"); return; }
    event.preventDefault();
    if (event.type === "dragover") { target.classList.add("drop-target"); return; }
    target.classList.remove("drop-target");
    app.querySelector(".structure")?.classList.remove("moving-shelf");
    const from = this.draft.groups.find((g) => g.id === this.dragged.group);
    const to = this.draft.groups.find((g) => g.id === target.dataset.dragGroup);
    if (!from) return;
    try {
      if (this.dragged.row) {
        if (!to || to.standalone) {
          this.moveRow(from, "standalone", this.dragged.row).catch((error) => notice(error.message, true));
          return;
        }
        const index = to.rows.findIndex((r) => r.id === target.dataset.dragRow);
        if (from === to && index >= 0) this.reorder(to.rows, to.rows.findIndex((r) => r.id === this.dragged.row), index);
        else if (from !== to) this.moveRow(from, to.id, this.dragged.row, index >= 0 ? index : to.rows.length).catch((error) => notice(error.message, true));
      } else if (to) {
        this.reorder(this.draft.groups, this.draft.groups.indexOf(from), this.draft.groups.indexOf(to));
      }
    } catch (error) { notice(error.message, true); }
    finally { this.dragged = null; }
  }
}
