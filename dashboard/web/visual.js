import { h, icon } from "./ui.js";
import { exampleControls, exampleScenes, rotationStatus, sampleCover } from "./onboarding-preview.js";

const art = {
  interstellar: "Interstellar", matrix: "The Matrix", "blade-runner": "Blade Runner 2049", arrival: "Arrival",
  "ex-machina.webp": "Ex Machina", inception: "Inception", "coherence.webp": "Coherence", "predestination.webp": "Predestination",
  "donnie-darko": "Donnie Darko", triangle: "Triangle", dark: "Dark", severance: "Severance", bodies: "Bodies",
  "1899": "1899", "the-oa.webp": "The OA", "devs.webp": "Devs", chernobyl: "Chernobyl", "last-of-us": "The Last of Us",
  "breaking-bad": "Breaking Bad", "better-call-saul": "Better Call Saul", "memories-of-murder": "Memories of Murder",
  parasite: "Parasite", "the-wailing": "The Wailing", "burning.webp": "Burning", handmaiden: "The Handmaiden",
  "perfect-blue": "Perfect Blue", seven: "Se7en", "zodiac.webp": "Zodiac", prisoners: "Prisoners", "memento.webp": "Memento",
  "shutter-island": "Shutter Island", silence: "The Silence of the Lambs", "the-witch": "The Witch", "hereditary.webp": "Hereditary",
  "the-lighthouse": "The Lighthouse", "black-swan.webp": "Black Swan", "dark-knight": "The Dark Knight", dune: "Dune",
  headhunters: "Headhunters", "the-guilty.webp": "The Guilty", "dragon-tattoo": "The Girl with the Dragon Tattoo",
  "keeper-of-lost-causes.webp": "The Keeper of Lost Causes",
  "end-of-evangelion.webp": "Neon Genesis Evangelion: The End of Evangelion",
  "rascal-dreaming-girl.webp": "Rascal Does Not Dream of a Dreaming Girl",
  "howls-moving-castle.webp": "Howl’s Moving Castle", "wolf-children.webp": "Wolf Children",
  "hotarubi-no-mori-e.webp": "Hotarubi no Mori e",
  "frieren.webp": "Frieren: Beyond Journey’s End", "fullmetal.webp": "Fullmetal Alchemist: Brotherhood",
  "yu-yu-hakusho.webp": "Yu Yu Hakusho", "kamisama-kiss.webp": "Kamisama Kiss",
  "spirit-chronicles.webp": "Seirei Gensouki: Spirit Chronicles", "banana-fish.webp": "Banana Fish",
  "toilet-bound-hanako-kun.webp": "Toilet-Bound Hanako-kun", "violet-evergarden.jpg": "Violet Evergarden",
};

