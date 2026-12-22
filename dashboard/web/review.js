import { h, icon, confirmAction, request, formatTime } from "./ui.js";
import { sampleCover } from "./onboarding-preview.js";

const levels = {0:"Automatic", 10:"Quick", 25:"Detailed", 50:"Comprehensive"};
const modes = {
  before: ["Before and after", "P14.3 rules and the latest Standard Discovery, with the same cached candidates available."],
  saved: ["Week from saved preview", "Keep your last Standard proposal for this draft, even if it used an earlier library. Later visits use the current library and ignore any single-event sample."],
  week: ["New week", "Generate a fresh starting page from your saved draft, then advance through due groups."],
  both: ["Taste · full homepage", "Compare two answer levels through theme selection and ranking."],
  themes: ["Taste · themes only", "Only collection choices can use your answers."],
  order: ["Taste · ranking only", "Personal scores compete for places within eligible shelves."],
  fixed: ["Taste · same titles", "Reorder the opening ten after selection. Reveal to see which individual answers changed the order."],
  consensus: ["Experiment · shared interests", "Try a stronger link when two other titles in your profile point to the same story or candidate. Only single-seed shelves can trigger it."],
  links: ["Experiment · story links", "Compare Standard with a more selective interpretation of each seed."],
  editor: ["Experiment · collections", "Compare Standard with a second collection considered for some automatic slots."],
  lab: ["Experiment · wider search", "Test deeper cached matches, stronger story weights and alternative collections together."],
};
const neutral = {both:"Both", neither:"Neither", unsure:"Unsure", unfamiliar:"Unfamiliar", skip:"Skip"};
const control = (label, key, kind="secondary", disabled=false, pressed=null) =>
  '<button type="button" class="btn '+kind+'" data-review="'+h(key)+'"'+(disabled?' disabled':'')+
  (pressed === null ? "" : ' aria-pressed="'+pressed+'"')+'>'+h(label)+'</button>';
const options = (name, label, list, value) => '<label>'+label+'<select data-setting="'+name+'">'+
  Object.entries(list).map(([id, text]) => '<option value="'+id+'"'+(String(value)===id?' selected':'')+'>'+h(text)+'</option>').join("")+'</select></label>';
const same = (a,b) => a && b && a.name===b.name && JSON.stringify(a.items)===JSON.stringify(b.items);

export class Review {
  constructor(data, personal) {
    this.data = data;
    this.personal = personal;
    this.mode = "before";
    this.left = 0;
    this.right = 10;
    this.limit = 10;
    this.votes = {};
    this.answers = false;
    this.photos = false;
    this.changes = false;
    this.flips = Array.from({length:50}, () => Math.random() < .5);
  }

  mount(root) {
    this.root = root;
    root.onclick = e => {
      const btn = e.target.closest("[data-review]");
      if (btn && !this.pending) this.act(btn.dataset.review);
    };
    root.onchange = e => {
      const key = e.target.dataset.setting;
      if (!key || this.pending) return;
      this[key] = key==="mode" ? e.target.value : Number(e.target.value);
      this.draw();
      root.querySelector('[data-setting="'+key+'"]')?.focus();
    };
    this.draw();
  }

  async call(data) {
    this.pending = true;
    this.root.querySelectorAll("button,select").forEach(el=>el.disabled=true);
    this.root.querySelector(".review-note").textContent = ["answer","delete","end"].includes(data.action) ?
      "Saving…" : "Checking the cached titles and preparing the shelves…";
    try {
      return await request("/api/review", data);
    } finally { this.pending = false; }
  }

