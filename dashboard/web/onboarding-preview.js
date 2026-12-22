import { h, icon } from "./ui.js";

// Illustrative fixtures. This module only uses bundled images and never calls an API.
const movies = {
  dune: ["Dune", "2021 · Sci-fi"],
  arrival: ["Arrival", "2016 · Sci-fi"],
  interstellar: ["Interstellar", "2014 · Sci-fi"],
  "blade-runner": ["Blade Runner 2049", "2017 · Sci-fi"],
  "dark-knight": ["The Dark Knight", "2008 · Action"],
  inception: ["Inception", "2010 · Thriller"],
  matrix: ["The Matrix", "1999 · Sci-fi"],
  severance: ["Severance", "2022 · Series"],
  dark: ["Dark", "2017 · Series"],
  "last-of-us": ["The Last of Us", "2023 · Series"],
  "shutter-island": ["Shutter Island", "2010 · Thriller"],
  parasite: ["Parasite", "2019 · Korean"],
  burning: ["Burning", "2018 · Korean"],
  handmaiden: ["The Handmaiden", "2016 · Korean"],
  "memories-of-murder": ["Memories of Murder", "2003 · Korean"],
  "dragon-tattoo": ["The Girl with the Dragon Tattoo", "2009 · Swedish"],
  coherence: ["Coherence", "2013 · Sci-fi"],
  predestination: ["Predestination", "2014 · Sci-fi"],
  memento: ["Memento", "2000 · Thriller"],
  triangle: ["Triangle", "2009 · Horror"],
  "black-swan": ["Black Swan", "2010 · Thriller"],
  "the-lighthouse": ["The Lighthouse", "2019 · Horror"],
  "perfect-blue": ["Perfect Blue", "1997 · Thriller"],
  "the-neon-demon": ["The Neon Demon", "2016 · Horror"],
  prisoners: ["Prisoners", "2013 · Thriller"],
  "the-wailing": ["The Wailing", "2016 · Horror"],
  zodiac: ["Zodiac", "2007 · Mystery"],
  "project-hail-mary": ["Project Hail Mary", "2026 · Sci-fi"],
  hoppers: ["Hoppers", "2026 · Animation"],
  "mandalorian-grogu": ["The Mandalorian and Grogu", "2026 · Adventure"],
  "super-mario-galaxy": ["The Super Mario Galaxy Movie", "2026 · Animation"],
  "1899": ["1899", "2022 · Series"],
  bodies: ["Bodies", "2023 · Series"],
  "the-oa": ["The OA", "2016 · Series"],
  devs: ["Devs", "2020 · Series"],
  "donnie-darko": ["Donnie Darko", "2001 · Sci-fi"],
  "scott-pilgrim": ["Scott Pilgrim vs. the World", "2010 · Comedy"],
  "ex-machina": ["Ex Machina", "2014 · Sci-fi"],
  hereditary: ["Hereditary", "2018 · Horror"],
  "the-witch": ["The Witch", "2015 · Horror"],
};
const webpPosters = new Set([
  "burning", "coherence", "predestination", "memento", "black-swan", "zodiac", "project-hail-mary", "hoppers",
  "mandalorian-grogu", "the-oa", "devs", "scott-pilgrim", "ex-machina", "hereditary",
]);

// The clean inventory uses locally drawn, typographic illustrations without provider artwork.
export function sampleCover(file, title, width, height, alt = "") {
  if (document.documentElement.dataset.art !== "type") {
    return '<img src="/assets/posters/' + file + '" alt="' + h(alt) + '" width="' + width + '" height="' + height + '">';
  }
  const seed = [...title].reduce((sum, c) => sum * 31 + c.charCodeAt(0) >>> 0, 0);
  const [paper, ink] = [["#153c4f","#a3d2cc"],["#5f2d29","#ffc08e"],["#373561","#d2b4ee"],
    ["#422638","#f29997"],["#354432","#d0d69a"],["#183563","#a1c4fe"]][seed % 6];
  const lines = [];
  for (const word of title.toUpperCase().split(" ")) {
    if (lines.length && lines.at(-1).length + word.length < 13) lines[lines.length-1] += " " + word;
    else lines.push(word);
  }
  const angle = 15 + (seed % 12) * 15;
  return '<svg class="sample-cover" viewBox="0 0 140 210" preserveAspectRatio="xMidYMid slice" ' +
    (alt ? 'role="img" aria-label="' + h(alt) + '"' : 'aria-hidden="true"') +
    '><rect width="140" height="210" fill="' + paper + '"/><g transform="rotate(' + angle + ' 70 105)" fill="' + ink + '">' +
    '<circle cx="55" cy="33" r="38"/><path d="M-80 197L85 148L140 212V300H-80Z" opacity=".75"/>' +
    '<path d="M80 20L80 181M88 20L88 181M96 20L96 181" stroke="' + paper + '" stroke-width="3"/></g>' +
    '<rect x="0" y="73" width="140" height="64" fill="' + paper + '"/>' +
    lines.map((line, i) => '<text fill="#fff" font-weight="700" font-size="14" x="70" text-anchor="middle" y="' +
      (110 + 16 * (i - (lines.length - 1) / 2)) + '">' + h(line) + '</text>').join("") + '</svg>';
}