const clusters = {
  movie: [
    ["Science Fiction", "interstellar matrix blade-runner inception", "arrival ex-machina.webp coherence.webp predestination.webp", "coherence.webp predestination.webp donnie-darko triangle"],
    ["Mysteries That Unfold Slowly", "seven prisoners zodiac.webp shutter-island", "prisoners zodiac.webp memento.webp seven", "triangle coherence.webp memento.webp predestination.webp"],
  ],
  scifi: [
    ["Science Fiction", "interstellar matrix blade-runner inception", "arrival ex-machina.webp coherence.webp predestination.webp", "coherence.webp predestination.webp donnie-darko triangle"],
    ["First Contact and Artificial Intelligence", "interstellar blade-runner matrix", "arrival ex-machina.webp blade-runner", "ex-machina.webp arrival matrix"],
  ],
  series: [
    ["Mind-Bending Series", "dark severance last-of-us bodies", "bodies 1899 devs.webp severance", "devs.webp the-oa.webp 1899 bodies"],
    ["Crime and Consequences", "breaking-bad better-call-saul chernobyl", "better-call-saul breaking-bad", "better-call-saul breaking-bad"],
  ],
  korean: [
    ["Korean Crime and Mystery", "parasite memories-of-murder the-wailing", "memories-of-murder burning.webp the-wailing", "burning.webp the-wailing memories-of-murder"],
    ["Highly Rated Korean Films", "parasite handmaiden memories-of-murder", "handmaiden burning.webp memories-of-murder", "burning.webp handmaiden the-wailing"],
  ],
  horror: [
    ["Psychological Horror", "hereditary.webp the-witch", "the-lighthouse the-witch", "the-wailing the-lighthouse"],
    ["Horror After Dark", "the-wailing hereditary.webp the-witch", "the-witch the-wailing the-lighthouse", "the-wailing the-lighthouse the-witch"],
  ],
  mystery: [
    ["Psychological Mysteries", "shutter-island prisoners zodiac.webp seven", "prisoners memento.webp zodiac.webp seven", "coherence.webp triangle predestination.webp memento.webp"],
    ["Puzzles and Paradoxes", "memento.webp shutter-island coherence.webp predestination.webp", "predestination.webp triangle memento.webp coherence.webp", "triangle predestination.webp coherence.webp memento.webp"],
  ],
  thrillers: [
    ["Crime Thrillers", "seven prisoners zodiac.webp silence", "prisoners zodiac.webp silence seven", "zodiac.webp prisoners seven silence"],
    ["Paranoia on Screen", "shutter-island black-swan.webp memento.webp", "memento.webp black-swan.webp shutter-island", "black-swan.webp memento.webp shutter-island"],
  ],
  world: [
    ["Nordic Crime", "dragon-tattoo headhunters the-guilty.webp", "the-guilty.webp keeper-of-lost-causes.webp headhunters", "keeper-of-lost-causes.webp the-guilty.webp headhunters"],
    ["Highly Rated Korean Films", "parasite handmaiden memories-of-murder", "burning.webp handmaiden memories-of-murder", "burning.webp the-wailing memories-of-murder"],
  ],
  anime: [
    ["Mind-Bending Anime Films", "end-of-evangelion.webp perfect-blue rascal-dreaming-girl.webp",
      "perfect-blue rascal-dreaming-girl.webp end-of-evangelion.webp", "rascal-dreaming-girl.webp perfect-blue end-of-evangelion.webp"],
    ["Magical Worlds in Anime", "howls-moving-castle.webp wolf-children.webp hotarubi-no-mori-e.webp",
      "wolf-children.webp howls-moving-castle.webp hotarubi-no-mori-e.webp", "hotarubi-no-mori-e.webp wolf-children.webp howls-moving-castle.webp"],
  ],
  "anime-series": [
    ["Fantasy Anime Series", "frieren.webp fullmetal.webp yu-yu-hakusho.webp",
      "frieren.webp kamisama-kiss.webp spirit-chronicles.webp", "spirit-chronicles.webp kamisama-kiss.webp yu-yu-hakusho.webp"],
    ["Anime Mysteries and Drama", "violet-evergarden.jpg banana-fish.webp toilet-bound-hanako-kun.webp",
      "banana-fish.webp toilet-bound-hanako-kun.webp violet-evergarden.jpg", "toilet-bound-hanako-kun.webp banana-fish.webp violet-evergarden.jpg"],
  ],
  short: [
    ["Movies Under Two Hours", "coherence.webp memento.webp ex-machina.webp", "coherence.webp memento.webp predestination.webp", "predestination.webp triangle donnie-darko"],
    ["Shorter Discoveries", "memento.webp triangle coherence.webp", "predestination.webp donnie-darko coherence.webp", "triangle coherence.webp predestination.webp"],
  ],
};

const rank = { familiar: 1, balanced: 2, exploratory: 3 };
export const balanceLevel = (value) => typeof value === "string" && value in rank ? value :
  Number(value) < 34 ? "familiar" : Number(value) > 66 ? "exploratory" : "balanced";

