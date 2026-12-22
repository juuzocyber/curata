import { button, confirmAction, h, icon, request, selected, status, switchState } from "./ui.js";

const endpoint = "/api/taste/questionnaire";
const levels = {15: "Basic", 30: "In-depth", 50: "Comprehensive"};
const topics = {15: "Genres and viewing habits", 30: "Themes and story combinations", 50: "Unusual pairings and new ideas"};
const originalSet = data => data.version === 1 && data.size > 0;
const adaptiveHelp = "Your picks and any synced history guide later questions.";
const resetNote = "Changing active preferences clears previews and prepared rotations. Your published homepage stays the same.";
const complete = data => data.answered + data.skipped === data.size;
// The server only returns questions for the active set. A longer set may have saved answers beyond it.
function nextUnanswered(data, size) {
  for (let n = 0; n < size; n++) if (!data.answers[n]) return n;
  return 0;
}
const counts = data => data.answered + " of " + data.size + " answered" +
  (data.skipped ? " · " + data.skipped + " skipped" : "");
const state = data => data.locked ? "Read only" : data.active ? "In use" : data.enabled ? "No preferences yet" : "Off";

export function questionOffer(data, setup = false) {
  if (!data) return "";
  const label = !data.size ? "Choose questions" : complete(data) ? "Manage answers" : "Resume";
  const description = data.size ? levels[data.size] + " · " + counts(data) :
    setup ? "Choose 15, 30 or 50 questions. You can start later in Taste Profile." :
    "Help Curata choose themes and decide which titles to show first, even without a tracker.";
  return '<section class="question-offer" aria-labelledby="questions-label"><div>' +
    '<h2 id="questions-label">Taste questions' + (data.size || data.locked ?
      status(state(data), data.active ? "good" : "quiet") : '<small>Optional</small>') + '</h2>' +
    '<p>' + h(description) + '</p>' +
    (data.size && !setup ? '<p>' + (data.active ?
      'Generate a new preview in Studio to see how your answers affect your shelves.' :
      data.enabled ? 'Tell Curata what you like to guide your suggestions.' :
        'Your answers are saved and stay out of recommendations.') + '</p>' : '') +
    '</div>' + button(data.locked ? "View status" : label, "taste-questions", {extra: 'aria-haspopup="dialog"'}) +
    '</section>';
}

function control(action, text, kind = "secondary", glyph = "") {
  return '<button type="button" class="btn ' + kind + '" data-question="' + action + '">' +
    (glyph ? icon(glyph, 16) : "") + h(text) + '</button>';
}

function startLabel(data, size, upgrade) {
  if (upgrade) return size === data.size && complete(data) ? "Switch and review" : "Switch and continue";
  if (!data.size) return "Start " + levels[size];
  if (size !== data.size) return "Use " + levels[size];
  return complete(data) ? "Review answers" : "Resume";
}

function overview(data) {
  const size = data.size || 15;
  const choices = Object.entries(levels).map(([n, name]) =>
    '<label><input type="radio" name="question-count" value="' + n + '"' + (size === Number(n) ? " checked" : "") +
    '><span><strong>' + name + '</strong><small>' + n + ' questions</small>' +
    '<small class="question-topic">' + topics[n] + '</small></span></label>').join("");
  const nextSteps = originalSet(data) ?
    '<label class="question-upgrade"><input type="checkbox" data-question="adaptive">' +
    '<span><strong>Use adaptive questions</strong><small>' + adaptiveHelp +
    ' Saved answers keep their original questions. Both and Neither stay neutral on those questions.</small></span></label>' :
    !data.size ? '<p>Longer sets build on your answers. ' + adaptiveHelp + ' Pause or skip anytime.</p>' :
    !data.enabled ? '<p>Your answers still guide later questions.</p>' :
    complete(data) ? '<p>Review answers to change a pick or replace a question.</p>' : "";
  const settings = !data.size ? "" :
    '<div class="answer-setting"><div><strong id="answers-label">Use my answers</strong>' +
    '<p>Turn this off to keep your answers out of recommendations.</p></div>' +
    '<label class="setting-switch"><input type="checkbox" role="switch" aria-labelledby="answers-label" ' +
      'data-question="enabled"' + (data.enabled ? " checked" : "") + '>' + switchState() + '</label></div>';
  return '<div class="question-heading"><h2 id="question-title" tabindex="-1">Taste questions</h2>' +
    (data.size ? status(state(data), data.active ? "good" : "quiet") : '<span class="muted">Optional</span>') + '</div>' +
    (data.size ? "" : '<p>Help Curata pick themes and decide what to show first. Your filters and exclusions still apply.</p>') +
    (data.size ? '<p class="answer-count">' + (complete(data) ?
      '<strong>' + icon("checkcircle", 16) + levels[size] + ' complete</strong>' : levels[size]) + ' · ' + counts(data) + ' · ' +
      data.directional + (data.directional === 1 ? ' preference' : ' preferences') + '</p>' : '') +
    '<fieldset class="question-levels"><legend>How many questions?</legend><div>' + choices + '</div></fieldset>' +
    nextSteps +
    '<p class="retained-answers" role="status"></p>' + settings +
    '<p class="question-privacy">' + icon("info", 15) + '<span>' + resetNote + '</span></p>' +
    '<div class="question-actions">' + (data.size ? control("clear", "Clear answers", "ghost danger", "trash") : '') +
    '<div>' + control("pause", data.size ? "Done" : "Not now", "ghost") +
    control("start", startLabel(data, size), "primary") + '</div></div>';
}

