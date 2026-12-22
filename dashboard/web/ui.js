export const app = document.querySelector("#app");
const toast = document.querySelector("#toast");
let toastTimer;
const paths = {
  arrow: '<path d="M5 12h14m-6-6 6 6-6 6"/>',
  back: '<path d="M19 12H5m6-6-6 6 6 6"/>',
  check: '<path d="m5 12 4 4L19 6"/>',
  eye: '<path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6Z"/><circle cx="12" cy="12" r="2.5"/>',
  eyeoff: '<path d="m3 3 18 18M10 6.3c.7-.2 1.4-.3 2-.3 6.5 0 10 6 10 6-.6 1-1.5 2-2.5 2.8M6.2 7.8C3.5 9.4 2 12 2 12s3.5 6 10 6c1.4 0 2.6-.3 3.7-.7"/>',
  external: '<path d="M13 5h6v6m0-6-9 9"/><path d="M19 13v5a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h5"/>',
  lock: '<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 1 1 8 0v3"/>',
  film: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16m10-16v16M3 10h4m-4 4h4m10-4h4m-4 4h4"/>',
  tv: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M9 22h6"/>',
  layout: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18m-12 0v11"/>',
  menu: '<path d="M5 6h14M5 12h14M5 18h10"/>',
  sliders: '<path d="M4 7h9m4 0h3M4 12h3m4 0h9M4 17h11m4 0h1"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="17" r="2"/>',
  refresh: '<path d="M20 7v5h-5M4 17v-5h5"/><path d="M6.1 8a7 7 0 0 1 11.4-2L20 9m-16 6 2.5 3A7 7 0 0 0 18 16"/>',
  history: '<path d="M3 5v5h5M3.5 10a8.5 8.5 0 1 1 1.7 7M12 7v5l3 2"/>',
  clock: '<circle cx="12" cy="12" r="8"/><path d="M12 7v5l3 2"/>',
  pin: '<path d="m10 15-5 5m4-13 8 8m-9-7 3-3 3 1 3-2 3 3-2 3 1 3-3 3-3-1-2 2-4-4 2-2-1-3z"/>',
  spark: '<path d="M12 2v5m0 10v5M2 12h5m10 0h5m-17 7 3-3m8-8 3-3M5 5l3 3m8 8 3 3"/>',
  plug: '<path d="M9 3v5m6-5v5M7 8h10v3a5 5 0 0 1-10 0V8Zm5 8v5"/>',
  server: '<rect x="4" y="4" width="16" height="7" rx="2"/><rect x="4" y="13" width="16" height="7" rx="2"/><path d="M8 7.5h.1m-.1 9h.1"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  minus: '<path d="M5 12h14"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  chevron: '<path d="m9 6 6 6-6 6"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  up: '<path d="m6 15 6-6 6 6"/>',
  upload: '<path d="M12 19V5m-6 6 6-6 6 6"/>',
  grip: '<circle cx="9" cy="5" r=".7"/><circle cx="15" cy="5" r=".7"/><circle cx="9" cy="12" r=".7"/><circle cx="15" cy="12" r=".7"/><circle cx="9" cy="19" r=".7"/><circle cx="15" cy="19" r=".7"/>',
  layer: '<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5"/>',
  compare: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M12 5v14"/>',
  checkcircle: '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/>',
  logout: '<path d="M10 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4m5-12 4 4-4 4m4-4H9"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 4H6a2 2 0 0 0-2 2v10"/>',
  trash: '<path d="M4 7h16M10 4h4m-8 3 1 13h10l1-13M10 11v5m4-5v5"/>',
  search: '<circle cx="10.5" cy="10.5" r="5.5"/><path d="m15 15 4 4"/>',
  more: '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
};

export const icon = (name, size = 18) =>
  '<svg aria-hidden="true" width="' + size + '" height="' + size +
  '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">' +
  (paths[name] || "") + "</svg>";
export const switchState = () => '<span class="switch-state" aria-hidden="true">' + icon("check", 15) +
  '<span class="state-on">ON</span><span class="state-off">OFF</span></span>';