function shelf(name, items = "") {
  return { name, items: items ? items.split(" ") : [] };
}

function entries(scope, level = "balanced") {
  return (clusters[scope] || clusters.movie).map((group) => shelf(group[0], group[rank[level]]));
}

export function exampleScope(config, media, template, subject) {
  const genres = config.genres?.length ? config.genres : config.fixed_interests || [];
  if (template === "shorter" && media === "movie" && config.runtime_max === 119 && !config.year_from && !config.year_to &&
      !config.genres?.length && !config.country && !config.language) return "short";
  if (subject || config.keywords?.length || config.year_from || config.year_to || config.providers?.length || config.availability ||
      config.exclude_genres?.length || config.runtime_min || config.runtime_max || config.rating || config.rating_max) return "custom";
  if (template === "anime" || config.language === "ja" && genres.includes(16)) return media === "movie" ? "anime" : "anime-series";
  if (media === "movie" && (template === "korean" || config.country === "KR" || config.language === "ko") && !config.genres?.length) return "korean";
  if (config.country || config.language) return "custom";
  if (template === "world" && media === "movie") return "world";
  if (media === "series") return config.genres?.length && !config.genres.includes(10765) ? "custom" : "series";
  if (template === "thrillers" || genres.includes(53)) return "thrillers";
  if (template === "mysteries" || genres.includes(9648)) return "mystery";
  if (template === "horror" || genres.includes(27)) return "horror";
  if (genres.includes(878)) return "scifi";
  if (config.genres?.length) return "custom";
  return "movie";
}

export function posterRow(row, animated = false) {
  return '<section class="example-shelf"><h4>' + h(row.name) + '</h4>' + (row.items.length ?
    '<ul class="example-posters">' + row.items.map((key) => (animated ? '<li class="example-poster">' : '<li>') +
      sampleCover(key + (key.includes(".") ? "" : ".jpg"), art[key] || key, 92, 138) +
      '<span>' + h(art[key]) + '</span></li>').join("") + '</ul>' : "") + '</section>';
}

export function examplePanel(title, content, explanation = "") {
  return '<div class="visual-example" aria-label="Illustrative examples"><p class="example-kicker">' + icon("eye", 14) +
    ' Illustrative examples</p><h3>' + h(title) + '</h3>' + (explanation ? '<p class="muted">' + h(explanation) + '</p>' : "") +
    content + '</div>';
}

export function behaviorDetails(...entries) {
  const details = entries.flatMap((entry) => entry?.details || []);
  return details.length ? '<details class="example-details"><summary>How it works</summary><ul>' +
    details.map((text) => '<li>' + h(text) + '</li>').join("") + '</ul></details>' : "";
}

export function rotationExample(now, next) {
  if (JSON.stringify(now) === JSON.stringify(next)) return now.map(row => posterRow(row)).join("");
  const scenes = [["Now", now], ["Next rotation", next]].map(([label, rows]) =>
    [label, () => rows.map(row => posterRow(row, true)).join(""), 3300]);
  return '<div class="rotation-example" data-showcase data-rotation-example><div class="rotation-example-stage">' +
    rotationStatus(scenes[0][0]) + exampleScenes(scenes) + '</div>' + exampleControls(scenes) + '</div>';
}

function watched(media) {
  return media === "series" ? [shelf("Because You Watched Dark", "1899 bodies the-oa.webp devs.webp"),
    shelf("Because You Watched Severance", "devs.webp bodies dark the-oa.webp")] :
    [shelf("Because You Watched Interstellar", "arrival ex-machina.webp coherence.webp blade-runner"),
      shelf("Because You Watched Inception", "predestination.webp coherence.webp memento.webp matrix")];
}

function creator(media) {
  return media === "series" ? shelf("Bryan Cranston on TV", "breaking-bad better-call-saul") :
    shelf("Films by Denis Villeneuve", "arrival blade-runner prisoners dune");
}

