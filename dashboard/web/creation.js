import { aiBadge, h } from "./ui.js";

export const shelfIntentions = {
  "for-you": ["Personal recommendations", "Discover titles informed by your viewing habits.", "From Directors You Love"],
  watched: ["Because You Watched", "Find recommendations inspired by a title you've watched.", "Because You Watched Dark"],
  themed: ["Explore an interest", "Pick a subject and discover titles that fit it.", "Psychological Thrillers"],
  surprise: ["Surprise Me", "Give Curata room to choose interesting themes.", "Hidden Gems Under Two Hours"],
  trending: ["Trending & New", "Explore what's popular or recently released.", "Trending Movies"],
  manual: ["My Collection", "Handpick and arrange titles that stay where you put them.", "My Favourite Anime"],
  custom: ["Custom Shelf", "Start with a shelf you can configure from the ground up."],
};

export const rotationLabels = {
  new_themes: "New themes and titles", fixed_themes: "Keep theme, refresh titles",
  pool: "Rotate through my chosen themes", none: "Keep everything unchanged",
};

export const examplePrompts = {
  group: ["Create five shelves based on my viewing history. I enjoy psychological thrillers, anime and science fiction. Include underrated international films and refresh every six hours.",
    "Give me three movie shelves exploring world cinema from different eras. Refresh twice a day and keep the themes adventurous."],
  shelf: ["Find atmospheric mystery movies under two hours. Prioritize titles I haven't watched and explore a different country every week.",
    "Create a shelf of Japanese animation with a fantasy theme. Keep the theme and refresh matching series every day."],
};

export function choiceCards(label, name, choices, value, attribute, states = {}) {
  // states: {key: ai availability}; a coming-soon choice is shown, muted and locked, but cannot be selected
  return '<fieldset class="creation-choices"><legend>' + h(label) + '</legend><div class="creation-options">' +
    Object.entries(choices).map(([key, [title, description, example]]) => {
      const state = states[key] || "available", soon = state === "coming_soon";
      return '<label class="creation-option' + (state !== "available" ? " ai-unavailable" : "") + '"><input type="radio" name="' +
        h(name) + '" ' + attribute + ' value="' + h(key) + '"' + (key === value && !soon ? ' checked' : '') + (soon ? ' disabled' : '') +
        '><span><strong>' + h(title) + aiBadge(state) + '</strong><small>' + h(description) + '</small>' +
        (example ? '<span class="creation-example">' + h(example) + '</span>' : '') + '</span></label>';
    }).join('') + '</div></fieldset>';
}