function question(data, index, flip, justSaved) {
  const item = data.questions[index], saved = data.answers[index];
  const original = originalSet(data) || item.id?.startsWith("v1-");
  const pair = flip ? ["right", "left"] : ["left", "right"];
  const effects = original ? {both: "No preference", neither: "No preference"} : {both: "More of each", neither: "Less of each"};
  const option = (value, label) => '<button type="button" data-answer="' + value +
    '" aria-pressed="' + (saved === value) + '">' + (saved === value ? icon("check", 16) : "") +
    '<span>' + h(label) + (effects[value] ? '<small>' + effects[value] + '</small>' : "") + '</span></button>';
  const jump = data.questions.slice(0, data.size).map((q, n) =>
    '<option value="' + n + '"' + selected(index, n) + '>' + (n + 1) + '. ' + h(q.prompt) +
    (data.answers[n] === "skip" ? ' (skipped)' : data.answers[n] ? ' (answered)' : '') + '</option>').join("");
  const position = "Question " + (index + 1) + " of " + data.size;
  const context = item.context ? '<p id="question-context">' + h(item.context) + '</p>' : "";
  const help = original ? "Original question. Both and Neither stay neutral." :
    "Not sure, Unfamiliar and Skip stay neutral.";
  const confirmation = justSaved ? '<span class="question-saved">' + icon("check", 15) + 'Saved</span> ' : "";
  return '<div class="question-heading">' + control("overview", levels[data.size], "ghost", "back") +
    '<span><span class="question-word">Question </span>' + (index + 1) + ' of ' + data.size +
    '</span>' + control("pause", "Pause", "ghost") + '</div>' +
    '<progress value="' + (index + 1) + '" max="' + data.size + '" aria-label="Question number"></progress>' +
    '<div class="question-prompt">' + context + '<h2 id="question-title" tabindex="-1"' +
    (context ? ' aria-describedby="question-context"' : '') + '><span class="sr-only">' + position + '. </span>' + h(item.prompt) + '</h2></div>' +
    '<p id="answer-help">' + confirmation + help + (data.enabled ? '' : ' Use my answers is off.') + '</p>' +
    '<div role="group" aria-labelledby="question-title" aria-describedby="answer-help">' +
    '<div class="answer-pair">' + pair.map(key => option(key, item[key])).join("") + '</div>' +
    '<div class="answer-other">' + option("both", "Both") + option("neither", "Neither") + '</div>' +
    '<div class="answer-neutral" role="group" aria-label="No preference">' +
    option("unsure", "Not sure") + option("unfamiliar", "Unfamiliar") +
    option("skip", saved === "skip" ? "Skipped" : "Skip") + '</div></div>' +
    '<div class="question-actions question-nav">' +
    (index ? control("previous", "Previous", "secondary", "back") : "") +
    '<label><span class="jump-label">Go to</span><select data-question="jump">' + jump + '</select>' +
    '<span class="jump-position" aria-hidden="true">' + (index + 1) + '</span></label>' +
    (data.version === 2 ? control("replace", "Different question", "ghost", "refresh") : "") + '</div>';
}