  async act(key) {
    const [task,arg] = key.split("/");
    this.error = "";
    let focus = null;
    try {
      if (task==="open") {
        this.answers = true;
        this.q = this.data.questions.slice(0,this.limit).findIndex((_,i)=>this.data.answers[i]===undefined);
        if (this.q<0) this.q=0;
      } else if (task==="close") this.answers = false;
      else if (task==="level") {
        this.limit=Number(arg);
        this.q=Math.min(this.q,this.limit-1);
      } else if (task==="delete") {
        if (!await confirmAction("Delete all review answers?", "This clears the 50 questions and closes any comparison. Viewing history and saved previews stay intact.", "Delete answers")) return;
        this.data=await this.call({action:"delete"});
        this.q=0;
      } else if (task==="answer") {
        this.data=await this.call({action:"answer",index:this.q,value:arg});
        this.q=Math.min(this.limit-1,this.q+1);
        focus = ".review-question h2";
      } else if (task==="q") this.q=Number(arg);
      else if (task==="start") {
        this.frame=await this.call({action:"start",mode:this.mode,left:this.left,right:this.right});
        this.votes={};
        this.revealed=false;
        this.previous=false;
        this.changes=false;
      } else if (task==="end") {
        this.data=await this.call({action:"end"});
        this.frame=null;
        this.votes={};
      } else if (task==="vote") this.votes[this.frame.index]=arg;
      else if (task==="photos") this.photos=!this.photos;
      else if (task==="previous") { this.previous=!this.previous; this.changes=false; }
      else if (task==="changes") this.changes=!this.changes;
      else if (task==="visit" || task==="reveal") {
        const reveal = task==="reveal" || this.revealed;
        const frame=await this.call({action:"view",key:this.frame.key,index:task==="visit"?Number(arg):this.frame.index,reveal});
        this.frame=frame;
        this.revealed=reveal;
      }
    } catch(err) {
      this.error=err.message;
      if(task==="end") this.frame=null;
    }
    this.draw();
    if (focus) this.root.querySelector(focus)?.focus({preventScroll:true});
    if (["start","visit","end","open","close"].includes(task)) this.root.scrollIntoView({block:"start"});
  }

  setup() {
    const pair=["themes","order","both"].includes(this.mode);
    const saved = Object.keys(this.data.answers).length;
    const counts = Object.fromEntries(Object.entries(levels).map(([n,label])=>[n,label+" · "+n]));
    return '<section><h2>Start a review</h2><div class="review-options">'+
      options("mode","Compare or simulate",Object.fromEntries(Object.entries(modes).map(([k,v])=>[k,v[0]])),this.mode)+
      (pair?options("left","First level",counts,this.left):"")+
      (pair || this.mode==="fixed" || this.mode==="week" ? options("right",pair?"Second level":"Answer level",counts,this.right):"")+
      '</div><p>'+h(modes[this.mode][1])+'</p><div class="taste-actions">'+
      control(["week","saved"].includes(this.mode)?"Start week":"Compare blind","start","primary")+
      '<small>Seven days · Cached titles only · No publishing</small></div></section>'+
      '<section><div class="review-start"><div><h2>Optional taste questions</h2><p>'+saved+
      ' of 50 saved · '+(this.data.tracker?"Uses your synced history":"Works without a tracker")+'</p></div>'+
      control(saved?"Edit answers":"Try Quick","open")+'</div><p class="review-caption">Automatic ignores answers. Quick uses the first 10, Detailed the first 25 and Comprehensive all 50. Only choosing one side changes scores. Other answers stay neutral.</p>'+
      (saved?control("Delete all answers","delete","ghost"):"")+'</section>'+
      '<p>Answers stay with this owner and only affect these comparisons. Studio, Simulate next and your draft are unchanged. Both sides use the same history, filters, library and starting time. Later visits follow each page’s own exposures.</p>';
  }

  questionnaire() {
    const q=this.data.questions[this.q], a=this.data.answers[this.q];
    const pick=(k,label)=>control(label,"answer/"+k,"secondary",false,k===a);
    const sides=[pick("left",q.left),pick("right",q.right)];
    const count=Object.keys(this.data.answers).filter(i=>Number(i)<this.limit).length;
    return '<section class="review-question"><div class="review-start"><div class="review-levels">'+
      [10,25,50].map(n=>control(levels[n]+" · "+n,"level/"+n,"ghost",false,this.limit===n)).join("")+
      '</div>'+control("Done","close","primary")+'</div><p>Question '+(this.q+1)+' of '+this.limit+' · '+count+' saved</p>'+
      '<h2 tabindex="-1">'+h(q.prompt)+'</h2><div class="taste-grid">'+(this.flips[this.q]?sides.reverse():sides).join("")+
      '</div><div class="taste-actions">'+Object.entries(neutral).map(([k,v])=>pick(k,v)).join("")+'</div>'+
      '<div class="review-start review-foot">'+control("Previous","q/"+(this.q-1),"secondary",!this.q)+
      options("q","Jump to",Object.fromEntries(this.data.questions.slice(0,this.limit).map((_,i)=>[i,"Question "+(i+1)+(this.data.answers[i]?" ✓":"")])),this.q)+
      (this.q+1<this.limit?control("Next","q/"+(this.q+1)):this.limit<50?control("Go deeper","level/"+(this.limit===10?25:50)):control("Finish","close","primary"))+
      '</div></section><p>Picking an answer saves it immediately. Choose Skip to clear its influence. You can revisit any question or compare a shorter level without losing answers.</p>';
  }