const cover = key => sampleCover(key + (webpPosters.has(key) ? ".webp" : ".jpg"), movies[key][0], 140, 210, movies[key][0]);

export function exampleStrip(provider) {
  const metadata = provider === "tmdb";
  const titles = metadata ? ["dune", "severance", "arrival", "dark", "parasite"] :
    ["inception", "coherence", "memento", "shutter-island", "donnie-darko"];
  return '<figure class="service-illustration"><figcaption class="muted">' +
    (metadata ? "Example posters" : "Example theme · Mysteries that bend reality") +
    '</figcaption><div>' + titles.map(cover).join("") + '</div></figure>';
}

const shelf = (title, keys) =>
  '<section class="example-shelf"><h3>' + h(title) + '</h3><ul class="example-posters">' +
  keys.map(key => '<li class="example-poster">' + cover(key) + '</li>').join("") + '</ul></section>';

export const rotationStatus = (label) => '<span class="example-rotation-status"><span class="example-refresh" data-example-refresh>' +
  icon("refresh", 13) + '</span><span data-example-time>' + h(label) + '</span></span>';

// These are potential shelves, independent of the signed-in owner's configuration and activity.
const rotation = [
  ["Now", () => shelf("Modern Science Fiction", ["arrival", "dune", "interstellar", "ex-machina"]) +
    shelf("Mystery Series", ["dark", "severance", "bodies", "1899"]), 4400],
  ["In 12 hours", () => shelf("Modern Science Fiction", ["inception", "coherence", "blade-runner", "project-hail-mary"]) +
    shelf("Mystery Series", ["the-oa", "1899", "severance", "dark"]), 4400],
];
const metadata = () => '<div class="example-spotlight">' + cover("arrival") +
  '<div><h3>Arrival</h3><p>2016 · 1h 56m</p><p>Science fiction · Drama</p><p>Directed by Denis Villeneuve</p></div></div>' +
  shelf("More science fiction", ["dune", "interstellar", "ex-machina", "blade-runner"]);
const noMetadata = () => '<div class="example-spotlight"><div class="example-placeholder">' + icon("film", 24) +
  '</div><div><h3>Arrival</h3><p>Connect TMDB for artwork and credits.</p></div></div>' +
  '<div class="example-await">' + icon("film", 22) + '<p>New title suggestions need metadata.</p></div>';
const recommendations = keys => '<div class="example-spotlight">' + cover("severance") +
  '<div><p>Recently watched</p><h3>Severance</h3><p>Series · Mystery</p></div></div>' +
  shelf("Because You Watched Severance", keys);

const demos = {
  1: ["account", "Your homepage, in motion", "See how two shelves in For You could change every 12 hours.", rotation],
  2: ["metadata", "Get to know each title", "A title page with artwork and details from TMDB.", [
    ["With metadata", metadata, 4800], ["Without metadata", noMetadata, 2700],
  ]],
  3: ["tracker", "From a recent watch", "A single title can suggest a shelf of related stories.", [
    ["Series", () => recommendations(["dark", "bodies", "the-oa", "1899"]), 4200],
    ["Movies", () => recommendations(["inception", "ex-machina", "shutter-island", "coherence"]), 4200],
  ]],
  4: ["discovery", "Find stories with a connection", "A preference for puzzles could shape a shelf like this one.", [
    ["Now", () => shelf("Reality Is Not What It Seems", ["inception", "coherence", "memento", "shutter-island"]) +
      shelf("Stories of Obsession", ["black-swan", "prisoners", "perfect-blue", "the-lighthouse"]), 4400],
    ["Next rotation", () => shelf("Mysteries That Stay With You", ["prisoners", "burning", "the-wailing", "zodiac"]) +
      shelf("Mind-Bending Sci-Fi", ["interstellar", "coherence", "predestination", "matrix"]), 4400],
  ]],
  5: ["server", "From Studio to your TV", "Preview your shelves privately before you choose to publish.", rotation],
  6: ["ready", "A first look at For You", "These sample titles show how your first layout could look.", rotation],
};