// Keep the dialog outside the setup form and Studio so a tracker poll cannot discard the current question.
export function openQuestionnaire(summary, resume = false) {
  const dialog = document.createElement("dialog");
  dialog.id = "questionnaire";
  dialog.setAttribute("aria-labelledby", "question-title");
  dialog.innerHTML = '<div class="question-body"></div><div class="question-message" role="status"></div>';
  document.body.append(dialog);
  const body = dialog.firstElementChild, message = dialog.lastElementChild;
  let data, index = null, busy = false, changed = false;
  // Alternate presentation, never the stored answer ID. Keep the order stable while editing.
  const first = Math.random() < 0.5 ? 0 : 1;
  function render(focus = "#question-title", justSaved = false) {
    message.textContent = "";
    body.innerHTML = data.locked ?
      '<h2 id="question-title" tabindex="-1">Taste questions</h2>' +
      '<p>Answers are read only. Finish workspace recovery or use a compatible version of Curata.</p>' +
      control("pause", "Close") :
      index === null ? overview(data) : question(data, index, (first + index) % 2, justSaved);
    if (index === null && !data.locked) updateLevel();
    dialog.scrollTop = 0;
    dialog.querySelector(focus)?.focus({preventScroll: focus === "#question-title"});
  }
  function updateLevel() {
    const size = Number(body.querySelector('[name="question-count"]:checked').value);
    const upgrade = body.querySelector('[data-question="adaptive"]')?.checked;
    const retained = Object.keys(data.answers).filter(id => Number(id) >= size).length;
    body.querySelector(".retained-answers").textContent = retained ?
      retained + (retained === 1 ? " answer stays" : " answers stay") + " saved outside this set and won't be used." : "";
    body.querySelector('[data-question="start"]').textContent = startLabel(data, size, upgrade);
    const done = data.size === size && complete(data) && !upgrade;
    body.querySelector('[data-question="start"]').className = done ? "btn secondary" : "btn primary";
    body.querySelector('[data-question="pause"]').className = done ? "btn primary" : "btn ghost";
  }
  async function transact(patch, next, focus) {
    if (busy) return;
    const selection = body.querySelector('[name="question-count"]:checked')?.value;
    const upgrade = body.querySelector('[data-question="adaptive"]')?.checked;
    busy = true;
    body.inert = true;
    message.textContent = patch ? "Saving…" : "Loading questions…";
    try {
      const result = await request(endpoint, patch && {version: data.version, revision: data.revision, ...patch});
      if (result.changed || !patch && result.revision !== (data || summary).revision) changed = true;
      data = result;
      // Returning owners with original answers choose whether to switch before any upgrade.
      index = !patch && resume && data.size && !originalSet(data) && !data.locked ?
        nextUnanswered(data, data.size) : next;
      resume = false;
      body.inert = false;
      render(focus, Boolean(patch?.answers));
      if (focus === '[data-question="enabled"]' && selection && !data.locked) {
        body.querySelector('[name="question-count"][value="' + selection + '"]').checked = true;
        if (upgrade) body.querySelector('[data-question="adaptive"]').checked = true;
        updateLevel();
      }
    } catch (error) {
      message.innerHTML = '<p class="form-error" role="alert" tabindex="-1" id="question-title">' + h(error.message) + '</p>' +
        '<div class="question-actions">' + control("pause", "Close", "ghost") + control("reload", "Reload saved answers") + '</div>';
      body.innerHTML = "";
      message.firstElementChild.focus();
    } finally {
      busy = false;
    }
  }
  dialog.addEventListener("cancel", event => { if (busy) event.preventDefault(); });
  dialog.addEventListener("change", event => {
    if (busy) return;
    const input = event.target;
    if (input.name === "question-count" || input.dataset.question === "adaptive") updateLevel();
    if (input.dataset.question === "jump") {
      index = Number(input.value);
      render();
    }
    if (input.dataset.question === "enabled") {
      transact({size: data.size, enabled: input.checked}, null, '[data-question="enabled"]');
    }
  });
  dialog.addEventListener("click", async event => {
    const target = event.target.closest("button");
    if (!target || busy) return;
    const {question: action, answer} = target.dataset;
    if (action === "pause") return dialog.close();
    if (action === "reload") return transact(undefined, null);
    if (action === "clear") {
      if (await confirmAction("Clear all taste answers?",
        "This removes your answers across all three sets. Tracker history and older backups stay unchanged. " +
        (data.active ? resetNote : "Your published homepage stays the same."),
        "Clear answers")) await transact({delete: true}, null);
      return;
    }
    if (action === "replace" && data.version === 2) {
      const saved = data.answers[index];
      if (saved && !await confirmAction("Replace this question?",
        (saved === "skip" ? "This removes your saved skip." : "This removes your saved answer.") +
        " Curata will ask a different question in its place." + (data.active ? " " + resetNote : ""),
        "Replace question")) return;
      return transact({replace: index}, index);
    }
    if (action === "start") {
      const size = Number(body.querySelector('[name="question-count"]:checked').value);
      const next = nextUnanswered(data, size);
      if (data.version === 1 && (!data.size || body.querySelector('[data-question="adaptive"]')?.checked)) {
        return transact({size, enabled: data.size ? data.enabled : true, adaptive: true}, next);
      }
      if (size !== data.size) return transact({size, enabled: data.size ? data.enabled : true}, next);
      index = next;
    } else if (action === "overview") index = null;
    else if (action === "previous") index--;
    else if (answer) {
      const next = index + 1 === data.size ? null : index + 1;
      if (answer !== data.answers[index]) {
        return transact({size: data.size, enabled: data.enabled, answers: {[index]: answer}}, next);
      }
      index = next;
    } else return;
    render();
  });
  return new Promise(resolve => {
    dialog.addEventListener("close", () => {
      dialog.remove();
      if (!data) return resolve({summary, changed});
      const {questions, answers, changed: lastChange, ...saved} = data;
      resolve({summary: saved, changed});
    }, {once: true});
    dialog.showModal();
    transact(undefined, null);
  });
}