  shelf(row, label) {
    const title=(v)=>h(v.name)+(v.year?" <small>"+h(v.year)+"</small>":"");
    const photo=(item)=>this.photos && item.poster?'<img loading="lazy" alt="" src="'+h(item.poster.replace("/w500/","/w185/"))+'">':"";
    return '<article><div class="review-meta">'+h(label)+(row.status==="last_good"?" · Retained":"")+'</div><h3>'+h(row.name)+'</h3>'+
      (row.items.length?'<ol>'+row.items.slice(0,5).map(item=>'<li>'+photo(item)+title(item)+'</li>').join("")+'</ol>':'<p>No matching cached titles</p>')+
      (row.items.length>5?'<details><summary>All '+row.items.length+' titles</summary><ol start="6">'+row.items.slice(5).map(v=>'<li>'+title(v)+'</li>').join("")+'</ol></details>':"")+
      (row.why || row.details?.length?'<details><summary>Why this shelf?</summary><p>'+h(row.why||"")+'</p>'+
        (row.details||[]).map(v=>'<p>'+h(v)+'</p>').join("")+'</details>':"")+
      (row.decisive?.length?'<p>Removing one answer at a time changed this order for questions '+row.decisive.join(", ")+'.</p>':"")+'</article>';
  }

  timeline() {
    const f=this.frame, pair=f.pages.length===2, votes=this.votes[f.index];
    const compare=this.previous && f.previous;
    const rows=f.pages[0].map((row,i)=>compare?[compare[i],row]:[row,f.pages[1]?.[i]]);
    const changed=rows.filter(([a,b])=>!same(a,b)).length;
    const labels=f.labels||["A","B"];
    const summary=f.due.length?"Due now · "+f.due.map(h).join(", "):"Frozen starting proposal";
    return '<section class="review-clock"><div class="review-start"><div><h2>'+(f.hours?"+"+f.hours+" hours":"Start")+
      ' · '+h(formatTime(f.at))+'</h2><p>'+summary+'</p></div>'+control("End review","end","ghost")+'</div>'+
      '<div class="taste-actions">'+control("Previous","visit/"+(f.index-1),"secondary",!f.index)+
      control(f.next===null?"Week complete":"Next · +"+f.next+"h","visit/"+(f.index+1),"primary",f.next===null)+
      control("Reset to start","visit/0","secondary",!f.index)+'</div>'+
      '<p class="review-caption">Draft '+f.revision+' · '+h(f.source.library)+' '+h(f.source.library_version||"")+
      ' · Future provider data is unknown. This week reuses cached evidence.</p>'+
      (pair?'<div class="review-vote"><h3>Which page would you open?</h3><div class="taste-actions">'+
       ["A","B","Tie","Neither"].map(v=>control(v,"vote/"+v,"secondary",!!f.labels,votes===v)).join("")+
       (!f.labels?control("Reveal and explain","reveal","ghost"):"")+'</div><p>'+
       (f.labels?"A · "+h(labels[0])+" &nbsp; B · "+h(labels[1])+"<br>":"")+
       (changed?changed+" of "+rows.length+" shelves changed.":"No visible gain here. Both pages match.")+
       ' Your vote stays in this tab and never trains the model.</p></div>':"")+
      '<div class="taste-actions">'+(f.previous?control(compare?"Current only":"Compare previous visit","previous","small"):"")+
      (pair||compare?control(this.changes?"Show all shelves":"Changes only","changes","small"):"")+
      (this.personal?control(this.photos?"Hide posters":"Load TMDB posters","photos","small"):"")+'</div></section>'+
      rows.map(([a,b])=>this.changes&&same(a,b)?"":'<section><div class="review-meta">'+h(a.group)+
        (f.index?(a.due?" · Due":" · Held"):"")+(pair&&same(a,b)?" · Both match":"")+'</div><div class="'+(b?"taste-grid":"")+'">'+
        this.shelf(a,compare?"Previous visit":b?"A · "+(f.labels?labels[0]:"First page"):labels[0])+
        (b?this.shelf(b,compare?"Current visit":"B · "+(f.labels?labels[1]:"Second page")):"")+
        '</div></section>').join("");
  }

