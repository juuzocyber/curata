import { formatTime, h, icon, request } from "./ui.js";

const number = n => n.toLocaleString();
const hits = (n, unit) => number(n) + " " + unit + (n === 1 ? "" : "s");
const pageSize = 12;
const votes = {more: "More like this", less: "Not interested", watched: "Already watched",
  misplaced: "Doesn’t belong here"};
const filters = {
  all: ["All updates", () => true],
  returns: ["With returns", row => row.returns > 0],
  repeated: ["Repeated headings", row => row.repeated],
  short: ["Short shelves", row => row.short],
  feedback: ["With feedback", row => row.items.some(item => item.feedback.length)]
};
const normalize = text => text.toLocaleLowerCase().normalize("NFD").replace(/\p{M}/gu, "");
const matches = (item, query) => normalize(item.title + " " + item.year).includes(query);
const search = (row, q) => normalize([row.heading, row.groupName].join(" ")).includes(q) ||
  row.items.some(item => matches(item, q));

function historyRow(row, draft, query) {
  const group = draft.groups.find(g => g.id === row.group);
  const editable = group?.rows.some(r => r.id === row.shelf && r.type === row.kind);
  const match = item => query && matches(item, query);
  const results = row.items.map(item =>
    '<li' + (match(item) ? ' class="rh-match"' : "") + '><span>' + h(item.title) +
    (item.year ? ' <small>' + h(item.year) + '</small>' : '') +
    (item.previous ? '<small class="rh-previous">Previously on ' + h(item.previous.heading) + ' · ' +
      h(formatTime(item.previous.at)) + '</small>' : "") +
    item.feedback.map(action => '<small class="rh-vote">' + h(votes[action]) + '</small>').join("") +
    '</span><span class="rh-tag ' + (item.returning ? 'back">Returning' : 'new">New') + '</span></li>').join("");
  const hidden = row.count - row.items.length;
  const fields = row.filters.length ? '<p class="rh-filters">' +
    row.filters.map(filter => '<span>' + h(filter) + '</span>').join("") + '</p>' : "";
  return '<details class="rh-row"' + (row.items.some(match) ? " open" : "") + '><summary>' +
    icon(row.kind === "movie" ? "film" : "tv", 19) + '<span class="rh-name"><strong>' + h(row.heading) +
    '</strong><small>' + h(row.groupName) + ' · ' + (row.kind === "movie" ? "Movies" : "Series") +
    ' · ' + h(formatTime(row.at)) + '</small></span><span class="rh-tally">' +
    (row.short ? '<span class="rh-tag">' + row.count + ' of ' + row.target + '</span>' : "") +
    (row.repeated ? '<span class="rh-tag">Repeated heading</span>' : "") +
    '<span>' + number(row.count - row.returns) + ' new · ' + number(row.returns) + ' returning</span></span>' +
    icon("down", 16) + '</summary><div class="rh-body">' +
    (row.short ? '<div class="rh-note">This shelf had room for ' + (row.target - row.count) +
      ' more.' + (fields ? ' These filters were active when it was published.' + fields :
        ' There may have been too few eligible titles.') + '</div>' : "") +
    (results ? '<ul>' + results + '</ul>' : "") +
    (hidden ? '<p>' + hits(hidden, "hidden title") + ' omitted.</p>' : "") +
    (editable ? '<button type="button" class="btn ghost" data-builder="select-row" data-group="' +
      h(row.group) + '" data-row="' + h(row.shelf) + '">' + icon("sliders", 15) + 'Edit draft shelf</button>' : "") +
    '</div></details>';
}

function openingShare(rows) {
  const count = rows.reduce((sum, row) => sum + Math.min(5, row.count), 0);
  const returning = rows.reduce((sum, row) => sum + row.openingReturns, 0);
  return count ? Math.round((count - returning) / count * 100) + "%" : "";
}