function trending(media) {
  const name = media === "series" ? "Trending Series" : "Trending Movies";
  return media === "series" ? [shelf(name, "severance last-of-us bodies"), shelf(name, "bodies devs.webp chernobyl")] :
    [shelf(name, "dune interstellar inception"), shelf(name, "arrival prisoners blade-runner")];
}

const subjectBound = ["actor", "director", "studio"];
export function rotationRows(template, scope, media, behavior, {current, pool = [], seed, balance = "balanced"} = {}) {
  const base = scope === "custom" ? [shelf(current || "Your chosen interest"), shelf("A different angle on your interest")] :
    entries(scope, balance);
  let [now, next] = base;
  if (template === "watched" && !seed) [now, next] = watched(media);
  if (template === "watched" && seed) {
    const match = watched(media).find((row) => row.name.toLowerCase() === ("Because You Watched " + seed).toLowerCase());
    now = match || shelf("Because You Watched " + seed);
    next = now;
  }
  if (template === "trending" || template === "new" || template === "popular" || template === "soon") {
    [now, next] = trending(media);
    const label = {new: "Recently Released", popular: "Popular Picks", soon: "Coming Soon"}[template];
    if (label) {
      const useful = template === "popular";
      now = shelf(label, useful ? now.items.join(" ") : "");
      next = shelf(label, useful ? next.items.join(" ") : "");
    }
  }
  if (template === "manual" || template === "collections") {
    now = shelf(current || "My Collection", media === "series" ? "dark severance bodies" : "arrival matrix interstellar");
    return [[now], [now]];
  }
  if (subjectBound.includes(template) && !current) {
    const example = template === "director" ? creator(media) : template === "studio" ? shelf("A single studio’s catalogue") :
      media === "series" ? creator(media) : shelf("Cillian Murphy on Screen", "inception dark-knight");
    return [[example], [example]];
  }
  if (scope === media && ["for-you", "top", "surprise", "gems"].includes(template)) {
    [now, next] = template === "top" || template === "for-you" ? [creator(media), base[1]] : entries(scope, "exploratory");
  }
  if (behavior === "none") return [[now], [now]];
  if (behavior === "fixed_themes" && !seed) {
    const fresh = scope === "custom" || ["trending", "new", "popular", "soon"].includes(template) ? next : entries(scope, "exploratory")[0];
    return [[now], [{...fresh, name: now.name}]];
  }
  if (behavior === "pool") {
    const matching = {hidden_gems: "movie", world_cinema: "world", anime: media === "series" ? "anime-series" : "anime",
      top_rated_decade: "movie", rediscovered: "movie", genre_essentials: "movie", genre_blend: "movie"};
    const title = (entry, fallback, stable) => entry ? {...(matching[entry[0]] === scope ?
      entries(scope, stable ? "balanced" : "exploratory")[0] : shelf(entry[1])), name: entry[1]} : fallback;
    return [[title(pool[0], now, true)], [title(pool[1] || pool[0], next, false)]];
  }
  return [[now], [next]];
}

export function discoveryExample(choices, scope, method, value, subject = "", popularity = 50) {
  const level = balanceLevel(value);
  const balance = choices.balance[level];
  const discovery = method === "required" ? {
    summary: "This shelf requires synced tracker preferences.",
    details: ["Curata shows the shelf as unavailable until your preferences are synced."],
  } : choices.discovery[method];
  // Within each local illustration the three lists go from bigger hits to
  // lesser-known titles. Exploration can change the theme independently.
  const themes = clusters[scope];
  const theme = themes?.[level === "exploratory" ? 1 : 0];
  const list = popularity < 34 ? 3 : popularity > 66 ? 1 : 2;
  const rows = [theme ? shelf(theme[0], theme[list]) : shelf(subject || "Your chosen interest")];
  if (["personalized", "required"].includes(method) && rows[0].items.length > 1) {
    rows[0].items.push(rows[0].items.shift());
  }
  const popularityHelp = {details: [
    "Title popularity ranks matches within each theme. On Hidden Gems, Popular still only picks gems.",
    "Ratings are separate. Charts keep their own order.",
  ]};
  return examplePanel(balance.label + " discovery", rows.map(posterRow).join("") + behaviorDetails(discovery, balance, popularityHelp),
    [balance.summary, discovery?.summary].filter(Boolean).join(" "));
}