export const h = (value = "") =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
export const selected = (chosen, option) => String(chosen) === String(option) ? " selected" : "";
export const cls = (flag, name) => flag ? " " + name : "";
export const busy = (job) => Boolean(job && ["queued", "running"].includes(job.status));
export const trackerLabels = {trakt: "Trakt", mdblist: "MDBList", pmdb: "PublicMetaDB", simkl: "SIMKL"};
const trackerLogos = {trakt: "trakt.svg", mdblist: "mdblist.ico", pmdb: "pmdb.svg", simkl: "simkl.ico"};
// These marks decorate an adjacent text label. The type-only build ships without provider artwork.
export function trackerIcon(source, size = 18) {
  if (document.documentElement.dataset.art === "type" || !Object.hasOwn(trackerLogos, source)) return "";
  return '<img src="/assets/' + trackerLogos[source] + '" width="' + size + '" height="' + size + '" alt="">';
}
// Only allow SIMKL title pages. URL values can originate in historic previews.
export function simklLink(title, url) {
  if (!title || typeof url !== "string" ||
      !/^https:\/\/simkl\.com\/(movies|tv|anime)\/[1-9]\d*(?:\/[a-z0-9-]+)?\/?$/.test(url)) return "";
  return '<a class="simkl-source" target="_blank" rel="noopener noreferrer" href="' + h(url) + '">' +
    trackerIcon("simkl", 16) + '<span>' + h(title) + ' on SIMKL</span>' +
    icon("external", 13) + '</a>';
}
// An explicitly empty selector means no active history, even if a second account is saved.
export const activeTracker = ({integrations}) => integrations.active_tracker ??
  (integrations.trakt?.connected || integrations.trakt?.cached ? "trakt" : "");
export const request = async (path, body) => {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "The request could not finish.");
  return payload;
};

export const button = (label, action, {kind = "secondary", glyph = "", extra = "", disabled = false} = {}) =>
  '<button type="button" class="btn ' + kind + '" data-action="' + action + '" ' + extra +
  (disabled ? " disabled" : "") + ">" + (glyph ? icon(glyph, 16) : "") + h(label) + "</button>";

export const status = (label, kind = "") =>
  '<span class="status ' + kind + '"><span class="status-dot"></span>' + h(label) + "</span>";

export function aiStatus(runtime) {
  if (!runtime || runtime.state === "standard") return status("Standard discovery", "quiet");
  if (runtime.state === "invalid") return status("AI settings need attention", "quiet");
  if (runtime.state === "over_budget") return status("AI configured · budget limit", "quiet");
  if (runtime.active) return status(runtime.simulated ? "AI simulation" : "AI active", "good");
  return status("AI configured · inactive", "quiet");
}
// AI availability comes from the server (profile.ai_features): coming_soon (the deployment cannot run it yet),
// not_connected (OpenRouter missing), disabled (switched off by the owner) or available.
const AI_STATES = {coming_soon: ["Coming soon", "lock"], not_connected: ["Not connected", "plug"], disabled: ["Disabled", ""]};
export const aiFeature = (profile, key) => profile?.ai_features?.[key] || "coming_soon";
export const aiSoon = (profile, key) => aiFeature(profile, key) === "coming_soon";
export function aiBadge(state) {
  const entry = AI_STATES[state];
  return entry ? '<span class="ai-badge" data-ai-state="' + state + '">' + (entry[1] ? icon(entry[1], 11) : "") + h(entry[0]) + "</span>" : "";
}
export const brand = () => '<div class="brand"><img src="/assets/curata-wordmark.svg" width="112" height="25" alt="Curata"></div>';
export const formatTime = (n) => n ? new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(n * 1000) : "";

export function notice(message, error = false) {
  clearTimeout(toastTimer);
  toast.hidden = false;
  toast.classList.toggle("error", error);
  toast.textContent = message;
  toastTimer = setTimeout(() => { toast.hidden = true; }, 4700);
}

export function focusTitle() {
  document.querySelector("main h1")?.focus({ preventScroll: true });
  window.scrollTo(0, 0);
}

export function confirmAction(title, message, action) {
  const dialog = document.querySelector("#confirmation");
  if (dialog.open) return Promise.resolve(false);
  dialog.querySelector("h2").textContent = title;
  dialog.querySelector("p").textContent = message;
  dialog.querySelector('[value="confirm"]').textContent = action;
  dialog.returnValue = "cancel";
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "confirm"), {once: true});
  });
}

export function withButton(el, task) {
  if (!el || el.disabled) return Promise.resolve();
  const hadFocus = document.activeElement === el;
  el.disabled = true;
  return Promise.resolve().then(task).finally(() => {
    if (el.isConnected) {
      el.disabled = false;
      if (hadFocus && document.activeElement === document.body) el.focus();
    }
  });
}