function overview(rows, previous) {
  const total = rows.reduce((sum, row) => sum + row.count, 0);
  const returns = rows.reduce((sum, row) => sum + row.returns, 0);
  const fresh = total - returns;
  return '<div class="rh-overview"><div class="rh-mix"><div><span><strong>' + number(fresh) +
    '</strong> New picks</span><span><strong>' + number(returns) + '</strong> Returning</span></div>' +
    '<progress max="' + total + '" value="' + fresh + '" aria-label="New picks" aria-valuetext="' +
    fresh + ' of ' + total + ' recommendations"></progress></div>' +
    ["repeated", "short"].map(key =>
      '<button type="button" data-rh-jump="' + key + '"><strong>' + number(rows.filter(filters[key][1]).length) +
      '</strong><span>' + filters[key][0] + ' ' + icon("chevron", 14) + '</span></button>').join("") +
    '</div><div class="rh-summary"><p>In the first five spots on each shelf, <strong>' + openingShare(rows) +
    '</strong> of picks were new' + (previous ? ', compared with ' + previous + ' in the previous 7 days.' : '.') +
    '</p><details class="rh-help"><summary>' + icon("info", 15) + 'How it works</summary>' +
    '<p>Each spot on a published recommendation shelf counts once per update. A title is returning if it appeared on any ' +
    'recommendation shelf in the previous 30 days. Repeated headings use the same wording and format, even for a theme you kept.</p>' +
    '<p>A short shelf had fewer picks than its published target. Dates come from saved homepage versions. ' +
    'Previews, manual collections and pinned shelves are excluded. These counts describe what Curata recommended. ' +
    'They don’t measure viewing. Saved feedback shows your current choices across all dates.</p></details></div>';
}

export class RecommendationHistory {
  days = 7;
  filter = "all";
  query = "";
  limit = pageSize;
  version = 0;

  // A background preview can redraw Studio while a search or disclosure has focus.
  preserve() {
    const root = this.root;
    if (!root?.isConnected) return;
    const selector = "input, select, button, summary";
    const focus = [...root.querySelectorAll(selector)].indexOf(document.activeElement);
    const open = [...root.querySelectorAll("details")].map(el => el.open);
    const top = root.scrollTop;
    const cursor = root.querySelector("input")?.selectionStart;
    return () => {
      this.root?.querySelectorAll("details").forEach((el, i) => { el.open = Boolean(open[i]); });
      const field = this.root?.querySelectorAll(selector)[focus];
      field?.focus({preventScroll:true});
      if (field?.type === "search" && cursor != null) field.setSelectionRange(cursor, cursor);
      if (this.root) this.root.scrollTop = top;
    };
  }

  async refresh() {
    const version = ++this.version;
    this.data = null;
    this.failed = false;
    this.render();
    try {
      const data = await request("/api/recommendation-history");
      if (version !== this.version) return;
      this.data = data;
    } catch {
      if (version !== this.version) return;
      this.failed = true;
    }
    this.render();
  }

  mount(root, draft) {
    this.root = root;
    this.draft = draft;
    if (!root) return;
    root.onclick = e => {
      const btn = e.target.closest("button");
      if (!btn) return;
      if (btn.hasAttribute("data-rh-days")) {
        this.days = Number(btn.dataset.rhDays);
        this.limit = pageSize;
        this.render();
        root.querySelector('[data-rh-days="' + this.days + '"]').focus({preventScroll:true});
      } else if (btn.dataset.rhJump) {
        this.filter = btn.dataset.rhJump;
        this.limit = pageSize;
        root.querySelector("select").value = this.filter;
        this.list();
        root.querySelector("select").focus();
      } else if (btn.hasAttribute("data-rh-reset")) {
        this.filter = "all";
        this.query = "";
        this.limit = pageSize;
        this.render();
        root.querySelector("input")?.focus();
      } else if (btn.hasAttribute("data-rh-more")) {
        const previous = this.limit;
        this.limit += pageSize;
        this.list(true);
        root.querySelectorAll(".rh-row summary")[previous]?.focus();
      }
    };
    root.oninput = e => {
      if (!e.target.matches('input[type="search"]')) return;
      this.query = e.target.value;
      this.limit = pageSize;
      this.list();
    };
    root.onchange = e => {
      if (!e.target.matches("select")) return;
      this.filter = e.target.value;
      this.limit = pageSize;
      this.list();
    };
    this.render();
  }