export function exampleScenes(scenes) {
  return '<div class="example-scenes">' + scenes.map(([, render, duration], i) =>
      '<div class="example-scene" data-duration="' + (duration || 0) + '" aria-hidden="' + Boolean(i) + '"' +
      (i ? " inert" : "") + ">" + render() + "</div>").join("") + "</div>";
}

export function exampleControls(scenes) {
  return scenes.length > 1 ? '<div class="example-controls"><div role="group" aria-label="Example stages">' + scenes.map(([label], i) =>
      '<button type="button" data-example-state="' + i + '" aria-pressed="' + !i + '">' + h(label) + '</button>').join("") +
      '</div><button type="button" class="example-play" data-example-play hidden></button></div>' : "";
}

export function example(step) {
  const [key, title, description, scenes] = demos[step];
  return '<figure class="setup-example" data-example="' + key + '" aria-labelledby="example-heading">' +
    '<figcaption><span class="eyebrow example-label">Illustrative preview</span>' +
    '<h2 id="example-heading">' + h(title) + '</h2><p class="example-description">' + h(description) + '</p></figcaption>' +
    '<span class="sr-only" data-example-time>' + h(scenes[0][0]) + '</span>' +
    exampleScenes(scenes) + exampleControls(scenes) + '</figure>';
}

// A rerender can replace the entire preview, including a temporary Guided loading state.
// Carry the owner's pause and scene only across renders of the same step or section.
export function mountExample(element, section, previous) {
  const resume = previous?.section === section ? previous : null;
  const play = element?.querySelector("[data-example-play]");
  if (!play) return resume ? () => resume : undefined;
  const scenes = [...element.querySelectorAll(".example-scene")];
  const states = [...element.querySelectorAll("[data-example-state]")];
  const time = element.querySelector("[data-example-time]");
  const refresh = element.querySelector("[data-example-refresh]");
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const scope = new AbortController();
  const options = {signal: scope.signal};
  let paused = Boolean(resume?.paused);
  let current = 0;
  let timer;

  function select(index, animate = true) {
    if (index === current) return;
    current = index;
    scenes.forEach((scene, i) => {
      scene.inert = i !== index;
      scene.setAttribute("aria-hidden", String(i !== index));
      states[i].setAttribute("aria-pressed", String(i === index));
    });
    if (time) time.textContent = states[index].textContent;
    if (animate && refresh && !motion.matches) {
      refresh.animate([{transform: "rotate(-120deg)", opacity: .35}, {transform: "rotate(0deg)", opacity: 1}],
        {duration: 560, easing: "cubic-bezier(.2,.65,.3,1)"});
    }
  }

  function schedule() {
    clearTimeout(timer);
    const playing = !paused && !motion.matches;
    play.hidden = motion.matches;
    play.textContent = playing ? "Pause" : "Play";
    if (playing && !document.hidden) {
      timer = setTimeout(() => {
        select((current + 1) % scenes.length);
        schedule();
      }, Number(scenes[current].dataset.duration));
    }
  }

  element.addEventListener("click", (event) => {
    const control = event.target.closest("button");
    if (!control) return;
    if (control === play) paused = !paused;
    else if (control.hasAttribute("data-example-state")) {
      paused = true;
      select(Number(control.dataset.exampleState));
    }
    schedule();
  }, options);
  motion.addEventListener("change", () => {
    if (motion.matches) refresh?.getAnimations().forEach((animation) => animation.cancel());
    schedule();
  }, options);
  document.addEventListener("visibilitychange", schedule, options);
  if (resume && scenes[resume.current]) select(resume.current, false);
  schedule();
  return () => {
    clearTimeout(timer);
    scope.abort();
    return {section, current, paused};
  };
}