  draw() {
    this.root.innerHTML='<div class="page-label">'+icon("lock",15)+' Local review</div><h1 tabindex="-1">'+
      (this.answers?"Taste questions":this.frame?h(modes[this.mode][0]):"Discovery review")+'</h1>'+
      '<div class="review-note" role="status">'+h(this.error||"")+'</div>'+
      (this.answers?this.questionnaire():this.frame?this.timeline():this.setup());
  }
}

const decisionNames = {created:"New shelf", reranked:"Reordered", fallback:"Kept Standard", protected:"Protected", held:"Held"};
const changed = row => row.first_difference != null;
function comparisonRow(before, after, expanded) {
  const a = before.items, b = after.items, first = after.first_difference;
  const why = after.reason || after.why;
  const length = Math.max(a.length, b.length);
  const rowTitle = (label, row) => `<span><small>${label} · ${row.items.length}${row.target ? " of "+row.target : ""}</small>
    <strong>${h(row.name)}</strong></span>`;
  const title = item => item ? `<span>${h(item.name)} <small>${h(item.year)}</small>
    ${item.why ? `<small class="match-proof">${h(item.why)}</small>` : ""}</span>` : '<span>—</span>';
  const positions = (begin,end) => Array.from({length:end-begin},(_,offset) => {
    const i = begin+offset;
    return `<li class="${a[i]?.id!==b[i]?.id ? "different" : ""}"><small>${i+1}</small>
      ${title(a[i])}${title(b[i])}</li>`;
  }).join("");
  const ideas = after.diagnostics.proposals || [];
  const proposals = ideas.length ? `<details><summary>Ideas considered (${ideas.length})</summary>
    ${ideas.map(item => `<p><strong>${h(item.title)}</strong> · ${h(item.eligible)} eligible
      ${item.reason ? " · "+h(item.reason) : ""}</p>`).join("")}</details>` : "";
  const difference = first ? "First difference at #"+first : length ? "Same titles" : "No matching titles";
  return `<details class="comparison-row" ${expanded ? "open" : ""} data-decision="${h(after.decision)}">
    <summary><span class="comparison-meta"><span>${h(before.group)} · ${before.type==="movie"?"Movies":"Series"}
    ${before.due ? " · Due now" : ""}</span><span>${h(decisionNames[after.decision])} · ${difference}</span></span>
    <span class="comparison-head">${icon("chevron",16)}${rowTitle("Standard",before)}${rowTitle("P16",after)}</span></summary>
    <div class="comparison-body"><p>${h(why)}</p>
      ${first && first>5 ? `<ol aria-label="First difference">${positions(first-1,first)}</ol>` : ""}
      <ol aria-label="Opening five">${positions(0,Math.min(5,length))}</ol>
      ${length>5 ? `<details><summary>Show positions 6–${length}</summary><ol start="6">${positions(5,length)}</ol></details>` : ""}
      ${before.why && before.why!==why ? `<p class="comparison-note">Standard · ${h(before.why)}</p>` : ""}
      ${proposals}
    </div></details>`;
}

function browseShelves(rows, photos) {
  return rows.map((row,i)=>{
    const title = `<div class="preview-row-head"><div><small>${h(row.group)} · ${row.type==="series"?"Series":"Movies"}
      ${row.due?" · Due now":row.decision==="held"?" · Held":""}</small><h3>${h(row.name)}</h3></div>`;
    const nav = (step,label,glyph) => `<button type="button" class="icon-button" data-move="${step}"
      aria-label="${label} titles in ${h(row.name)}">${icon(glyph,16)}</button>`;
    const controls = row.items.length>3 ? nav(-1,"Previous","back")+nav(1,"Next","arrow") : "";
    const cards = row.items.map((item,j)=>{
      const remote = photos && /^https:\/\/image\.tmdb\.org\/t\/p\/w500\/[a-zA-Z0-9_-]+\.[a-zA-Z0-9]+$/.test(item.poster);
      const image = remote ? item.poster.replace("/w500/","/w185/") : item.local_poster;
      const art = sampleCover("",item.name,92,138) + (image ?
        `<img loading="lazy" alt="" referrerpolicy="no-referrer" src="${h(image)}">` : "");
      return `<button type="button" class="poster-card" aria-pressed="false" data-title="${j}"
        title="${h(item.name)}"><span class="poster-image">${art}</span>
        <strong>${h(item.name)}</strong><small>${h(item.year)}</small></button>`;
    }).join("");
    return `<section class="preview-row" data-browse="${i}">${title}
      <div class="preview-row-tags">${row.items.length} titles ${controls}</div></div>
      ${cards ? `<div class="shelf-posters"><div class="poster-strip" role="group" aria-label="${h(row.name)}">
        ${cards}</div></div><p class="title-proof" role="status"></p>` : `<p>${h(row.why || "No matching titles")}</p>`}
      </section>`;
  }).join("");
}