  render() {
    if (!this.root?.isConnected) return;
    const data = this.data;
    const heading = '<h2>Recommendation history</h2>';
    if (!data) {
      this.root.innerHTML = heading + (this.failed ?
        '<p role="alert">History couldn’t load. Try Refresh again.</p>' :
        '<p role="status">Loading your published shelves…</p>');
      return;
    }
    this.rows = data.rows.filter(row => row.at >= data.asOf - this.days * 86400);
    const range = '<div class="rh-range" role="group" aria-label="History period">' +
      [7,30].map(days => '<button type="button" data-rh-days="' + days + '" aria-pressed="' +
        (days === this.days) + '">' + days + ' days</button>').join("") + '</div>';
    const header = '<div class="rh-header">' + heading + range + '</div>';
    const saved = '<button class="btn ghost" type="button" data-builder="saved-feedback">Saved feedback (' +
      number(data.feedbackCount) + ')</button>';
    const limited = data.limited ? '<p class="rh-note">Only the latest updates fit in this review. Older returns may be missing.</p>' : "";
    if (!this.rows.length) {
      this.root.innerHTML = header + limited + '<div class="rh-empty">' + icon("clock", 26) +
        (data.published ? '<h3>No recommendation updates in the last ' + this.days +
          ' days</h3><p>Manual collections, pinned shelves and draft previews stay out of History.</p>' +
          (this.days === 7 && data.rows.length ? '<button type="button" class="btn secondary" data-rh-days="30">See 30 days</button>' : "") :
          '<h3>History starts when you publish</h3><p>After you publish, come back to see which picks are new and which shelves repeat.</p>' +
          '<button class="btn secondary" type="button" data-builder="view" data-key="draft">View proposed homepage</button>') +
        saved + '</div>';
      return;
    }
    const previous = this.days === 7 && !data.limited ? openingShare(data.rows.filter(row =>
      row.at >= data.asOf - 14 * 86400 && row.at < data.asOf - 7 * 86400)) : "";
    this.root.innerHTML = header + limited + overview(this.rows, previous) +
      '<div class="rh-subhead"><h3>Shelf updates</h3>' + saved + '</div>' +
      '<div class="rh-tools"><label>' + icon("search", 17) +
      '<input aria-label="Search by title, shelf or group" type="search" placeholder="Search titles, shelves or groups" maxlength="160" value="' +
      h(this.query) + '"></label><select aria-label="Filter shelf updates">' +
      Object.entries(filters).map(([key, [label, check]]) => '<option value="' + key + '"' +
        (this.filter === key ? ' selected' : '') + '>' + label + ' (' + number(this.rows.filter(check).length) + ')</option>').join("") +
      '</select></div><p class="rh-count" role="status"></p><div class="rh-results"></div>';
    this.list();
  }

  list(append = false) {
    const query = normalize(this.query.trim());
    const rows = this.rows.filter(row => filters[this.filter][1](row) && (!query || search(row, query)));
    this.root.querySelector(".rh-count").textContent = hits(rows.length, "update") + " · Last " + this.days + " days";
    const results = this.root.querySelector(".rh-results");
    const offset = append ? this.limit - pageSize : 0;
    if (append) results.querySelector("[data-rh-more]")?.remove();
    else results.replaceChildren();
    results.insertAdjacentHTML("beforeend", rows.length ?
      rows.slice(offset, this.limit).map(row => historyRow(row, this.draft, query)).join("") +
      (rows.length > this.limit ? '<button type="button" class="btn secondary" data-rh-more>Show more updates</button>' : "") :
      '<div class="rh-empty"><h3>No matching updates</h3><p>Try a shorter title or a different filter.</p>' +
      '<button class="btn secondary" type="button" data-rh-reset>Clear search and filters</button></div>');
  }
}