export function interestsExample(prefs, scope, media) {
  const [general, second] = entries(scope === "custom" ? media : scope);
  const selected = Object.keys(prefs).filter((id) => prefs[id] === "more");
  const examples = {watched: watched(media)[0], creators: creator(media), genres: general,
    hidden_gems: entries(scope === "custom" ? media : scope, "exploratory")[0],
    exploration: scope === "movie" ? entries("world")[0] : second};
  const candidates = ["genres", "exploration", "creators", "hidden_gems", "watched"];
  const rows = (selected.length ? selected : candidates.filter((key) => prefs[key] !== "less").slice(0, 2)).map((key) => examples[key]);
  return examplePanel("What your shelves could explore", rows.map(posterRow).join(""),
    selected.length ? "Examples of the strategies you asked to see more often." : rows.length ?
      "A mix of strategies can appear across rotations." : "Your preferences give these strategies less weight. They can still appear.");
}

export function groupExample(id, scope = "movie", media = "movie", explanation) {
  if (id === "custom") return examplePanel("Start with an empty group", "<p>Add shelves in the order you want, then set how each one behaves.</p>");
  let [now, next] = rotationRows(id, scope, media === "mixed" ? "movie" : media, id === "trending" ? "fixed_themes" : "new_themes");
  if (id === "for-you") {
    const [first, second] = watched(media === "mixed" ? "series" : media);
    now = [first, creator(media === "mixed" ? "movie" : media)];
    next = [second, entries(scope)[0]];
  }
  if (id === "discover") { now = entries("world"); next = entries("movie", "exploratory"); }
  return examplePanel(id === "collections" ? "Your collection stays the same" : "A group across two rotations",
    rotationExample(now, next) + behaviorDetails(explanation), explanation?.summary);
}

export function methodExample(mode, kind, evolving = false) {
  const notes = {
    guided: [["Choose what to discover", "Set a subject or choose the recommendation strategies you enjoy."],
      ["Decide how it evolves", "Set the refresh pace and what changes."], ["Review your " + kind, "Check a blueprint before generating a preview."]],
    advanced: [["Discovery and personalization", "Choose ranking, viewing preferences and title counts."],
      ["Content and availability", "Set detailed filters and streaming services."], ["Rotation and overrides", "Set defaults and give individual shelves their own rules."]],
    ai: [["Describe what you want", "Find atmospheric mysteries and refresh every weekend."],
      ["Review the suggestion", "Atmospheric Mysteries · Movies · Weekly"],
      evolving ? ["Refresh with AI", "Eligible rotations can get new AI themes. The integration budget applies."] :
        ["Refresh with standard discovery", "Future rotations use standard discovery once you accept the proposal."]],
  };
  return examplePanel({guided: "A few simple steps", advanced: "Settings by category", ai: "From a description to an editable " + kind}[mode],
    '<ol class="example-method">' + notes[mode].map(([title, text]) => '<li><strong>' + h(title) + '</strong><small>' + h(text) + '</small></li>').join("") + '</ol>' +
    posterRow(entries(mode === "ai" ? "mystery" : "movie")[0]));
}

export function visualLayout(sidebar, main, context = "") {
  return '<div class="visual-layout' + (context ? ' visual-with-context' : '') + '"><aside class="visual-side">' + sidebar +
    '</aside><div class="visual-main">' + main + '</div>' + (context ? '<aside class="visual-context">' + context + '</aside>' : '') + '</div>';
}