export function compareDiscovery(root, revision, profile, onClose) {
  const dialog = document.createElement("dialog");
  dialog.className = "builder-dialog discovery-comparison";
  dialog.setAttribute("aria-labelledby","comparison-title");
  dialog.innerHTML = `<header class="builder-dialog-heading"><div><h2 id="comparison-title" tabindex="-1">Standard vs P16</h2>
    <p>${icon("lock",14)} Private comparison · No publishing or saved history changes</p></div>
    <button type="button" class="icon-button" aria-label="Close comparison" data-review="end">${icon("close")}</button></header>
    <div class="comparison-status" role="status"></div><div class="comparison-page"></div>`;
  root.append(dialog);
  dialog.showModal();
  const header = dialog.querySelector("h2"), message = dialog.querySelector('[role="status"]');
  const page = dialog.querySelector(".comparison-page");
  const endpoint = "/api/discovery-comparison";
  const artwork = profile.evaluation==="synthetic" && profile.evaluation_artwork===true;
  let frame, changesOnly = false, pending = false, mode = "p16", photos = artwork;
  const scroll = {};
  header.focus();
  const release = key => request(endpoint,{action:"end",key}).catch(()=>{});
  dialog.onclose = () => {
    if (frame) release(frame.key);
    dialog.remove();
    onClose();
    root.querySelector('[data-action="builder-compare-p16"]')?.focus({preventScroll:true});
  };
  function draw() {
    const [left,right] = frame.pages;
    const count = key => right.filter(r=>r.decision===key).length;
    const different = right.filter(changed).length;
    const featured = right.find(row=>row.decision==="created") || right.find(changed) ||
      right.find(row=>row.decision==="fallback") || right[0];
    const clock = !frame.index ? "Draft" : "+"+frame.hours+"h";
    const next = frame.next == null ? "No more rotations" : "Simulate +"+frame.next+"h";
    const library = frame.source.library==="built-in" ? "Metadata only" :
      `${h(frame.source.library)} ${h(frame.source.library_version)}`;
    const tab = (key,label,glyph) => `<button type="button" data-review="${key}" class="${key===mode?"current":""}"
      aria-pressed="${key===mode}">${icon(glyph,16)}${label}</button>`;
    const comparison = mode==="compare";
    page.innerHTML = `<div class="comparison-tools">
      <div><h3>${clock} · ${h(formatTime(frame.at))}</h3><p>${frame.due.length ?
          "Due now · "+frame.due.map(h).join(", ") : "Draft "+frame.revision+" · Same cached titles and preferences"}</p></div>
      <div class="comparison-buttons">${control("Previous","back","secondary",!frame.index)}
        ${control(next,"next","primary",frame.next==null)}</div></div>
      <div class="comparison-tools">
      <nav class="view-tabs" aria-label="Discovery view">${tab("p16","Browse P16","eye")}
        ${tab("standard","Standard","layer")}${tab("compare","Compare","compare")}</nav>
      <div class="comparison-buttons">
        ${!comparison && (artwork || profile.evaluation==="personal") ?
            control(photos ? "Hide TMDB posters" : "Load TMDB posters","photos","ghost",false,photos) : ""}
        ${!comparison && different ? control("First change","first","ghost") : ""}
        ${frame.due.length && right.some(row=>!row.due) ? control("Due shelves","due","ghost") : ""}
      </div>
      </div>
      <div class="comparison-scroll" tabindex="0" role="region" aria-label="${comparison ? "Compared shelves" : "Browse shelves"}">
      ${comparison ? `<div class="comparison-tools"><div><h3>${different} of ${right.length} shelves differ</h3>
      <p>${count("created")} new · ${count("reranked")} reordered · ${count("fallback")} kept Standard · ${count("protected")} protected · ${count("held")} held</p></div>
      ${control("Changes only","filter","secondary",!different,changesOnly)}</div>
      ${right.map((row,i)=>changesOnly&&!changed(row)?"":comparisonRow(left[i],row,row===featured)).join("")}` :
      browseShelves(mode==="p16"?right:left,photos)}
      <p class="comparison-note">${library} · Both pages start from the same draft and viewing history. Simulations use cached evidence and keep separate prior selections.</p>
      </div>`;
    page.querySelector(".comparison-scroll").scrollTop = scroll[frame.index+"-"+mode] || 0;
  }
  page.addEventListener("error", event=>{
    if (event.target.matches(".poster-image img")) event.target.remove();
  },true);
  page.onkeydown = event => {
    const tile = event.target.closest("[data-title]");
    if (tile && ["ArrowLeft","ArrowRight"].includes(event.key)) {
      event.preventDefault();
      (event.key==="ArrowRight"?tile.nextElementSibling:tile.previousElementSibling)?.focus();
    }
  };
  async function visit(index) {
    pending = true;
    message.textContent = frame ? "Checking the scheduled groups…" : "Building both pages from your saved draft…";
    page.querySelectorAll("button").forEach(el=>el.disabled=true);
    try {
      const result = await request(endpoint,frame ? {action:"view",key:frame.key,index} : {action:"start",revision});
      if (!dialog.open) { if (!frame) release(result.key); return; }
      frame = result;
      if (!frame.pages[1].some(changed)) changesOnly = false;
      message.textContent = "";
      draw();
      header.focus();
    } catch (err) {
      message.textContent = err.message;
      page.replaceChildren();
    } finally { pending = false; }
  }
  dialog.onclick = event => {
    const action = event.target.closest("[data-review]")?.dataset.review;
    if (action==="end") dialog.close();
    if (pending || !frame) return;
    const shelf = event.target.closest("[data-browse]");
    if (shelf) {
      const step = event.target.closest("[data-move]")?.dataset.move;
      const strip = shelf.querySelector(".poster-strip");
      if (step) strip.scrollBy({left:Number(step)*(strip.clientWidth+8)});
      const tile = event.target.closest("[data-title]");
      if (tile) {
        const selected = tile.getAttribute("aria-pressed")==="false";
        strip.querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed","false");
        tile.setAttribute("aria-pressed",String(selected));
        const row = frame.pages[mode==="p16"?1:0][shelf.dataset.browse];
        const item = row.items[tile.dataset.title];
        const proof = shelf.querySelector(".title-proof");
        proof.textContent = selected ? [item.name,item.year,item.why || row.why].filter(Boolean).join(" · ") : "";
        if (selected) proof.scrollIntoView({block:"nearest"});
      }
    }
    const panel = page.querySelector(".comparison-scroll");
    if (action==="first") {
      const i = frame.pages[1].findIndex(changed);
      const row = panel.querySelector('[data-browse="'+i+'"]');
      const slot = frame.pages[1][i].first_difference-1;
      row.scrollIntoView({block:"start"});
      const tile = row.querySelector('[data-title="'+slot+'"]');
      tile?.scrollIntoView({block:"nearest",inline:"nearest"});
      tile?.focus({preventScroll:true});
    }
    if (action==="due") {
      const due = frame.pages[1].findIndex(row=>row.due);
      const first = panel.querySelector('[data-browse="'+due+'"], .comparison-row:not([data-decision="held"])');
      first?.scrollIntoView({block:"start"});
    }
    if (["p16","standard","compare","photos","next","back"].includes(action)) {
      scroll[frame.index+"-"+mode] = panel.scrollTop;
    }
    if (["p16","standard","compare","photos"].includes(action)) {
      if (action==="photos") photos = !photos;
      else mode = action;
      draw();
      page.querySelector('[data-review="'+action+'"]').focus();
    }
    if (action==="next" || action==="back") visit(frame.index+(action==="next"?1:-1));
    if (action==="filter") {
      changesOnly = !changesOnly;
      draw();
      page.querySelector('[data-review="filter"]').focus();
    }
  };
  visit(0);
}
