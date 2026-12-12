"use strict";
// The annotation page. Talks only to the local server that served it (see evalset/annotate.py).
// All text from the set is put into the page with textContent, never parsed as HTML.

const $ = (id) => document.getElementById(id);

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = String(value);
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children) if (child !== null && child !== undefined) node.append(child);
  return node;
}

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  let data = {};
  try { data = await response.json(); } catch { /* not JSON */ }
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

let toastTimer;
function toast(message, error = false) {
  const box = $("toast");
  box.textContent = message;
  box.className = "show" + (error ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.className = ""; }, error ? 6000 : 2500);
}
const fail = (error) => toast(error && error.message ? error.message : String(error), true);
const toInt = (value, fallback) => {
  const n = parseInt(String(value).trim(), 10);
  return Number.isInteger(n) ? n : fallback;
};
const CJK = /[㐀-鿿豈-﫿]/;

// ---- state ----------------------------------------------------------------------------------

let S = null; // /api/state
let C = {items: [], summary: null}; // /api/spotcheck
const docById = () => Object.fromEntries(S.docs.map((d) => [d.id, d]));
const KIND_SHORT = {text_pdf: "文字版 PDF", slides: "课件", scan_pdf: "扫描版 PDF", photo: "照片", screenshot: "截图"};
const kindShort = (kind) => KIND_SHORT[kind] || kind;

const FILES = {qa: "qa.jsonl", rf: "refusal.jsonl", ocr: "ocr.jsonl", tb: "tables.jsonl"};
const R = {qa: [], rf: [], ocr: [], tb: []}; // records, in file order
const P = {qa: {}, rf: {}, ocr: {}, tb: {}}; // problems by record id
const current = {qa: null, rf: null, ocr: null, tb: null}; // record being edited; null = new
const dirty = {qa: false, rf: false, ocr: false, tb: false, spot: false};

async function loadState() {
  S = await api("/api/state");
  $("root").textContent = S.root;
  renderProgress();
  fillDocSelect();
}

async function refreshProgress() {
  S = await api("/api/state");
  renderProgress();
}

function renderProgress() {
  const names = [["qa.jsonl", "问答"], ["refusal.jsonl", "拒答"], ["ocr.jsonl", "OCR"], ["tables.jsonl", "表格"]];
  const parts = names.map(([file, label]) => `${label} ${S.counts[file] || 0}/${S.targets[file]}`);
  const drafts = Object.values(S.drafts).reduce((n, count) => n + count, 0);
  if (drafts) parts.push(`草稿待审 ${drafts}`);
  if (C.summary) parts.push(`抽查 ${C.summary.checked}/${C.summary.size}`);
  $("progress").textContent = `${parts.join(" · ")} · ${S.errors} 个错误 · ${S.warnings} 个提醒`;
  $("progress").className = S.errors ? "err" : "";
}

async function loadRecords(key) {
  const data = await api(`/api/records?file=${FILES[key]}`);
  R[key] = data.records;
  P[key] = data.problems;
  LISTS[key]();
}

function leave(key) {
  return !dirty[key] || confirm("这一条有改动还没保存。放弃这些改动吗？");
}

window.addEventListener("beforeunload", (event) => {
  if (Object.values(dirty).some(Boolean)) {
    event.preventDefault();
    event.returnValue = "";
  }
});

function showProblems(listId, problems) {
  $(listId).replaceChildren(...(problems || []).map((p) =>
    el("li", {class: p.includes("提醒：") ? "warning" : "", text: p})));
}

function fillSelect(select, options, short = false) {
  select.replaceChildren(...Object.entries(options).map(([value, label]) =>
    el("option", {value, text: `${value}：${short ? label.split("：")[0] : label}`})));
}

// The last question's language and type, for the next new question.
const LAST = (() => {
  try { return JSON.parse(localStorage.getItem("docmind.last") || "{}"); } catch { return {}; }
})();
function remember(key, record) {
  if (key !== "qa" && key !== "rf") return;
  LAST[key] = {lang: record.lang, type: record.type};
  try { localStorage.setItem("docmind.last", JSON.stringify(LAST)); } catch { /* storage off */ }
}
const lastOf = (key, field, fallback) => (LAST[key] && LAST[key][field]) || fallback;

function setOptional(record, key, value) {
  const text = (value || "").trim();
  if (text) record[key] = text; else delete record[key];
}

// ---- page viewer ----------------------------------------------------------------------------

const view = {doc: null, page: 1, zoom: "fit", text: localStorage.getItem("docmind.text") === "1"};
const pageListeners = [];

function fillDocSelect() {
  const select = $("doc");
  const keep = view.doc;
  const groups = {};
  for (const d of S.docs) (groups[d.kind] ||= []).push(d);
  select.replaceChildren(...Object.entries(groups).map(([kind, docs]) =>
    el("optgroup", {label: kindShort(kind)}, ...docs.map((d) =>
      el("option", {value: d.id, text: `${d.id}  ${d.title || d.file}`})))));
  if (keep && docById()[keep]) select.value = keep;
  else if (S.docs.length) showPage(S.docs[0].id, 1);
}

function showPage(docId, page, force = false) {
  const doc = docById()[docId];
  if (!doc) { toast(`没有登记文档 ${docId}`, true); return; }
  page = Math.min(Math.max(1, toInt(page, 1)), doc.pages);
  const changed = view.doc !== docId || view.page !== page;
  view.doc = docId;
  view.page = page;
  $("doc").value = docId;
  $("page").value = page;
  $("page").max = doc.pages;
  $("pages").textContent = `/ ${doc.pages}`;
  const scale = view.zoom === "3" ? 3 : 2;
  const img = $("pageimg");
  img.className = view.zoom === "fit" ? "fit" : "";
  if (changed || force) {
    img.src = `/api/page?doc=${encodeURIComponent(docId)}&page=${page}&scale=${scale}`;
    $("pageview").scrollTop = 0;
  }
  if (changed) for (const listener of pageListeners) listener();
}

$("doc").addEventListener("change", () => showPage($("doc").value, 1));
$("page").addEventListener("change", () => showPage(view.doc, $("page").value));
$("prev").addEventListener("click", () => showPage(view.doc, view.page - 1));
$("next").addEventListener("click", () => showPage(view.doc, view.page + 1));
$("zoom").addEventListener("change", () => { view.zoom = $("zoom").value; showPage(view.doc, view.page, true); });

// The page's text under the image: the PDF text layer, or the OCR prefill of an image.
let textToken = 0;
async function refreshText() {
  $("textpanel").classList.toggle("hidden", !view.text);
  $("texttoggle").classList.toggle("active", view.text);
  if (!view.text || !view.doc) return;
  const token = ++textToken;
  try {
    const data = await api(`/api/text?doc=${encodeURIComponent(view.doc)}&page=${view.page}`);
    if (token !== textToken) return;
    $("textsource").textContent = `${view.doc} 第 ${view.page} 页 · ${data.source}`;
    $("pagetext").textContent = data.text || "（这一页没有文字）";
  } catch (error) { fail(error); }
}
$("texttoggle").addEventListener("click", () => {
  view.text = !view.text;
  try { localStorage.setItem("docmind.text", view.text ? "1" : "0"); } catch { /* storage off */ }
  refreshText();
});
pageListeners.push(refreshText);

const FORMS = {qa: "qa-form", refusal: "rf-form", ocr: "ocr-form", tables: "tb-form"};
document.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
    event.preventDefault();
    const form = FORMS[activeTab];
    if (form) $(form).requestSubmit();
    return;
  }
  const target = event.target;
  if (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) return;
  if (event.key === "ArrowLeft" || event.key === "PageUp") showPage(view.doc, view.page - 1);
  if (event.key === "ArrowRight" || event.key === "PageDown") showPage(view.doc, view.page + 1);
});

// ---- tabs -----------------------------------------------------------------------------------

let activeTab = "qa";
function openTab(name) {
  activeTab = name;
  for (const button of document.querySelectorAll("#tabs button")) {
    button.classList.toggle("active", button.dataset.tab === name);
  }
  for (const tab of document.querySelectorAll(".tab")) {
    tab.classList.toggle("active", tab.id === `tab-${name}`);
  }
  if (name === "docs") renderDocs();
  if (name === "drafts") renderDrafts();
  if (name === "spot") openSpot();
  if (name === "tables") refreshPagePrefill().catch(fail);
  if (name === "ocr") renderOcrList();
}
for (const button of document.querySelectorAll("#tabs button")) {
  button.addEventListener("click", () => openTab(button.dataset.tab));
}

function listItem(key, record, ...parts) {
  const problems = P[key][record.id];
  const isCurrent = current[key] && current[key].id === record.id;
  return el("div", {
    class: "item" + (isCurrent ? " current" : ""),
    title: problems ? problems.join("\n") : null,
    onclick: () => { if (leave(key)) EDIT[key](record); },
  },
  problems ? el("span", {class: "bad", text: "⚠"}) : null,
  el("span", {class: "rid", text: record.id}),
  ...parts);
}

// ---- questions: qa and refusal ----------------------------------------------------------------

const langTouched = {qa: false, rf: false};
for (const key of ["qa", "rf"]) {
  $(`${key}-question`).addEventListener("input", () => {
    if (!langTouched[key]) $(`${key}-lang`).value = CJK.test($(`${key}-question`).value) ? "zh" : "en";
  });
  $(`${key}-lang`).addEventListener("change", () => { langTouched[key] = true; });
  $(`${key}-form`).addEventListener("input", () => { dirty[key] = true; });
  $(`${key}-filter`).addEventListener("input", () => LISTS[key]());
  $(`${key}-new`).addEventListener("click", () => { if (leave(key)) EDIT[key](null); });
  $(`${key}-delete`).addEventListener("click", () => deleteRecord(key).catch(fail));
}

function questionList(key, tags) {
  const needle = $(`${key}-filter`).value.trim().toLowerCase();
  const records = R[key].filter((r) => !needle || String(r.id).includes(needle)
    || String(r.question || "").toLowerCase().includes(needle));
  const items = records.map((r) => listItem(key, r,
    ...tags(r).map((t) => el("span", {class: "tag", text: t})), String(r.question || "")));
  $(`${key}-list`).replaceChildren(...items);
  if (!R[key].length) $(`${key}-list`).append(el("div", {class: "hint", text: "还没有题"}));
}

function fillQuestion(key, record, asDraft = false) {
  current[key] = asDraft ? null : record;
  $(`${key}-id`).textContent = asDraft ? "采纳时分配编号"
    : record ? `${record.id}${record.origin && record.origin !== "self" ? `（${S.labels.origins[record.origin] || record.origin}）` : ""}`
      : "新题（保存时分配编号）";
  $(`${key}-question`).value = record ? record.question || "" : "";
  $(`${key}-lang`).value = record ? record.lang || "zh" : lastOf(key, "lang", "zh");
  langTouched[key] = Boolean(record);
  for (const field of ["source", "source_license", "source_ref", "note"]) {
    $(`${key}-${field}`).value = record ? record[field] || "" : "";
  }
  const problems = record ? (asDraft ? D.problems[record.id] : P[key][record.id]) : null;
  showProblems(`${key}-problems`, problems);
}

function buildQuestion(key) {
  const record = current[key] ? {...current[key]} : {};
  record.question = $(`${key}-question`).value.trim();
  record.lang = $(`${key}-lang`).value;
  record.type = $(`${key}-type`).value;
  for (const field of ["source", "source_license", "source_ref"]) {
    setOptional(record, field, $(`${key}-${field}`).value);
  }
  const note = $(`${key}-note`).value;
  if (note) record.note = note; else delete record.note;
  return record;
}

// qa
let evidence = [];

function renderQaList() {
  questionList("qa", (r) => [r.type || "?", r.lang || "?", `${(r.evidence || []).length} 处`]);
}

function editQa(record, {jump = true, asDraft = false} = {}) {
  fillQuestion("qa", record, asDraft);
  $("qa-type").value = record ? record.type || "fact" : lastOf("qa", "type", "fact");
  $("qa-points").value = record ? (record.answer_points || []).join("\n") : "";
  // a new question starts with the page on the left as its answer location
  evidence = record ? (record.evidence || []).map((e) => ({...e}))
    : view.doc ? [{doc: view.doc, page: view.page}] : [];
  renderEvidence();
  typeHint();
  dirty.qa = false;
  if (!asDraft) setDraft("qa", null);
  renderQaList();
  if (record && jump && evidence.length) showPage(evidence[0].doc, evidence[0].page);
}

function typeHint() {
  $("qa-type-hint").textContent = S.labels.qa_types[$("qa-type").value] || "";
  $("rf-type-hint").textContent = S.labels.refusal_types[$("rf-type").value] || "";
}
$("qa-type").addEventListener("change", typeHint);
$("rf-type").addEventListener("change", typeHint);

function renderEvidence() {
  const rows = evidence.map((ev, index) => {
    const doc = el("select", {onchange: (e) => { ev.doc = e.target.value; dirty.qa = true; }},
      ...S.docs.map((d) => el("option", {value: d.id, text: d.id})));
    doc.value = ev.doc;
    const page = el("input", {type: "number", min: 1, class: "short", value: ev.page,
      oninput: (e) => { ev.page = toInt(e.target.value, ev.page); dirty.qa = true; }});
    const where = el("input", {class: "where", value: ev.where || "",
      placeholder: "where（可选）：例如 表 3 第 2 行、右下角的图",
      oninput: (e) => { ev.where = e.target.value; dirty.qa = true; }});
    return el("div", {class: "ev"},
      el("span", {text: `${index + 1}.`}), doc, el("span", {text: "第"}), page, el("span", {text: "页"}),
      where,
      el("button", {type: "button", text: "看", onclick: () => showPage(ev.doc, ev.page)}),
      el("button", {type: "button", text: "删", onclick: () => {
        evidence.splice(index, 1);
        dirty.qa = true;
        renderEvidence();
      }}));
  });
  $("qa-evidence").replaceChildren(...rows);
  if (!evidence.length) {
    $("qa-evidence").append(el("p", {class: "hint", text: "还没有。翻到答案所在的页，点「加上左边这一页」。"}));
  }
  updateSubmitLabel("qa");
}

$("qa-add-ev").addEventListener("click", () => {
  if (!view.doc) return;
  if (evidence.some((e) => e.doc === view.doc && e.page === view.page)) {
    toast("这一页已经在答案位置里了", true);
    return;
  }
  evidence.push({doc: view.doc, page: view.page});
  dirty.qa = true;
  renderEvidence();
});

function buildQa() {
  const record = buildQuestion("qa");
  record.answer_points = $("qa-points").value.split("\n").map((s) => s.trim()).filter(Boolean);
  record.evidence = evidence.map((e) => {
    const item = {doc: e.doc, page: e.page};
    if (e.where && e.where.trim()) item.where = e.where.trim();
    return item;
  });
  return record;
}

// refusal
function renderRfList() {
  questionList("rf", (r) => [r.type || "?", r.lang || "?"]);
}

let rfSearched = []; // keywords searched in all documents when the refusal was drafted

function editRf(record, {asDraft = false} = {}) {
  fillQuestion("rf", record, asDraft);
  $("rf-type").value = record ? record.type || "near_miss" : lastOf("rf", "type", "near_miss");
  $("rf-why").value = record ? record.why_absent || "" : "";
  rfSearched = record && Array.isArray(record.searched) ? [...record.searched] : [];
  renderSearched();
  typeHint();
  dirty.rf = false;
  if (!asDraft) setDraft("rf", null);
  renderRfList();
}

function renderSearched() {
  const box = $("rf-searched");
  if (!rfSearched.length) { box.replaceChildren(); return; }
  box.replaceChildren(el("span", {class: "hint", text: "起草时在全部文档里搜过的关键词（点一个再搜一次；搜得到的，备注里写了为什么不算答案）："}),
    ...rfSearched.map((word) => el("button", {type: "button", class: "kw", text: word,
      onclick: () => runSearch(word)})));
}

function runSearch(query) {
  openTab("search");
  $("search-query").value = query;
  $("search-form").requestSubmit();
}

function buildRf() {
  const record = buildQuestion("rf");
  record.why_absent = $("rf-why").value.trim();
  if (rfSearched.length) record.searched = rfSearched; else delete record.searched;
  return record;
}

$("rf-search").addEventListener("click", () => {
  openTab("search");
  $("search-query").focus();
});

// ---- OCR --------------------------------------------------------------------------------------

let ocrTarget = null; // {doc, page}
let ocrSource = null; // prefilled_from

function ocrDocs() {
  return S.docs.filter((d) => S.labels.ocr_kinds.includes(d.kind));
}

function renderOcrList() {
  const byPage = new Map(R.ocr.map((r) => [`${r.doc}#${r.page}`, r]));
  const items = [];
  for (const d of ocrDocs()) {
    for (let page = 1; page <= d.pages; page++) {
      const record = byPage.get(`${d.id}#${page}`);
      const waiting = !(record && (record.text || "").trim())
        && D.ocr.find((r) => r.doc === d.id && r.page === page);
      const isCurrent = ocrTarget && ocrTarget.doc === d.id && ocrTarget.page === page;
      items.push(el("div", {
        class: "item" + (isCurrent ? " current" : ""),
        title: record && P.ocr[record.id] ? P.ocr[record.id].join("\n") : null,
        onclick: () => {
          if (!leave("ocr")) return;
          if (waiting) reviewDraft("ocr", waiting); else openOcr(d.id, page);
        },
      },
      record && P.ocr[record.id] ? el("span", {class: "bad", text: "⚠"}) : null,
      el("span", {class: "rid", text: record ? record.id : "未标"}),
      el("span", {class: "tag", text: `${d.id} ${kindShort(d.kind)}${d.pages > 1 ? ` 第 ${page} 页` : ""}`}),
      waiting ? el("span", {class: "unsure", text: "有初稿待核对"}) : null,
      d.title || d.file));
    }
  }
  const ocrIds = new Set(ocrDocs().map((d) => d.id));
  for (const r of R.ocr) {
    if (!ocrIds.has(r.doc)) items.push(listItem("ocr", r, el("span", {class: "tag", text: `${r.doc} 第 ${r.page} 页`})));
  }
  $("ocr-list").replaceChildren(...items);
  const done = R.ocr.length;
  $("ocr-list").prepend(el("div", {class: "hint", text: `已标 ${done} 页，目标 20 页（10 张截图、10 张拍屏）`}));
}

function openOcr(docId, page, asDraft = null) {
  const saved = R.ocr.find((r) => r.doc === docId && r.page === page) || null;
  const record = asDraft || saved;
  current.ocr = asDraft ? null : saved;
  ocrTarget = {doc: docId, page};
  const taken = saved && (saved.text || "").trim();
  $("ocr-id").textContent = asDraft
    ? saved ? `${saved.id}（${taken ? "这一页已经标过，不能再采纳" : "采纳时填进这一条"}）` : "采纳时分配编号"
    : record ? record.id : "新（保存时分配）";
  $("ocr-doc").textContent = docId;
  $("ocr-page").textContent = page;
  $("ocr-text").value = record ? record.text || "" : "";
  $("ocr-note").value = record ? record.note || "" : "";
  ocrSource = record ? record.prefilled_from || null : null;
  $("ocr-source").textContent = ocrSource ? `预填来自 ${ocrSource}` : "";
  countOcr();
  showProblems("ocr-problems", record ? (asDraft ? D.problems : P.ocr)[record.id] : null);
  dirty.ocr = false;
  if (!asDraft) setDraft("ocr", null);
  renderOcrList();
  showPage(docId, page);
}

function clearOcr() {
  current.ocr = null;
  ocrTarget = null;
  ocrSource = null;
  for (const id of ["ocr-id", "ocr-doc", "ocr-page", "ocr-source"]) $(id).textContent = "";
  $("ocr-text").value = "";
  $("ocr-note").value = "";
  countOcr();
  showProblems("ocr-problems", null);
  dirty.ocr = false;
  setDraft("ocr", null);
  renderOcrList();
}

function countOcr() {
  const chars = $("ocr-text").value.replace(/\s/g, "").length;
  $("ocr-count").textContent = `${chars} 个字符（不算空白）`;
}
$("ocr-text").addEventListener("input", countOcr);
$("ocr-form").addEventListener("input", () => { dirty.ocr = true; });
$("ocr-delete").addEventListener("click", () => deleteRecord("ocr").catch(fail));

$("ocr-prefill").addEventListener("click", async () => {
  if (!ocrTarget) { toast("先在上面点一张图", true); return; }
  try {
    const data = await api(`/api/prefill?doc=${encodeURIComponent(ocrTarget.doc)}&page=${ocrTarget.page}`);
    if (data.text === null || data.text === undefined) {
      toast("这张图还没有 Docling 预填，先运行 eval/tools/docling_prefill.py（命令在「文档」页）", true);
      return;
    }
    if ($("ocr-text").value.trim() && !confirm("用预填结果替换现在的文字吗？")) return;
    $("ocr-text").value = data.text;
    ocrSource = data.tool;
    $("ocr-source").textContent = `预填来自 ${ocrSource}`;
    dirty.ocr = true;
    countOcr();
    updateSubmitLabel("ocr");
  } catch (error) { fail(error); }
});

function buildOcr() {
  if (!ocrTarget) throw new Error("先在上面点一张图");
  const record = current.ocr ? {...current.ocr} : {};
  record.doc = ocrTarget.doc;
  record.page = ocrTarget.page;
  record.text = $("ocr-text").value.replace(/\r\n/g, "\n").replace(/\s+$/, "");
  if (ocrSource) record.prefilled_from = ocrSource; else delete record.prefilled_from;
  const note = $("ocr-note").value;
  if (note) record.note = note; else delete record.note;
  return record;
}

// ---- tables -----------------------------------------------------------------------------------

const tb = {doc: null, rows: [["", ""], ["", ""]], focus: [0, 0], source: null};
let pageTables = [];
let pageTool = null;

function parsePages(text) {
  return String(text).split(/[,，\s]+/).filter(Boolean).map(Number).filter(Number.isInteger);
}

function renderTbList() {
  const items = R.tb.map((r) => listItem("tb", r,
    el("span", {class: "tag", text: `${r.doc} 第 ${(r.pages || []).join(",")} 页`}),
    el("span", {class: "tag", text: `${(r.rows || []).length} 行`}),
    r.caption || ""));
  const waiting = D.tables.map((r) => draftItem("tb", r, tableTags(r)));
  const hint = `已标 ${R.tb.length} 张，目标 30 张` +
    (waiting.length ? `；还有 ${waiting.length} 张初稿待核对，点一张开始` : "");
  $("tb-list").replaceChildren(el("div", {class: "hint", text: hint}), ...waiting, ...items);
}

function editTb(record, {jump = true, asDraft = false} = {}) {
  current.tb = asDraft ? null : record;
  if (record) {
    tb.doc = record.doc;
    tb.rows = (record.rows || [[""]]).map((row) => [...row]);
    tb.source = record.prefilled_from || null;
    $("tb-pages").value = (record.pages || []).join(",");
    $("tb-caption").value = record.caption || "";
    $("tb-header-rows").value = record.header_rows ?? 0;
    $("tb-header-cols").value = record.header_cols ?? "";
    $("tb-note").value = record.note || "";
  } else {
    tb.doc = view.doc;
    tb.rows = [["", ""], ["", ""]];
    tb.source = null;
    $("tb-pages").value = view.page;
    $("tb-caption").value = "";
    $("tb-header-rows").value = 1;
    $("tb-header-cols").value = "";
    $("tb-note").value = "";
  }
  tb.focus = [0, 0];
  $("tb-id").textContent = asDraft ? "采纳时分配编号" : record ? record.id : "新（保存时分配）";
  $("tb-doc").textContent = tb.doc || "";
  renderGrid();
  preview();
  showProblems("tb-problems", record ? (asDraft ? D.problems : P.tb)[record.id] : null);
  dirty.tb = false;
  if (!asDraft) setDraft("tb", null);
  renderTbList();
  if (record && jump && record.pages && record.pages.length) showPage(record.doc, record.pages[0]);
}

function headSizes() {
  return [toInt($("tb-header-rows").value, 0), toInt($("tb-header-cols").value, 0)];
}

function cellClass(value, r, c) {
  const [headRows, headCols] = headSizes();
  const classes = [];
  if (value === "<" || value === "^") classes.push("marker");
  if (r < headRows || c < headCols) classes.push("head");
  if (r === tb.focus[0] && c === tb.focus[1]) classes.push("focus");
  return classes.join(" ");
}

function renderGrid() {
  const width = Math.max(...tb.rows.map((row) => row.length));
  const table = el("table", {},
    el("tr", {}, el("th"), ...Array.from({length: width}, (_, c) => el("th", {text: c + 1}))));
  tb.rows.forEach((row, r) => {
    const tr = el("tr", {}, el("th", {text: r + 1}));
    row.forEach((value, c) => {
      const td = el("td", {class: cellClass(value, r, c)});
      const input = el("input", {value});
      input.addEventListener("input", () => {
        tb.rows[r][c] = input.value;
        dirty.tb = true;
        td.className = cellClass(input.value, r, c);
        schedulePreview();
      });
      input.addEventListener("focus", () => {
        tb.focus = [r, c];
        for (const cell of $("tb-grid").querySelectorAll("td.focus")) cell.classList.remove("focus");
        td.classList.add("focus");
      });
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          focusCell(Math.min(r + 1, tb.rows.length - 1), c);
        }
      });
      td.append(input);
      tr.append(td);
    });
    table.append(tr);
  });
  $("tb-grid").replaceChildren(table);
}

function focusCell(r, c) {
  const row = $("tb-grid").querySelectorAll("tr")[r + 1];
  const input = row ? row.querySelectorAll("input")[c] : null;
  if (input) input.focus();
}

function gridOp(op) {
  const [r, c] = tb.focus;
  const width = tb.rows[0] ? tb.rows[0].length : 0;
  if (op === "row-below") {
    tb.rows.splice(r + 1, 0, Array(width).fill(""));
    tb.focus = [r + 1, c];
  } else if (op === "row-delete" && tb.rows.length > 1) {
    tb.rows.splice(r, 1);
    tb.focus = [Math.min(r, tb.rows.length - 1), c];
  } else if (op === "col-right") {
    for (const row of tb.rows) row.splice(c + 1, 0, "");
    tb.focus = [r, c + 1];
  } else if (op === "col-delete" && width > 1) {
    for (const row of tb.rows) row.splice(c, 1);
    tb.focus = [r, Math.min(c, width - 2)];
  } else if (op === "merge-left") {
    tb.rows[r][c] = "<";
  } else if (op === "merge-up") {
    tb.rows[r][c] = "^";
  }
  dirty.tb = true;
  updateSubmitLabel("tb");
  renderGrid();
  preview();
  focusCell(...tb.focus);
}
for (const button of document.querySelectorAll("#tb-form button[data-op]")) {
  // mousedown would move the focus away from the cell; the op uses the last focused cell
  button.addEventListener("click", () => gridOp(button.dataset.op));
}
for (const id of ["tb-header-rows", "tb-header-cols"]) {
  $(id).addEventListener("input", () => { renderGrid(); schedulePreview(); });
}
$("tb-form").addEventListener("input", () => { dirty.tb = true; });
$("tb-new").addEventListener("click", () => { if (leave("tb")) editTb(null); });
$("tb-delete").addEventListener("click", () => deleteRecord("tb").catch(fail));

let previewTimer;
function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(preview, 300);
}

async function preview() {
  const [headRows, headCols] = headSizes();
  let data;
  try {
    data = await api("/api/table", {rows: tb.rows});
  } catch (error) { fail(error); return; }
  const box = $("tb-preview");
  if (data.problems.length) {
    box.replaceChildren(el("ul", {class: "problems"}, ...data.problems.map((p) => el("li", {text: p}))));
    return;
  }
  const rows = tb.rows.map(() => el("tr"));
  for (const cell of data.cells) {
    const node = el(cell.row < headRows || cell.col < headCols ? "th" : "td", {text: cell.text});
    if (cell.rowspan > 1) node.rowSpan = cell.rowspan;
    if (cell.colspan > 1) node.colSpan = cell.colspan;
    rows[cell.row].append(node);
  }
  box.replaceChildren(el("p", {class: "hint", text: "预览：按合并标记还原出的表格，和左边的原表对一下"}),
    el("table", {}, ...rows));
}

async function refreshPagePrefill() {
  if (!view.doc) return;
  const data = await api(`/api/prefill?doc=${encodeURIComponent(view.doc)}&page=${view.page}`);
  pageTables = data.tables;
  pageTool = data.tool;
  const pick = $("tb-prefill-pick");
  pick.replaceChildren(...pageTables.map((t, i) => el("option", {value: i,
    text: `Docling 表 ${i + 1}：${t.rows.length} 行 × ${t.rows[0] ? t.rows[0].length : 0} 列 ${t.caption}`})));
  if (!pageTables.length) {
    pick.append(el("option", {value: "", text: pageTool ? "Docling 在这一页没找到表" : "这份文档还没有 Docling 预填"}));
  }
  $("tb-page-tables").textContent = `左边这一页：Docling 找到 ${pageTables.length} 张表`;
}
pageListeners.push(() => { if (activeTab === "tables") refreshPagePrefill().catch(fail); });

function pickedTable() {
  const table = pageTables[toInt($("tb-prefill-pick").value, -1)];
  if (!table) toast("左边这一页没有可以载入的表", true);
  return table;
}

$("tb-load").addEventListener("click", () => {
  const table = pickedTable();
  if (!table) return;
  if (current.tb && current.tb.doc !== view.doc) {
    toast("左边显示的不是这张表所在的文档；要新建表格请点「新表格」", true);
    return;
  }
  if ((dirty.tb || current.tb) && !confirm("用预填的表替换现在的格子吗？")) return;
  tb.rows = table.rows.map((row) => [...row]);
  $("tb-header-rows").value = table.header_rows;
  $("tb-header-cols").value = table.header_cols || "";
  if (!$("tb-caption").value) $("tb-caption").value = table.caption;
  tb.source = pageTool;
  if (!current.tb) {
    tb.doc = view.doc;
    $("tb-doc").textContent = tb.doc;
    $("tb-pages").value = view.page;
  }
  dirty.tb = true;
  updateSubmitLabel("tb");
  renderGrid();
  preview();
});

$("tb-append").addEventListener("click", () => {
  const table = pickedTable();
  if (!table) return;
  if (tb.doc !== view.doc) { toast("跨页的表要在同一份文档里", true); return; }
  let rows = table.rows;
  if (table.header_rows && confirm(`预填的表有 ${table.header_rows} 行表头。跨页时一般是重复的表头，去掉吗？`)) {
    rows = rows.slice(table.header_rows);
  }
  const width = Math.max(tb.rows[0].length, rows.length ? rows[0].length : 0);
  const pad = (row) => [...row, ...Array(width - row.length).fill("")];
  if (rows.length && rows[0].length !== tb.rows[0].length) toast("两页的列数不一样，已经补了空格子，请检查", true);
  tb.rows = [...tb.rows.map(pad), ...rows.map(pad)];
  const pages = parsePages($("tb-pages").value);
  if (!pages.includes(view.page)) pages.push(view.page);
  $("tb-pages").value = pages.sort((a, b) => a - b).join(",");
  tb.source = tb.source || pageTool;
  dirty.tb = true;
  updateSubmitLabel("tb");
  renderGrid();
  preview();
});

function buildTb() {
  if (!tb.doc) throw new Error("先在左边选文档");
  const record = current.tb ? {...current.tb} : {};
  record.doc = tb.doc;
  record.pages = parsePages($("tb-pages").value);
  setOptional(record, "caption", $("tb-caption").value);
  record.header_rows = toInt($("tb-header-rows").value, 0);
  const headCols = $("tb-header-cols").value.trim();
  if (headCols === "") delete record.header_cols; else record.header_cols = toInt(headCols, 0);
  record.rows = tb.rows.map((row) => row.map((value) => value.replace(/\s+/g, " ").trim()));
  if (tb.source) record.prefilled_from = tb.source; else delete record.prefilled_from;
  const note = $("tb-note").value;
  if (note) record.note = note; else delete record.note;
  return record;
}

// ---- save and delete ----------------------------------------------------------------------------

const LISTS = {qa: renderQaList, rf: renderRfList, ocr: renderOcrList, tb: renderTbList};
const EDIT = {
  qa: editQa,
  rf: editRf,
  ocr: (record) => (record ? openOcr(record.doc, record.page) : clearOcr()),
  tb: editTb,
};
const BUILD = {qa: buildQa, rf: buildRf, ocr: buildOcr, tb: buildTb};

async function saveRecord(key) {
  const record = BUILD[key]();
  const result = await api("/api/save", {file: FILES[key], record, new: !current[key]});
  remember(key, record);
  dirty[key] = false;
  await loadRecords(key);
  const saved = R[key].find((r) => r.id === result.id) || null;
  if (key === "qa" || key === "tb") EDIT[key](saved, {jump: false});
  else EDIT[key](saved);
  showProblems(`${key}-problems`, result.problems);
  const bad = result.problems.length;
  toast(`已保存 ${result.id}${bad ? `，有 ${bad} 个问题（见表单下面）` : ""}`, bad > 0);
  await refreshProgress();
}

async function deleteRecord(key) {
  const record = current[key];
  if (!record) { toast("这一条还没保存过", true); return; }
  if (!confirm(`删除 ${record.id}？`)) return;
  await api("/api/delete", {file: FILES[key], id: record.id});
  dirty[key] = false;
  await loadRecords(key);
  EDIT[key](null);
  toast(`已删除 ${record.id}`);
  await refreshProgress();
}

for (const key of ["qa", "rf", "ocr", "tb"]) {
  $(`${key}-form`).addEventListener("submit", (event) => {
    event.preventDefault();
    (draft[key] ? acceptDraft(key) : saveRecord(key)).catch(fail);
  });
}

// ---- drafts: Claude's drafts, reviewed one by one (D-011, D-013) -----------------------------

let D = {qa: [], refusal: [], ocr: [], tables: [], problems: {}, deleted: {}, origins: {}};
const draft = {qa: null, rf: null, ocr: null, tb: null}; // the draft under review
const DRAFT_LIST = {qa: "qa", rf: "refusal", ocr: "ocr", tb: "tables"}; // also the tab names
const DRAFT_NAME = {qa: "问答题草稿", rf: "拒答题草稿", ocr: "OCR 初稿", tb: "表格初稿"};
const draftList = (key) => D[DRAFT_LIST[key]];
const isUnsure = (r) => String(r.note || "").startsWith("不确定");
const firstEvidence = (r) => (Array.isArray(r.evidence) && r.evidence[0]) || {};

const draftCount = () => Object.keys(DRAFT_LIST).reduce((n, key) => n + draftList(key).length, 0);

async function loadDrafts() {
  D = {ocr: [], tables: [], ...await api("/api/drafts")};
  // the uncertain ones first; otherwise in the order of the file
  for (const name of ["ocr", "tables"]) D[name].sort((a, b) => isUnsure(b) - isUnsure(a));
  renderDrafts();
  renderOcrList();
  renderTbList();
}

function contentOf(key, r) {
  const text = (v) => String(v ?? "").trim();
  if (key === "qa") {
    return JSON.stringify([text(r.question), r.lang, r.type,
      (r.answer_points || []).map(text),
      (r.evidence || []).map((e) => [e.doc, e.page, text(e.where)])]);
  }
  if (key === "ocr") return JSON.stringify([r.doc, r.page, text(r.text)]);
  if (key === "tb") {
    return JSON.stringify([r.doc, r.pages, text(r.caption), r.header_rows, r.header_cols || 0,
      r.rows.map((row) => row.map((c) => text(c).replace(/\s+/g, " ")))]);
  }
  return JSON.stringify([text(r.question), r.lang, r.type, text(r.why_absent)]);
}

function updateSubmitLabel(key) {
  const button = $(`${key}-submit`);
  if (!button) return;
  if (!draft[key]) { button.textContent = "保存（Ctrl+S）"; return; }
  const same = contentOf(key, draft[key]) === contentOf(key, BUILD[key]());
  button.textContent = same ? "原样采纳（Ctrl+S）" : "改了再采纳（Ctrl+S）";
}

function setDraft(key, record) {
  draft[key] = record;
  $(`${key}-draftbar`).classList.toggle("hidden", !record);
  $(`${key}-delete`).classList.toggle("hidden", Boolean(record));
  if (record) {
    const list = draftList(key);
    const index = list.findIndex((r) => r.id === record.id);
    $(`${key}-draftinfo`).textContent =
      `${DRAFT_NAME[key]} ${record.id}（Claude 写的）：还剩 ${list.length} 个，这是其中第 ${index + 1} 个`;
    $(`${key}-draftnote`).textContent = isUnsure(record) ? record.note : "";
  }
  updateSubmitLabel(key);
}

function reviewDraft(key, record) {
  openTab(DRAFT_LIST[key]);
  if (key === "ocr") openOcr(record.doc, record.page, record);
  else EDIT[key](record, {asDraft: true});
  setDraft(key, record);
  if (key === "tb") renderTbList(); // marks the draft under review
}

function goToDraft(key, id) {
  const list = draftList(key);
  const target = list.find((r) => r.id === id) || list[0];
  if (target) { reviewDraft(key, target); return; }
  setDraft(key, null);
  EDIT[key](null);
  toast(`${DRAFT_NAME[key]}都处理完了`);
}

function following(key, id, wrap = false) {
  const list = draftList(key);
  const index = list.findIndex((r) => r.id === id);
  const next = list[index + 1] || (wrap ? list[0] : list[index - 1]);
  return next ? next.id : null;
}

async function acceptDraft(key) {
  const reviewed = draft[key];
  const record = BUILD[key]();
  delete record.id;
  const next = following(key, reviewed.id);
  const result = await api("/api/drafts/accept",
    {file: FILES[key], draft_id: reviewed.id, record});
  remember(key, record);
  dirty[key] = false;
  await Promise.all([loadRecords(key), loadDrafts()]);
  const how = result.origin === "claude" ? "原样采纳" : "改了再采纳";
  const bad = result.problems.length;
  toast(`${reviewed.id} 已采纳为 ${result.id}（${how}）${bad ? `，有 ${bad} 个问题，列表里标了 ⚠` : ""}`, bad > 0);
  goToDraft(key, next);
  await refreshProgress();
}

async function deleteCurrentDraft(key) {
  const reviewed = draft[key];
  if (!reviewed) return;
  if (!confirm(`删掉 ${reviewed.id}？只记删掉的数量，不能恢复。`)) return;
  const next = following(key, reviewed.id);
  await api("/api/drafts/delete", {file: FILES[key], draft_id: reviewed.id});
  dirty[key] = false;
  await loadDrafts();
  goToDraft(key, next);
  await refreshProgress();
}

for (const key of Object.keys(DRAFT_LIST)) {
  $(`${key}-form`).addEventListener("input", () => updateSubmitLabel(key));
  $(`${key}-draft-delete`).addEventListener("click", () => deleteCurrentDraft(key).catch(fail));
  $(`${key}-draft-skip`).addEventListener("click", () => {
    if (!draft[key] || !leave(key)) return;
    dirty[key] = false;
    goToDraft(key, following(key, draft[key].id, true));
  });
  $(`${key}-draft-exit`).addEventListener("click", () => {
    if (!leave(key)) return;
    setDraft(key, null);
    EDIT[key](null);
  });
}

const tableTags = (r) => ["表格", `${r.doc} 第 ${r.pages.join(",")} 页`,
  `${r.rows.length} 行 × ${r.rows[0].length} 列`];

function draftItem(key, record, tags) {
  const problems = D.problems[record.id];
  const isCurrent = draft[key] && draft[key].id === record.id;
  return el("div", {
    class: "item" + (isCurrent ? " current" : ""),
    title: problems ? problems.join("\n") : null,
    onclick: () => { if (leave(key)) reviewDraft(key, record); },
  },
  problems ? el("span", {class: "bad", text: "⚠"}) : null,
  el("span", {class: "rid", text: record.id}),
  isUnsure(record) ? el("span", {class: "unsure", text: "不确定"}) : null,
  ...tags.map((t) => el("span", {class: "tag", text: t})),
  String(record.question || record.caption || (record.text || "").split("\n")[0]));
}

function renderDrafts() {
  const count = (name, origin) => (D.origins[name] && D.origins[name][origin]) || 0;
  const rows = [["问答题", "qa.jsonl", D.qa], ["拒答题", "refusal.jsonl", D.refusal],
    ["OCR", "ocr.jsonl", D.ocr], ["表格", "tables.jsonl", D.tables]];
  $("drafts-summary").replaceChildren(el("table", {class: "plain"},
    el("tr", {}, ...["", "待审草稿", "原样采纳", "改了再采纳", "删掉", "自己写的"].map((t) => el("th", {text: t}))),
    ...rows.map(([label, name, list]) => el("tr", {},
      el("td", {text: label}), el("td", {text: list.length}),
      el("td", {text: count(name, "claude")}), el("td", {text: count(name, "claude_edited")}),
      el("td", {text: D.deleted[name] || 0}), el("td", {text: count(name, "self")})))));

  const filter = $("drafts-filter");
  const keep = filter.value;
  const docs = [...new Set(D.qa.map((r) => firstEvidence(r).doc).filter(Boolean))];
  filter.replaceChildren(el("option", {value: "", text: "全部"}),
    el("option", {value: "refusal", text: "拒答题"}),
    el("option", {value: "ocr", text: "OCR"}),
    el("option", {value: "tables", text: "表格"}),
    ...docs.map((d) => el("option", {value: d, text: `答案在 ${d} 的问答题`})));
  filter.value = keep;
  if (filter.selectedIndex < 0) filter.value = "";
  const want = filter.value;
  const items = [];
  for (const r of D.qa) {
    const ev = firstEvidence(r);
    if (!want || want === ev.doc) items.push(draftItem("qa", r, [r.type, r.lang, `${ev.doc} 第 ${ev.page} 页`]));
  }
  for (const r of D.refusal) {
    if (!want || want === "refusal") items.push(draftItem("rf", r, [r.type, r.lang]));
  }
  for (const r of D.ocr) {
    if (!want || want === "ocr") items.push(draftItem("ocr", r, ["OCR", r.doc]));
  }
  for (const r of D.tables) {
    if (!want || want === "tables") items.push(draftItem("tb", r, tableTags(r)));
  }
  for (const key of Object.keys(DRAFT_LIST)) {
    $(`drafts-start-${key}`).classList.toggle("hidden", !draftList(key).length);
  }
  $("drafts-list").replaceChildren(...items);
  if (!items.length) {
    $("drafts-list").append(el("div", {class: "hint", text: draftCount() ? "这个筛选下没有草稿" : "没有待审的草稿"}));
  }
}

$("drafts-filter").addEventListener("change", renderDrafts);
for (const key of Object.keys(DRAFT_LIST)) {
  $(`drafts-start-${key}`).addEventListener("click", () => {
    if (leave(key)) reviewDraft(key, draftList(key)[0]);
  });
}

// ---- spot check before the freeze: 30 of Claude's questions, judged by hand (D-012) -----------

let spot = null; // id of the drawn question on screen
const percent = (x) => `${(100 * x).toFixed(1)}%`;

async function loadSpot() {
  C = await api("/api/spotcheck");
  renderSpot();
  renderProgress();
}

function renderSpot() {
  const s = C.summary;
  if (!s) {
    $("spot-summary").replaceChildren(el("p", {}, "还没有抽。在 eval/ 下运行：",
      el("code", {text: "uv run python -m evalset spotcheck ../data/eval_private"})));
    return;
  }
  const rate = s.checked === s.size
    ? `，错误率 ${percent(s.rate)}（95% Wilson 区间 ${percent(s.interval[0])}–${percent(s.interval[1])}）` : "";
  $("spot-summary").replaceChildren(
    el("p", {}, el("b", {text: `已查 ${s.checked}/${s.size} 道，有错 ${s.wrong} 道${rate}`})));
  $("spot-list").replaceChildren(...C.items.map((item, index) => el("div", {
    class: "item" + (item.record.id === spot ? " current" : ""),
    onclick: () => { if (leave("spot")) showSpot(item.record.id); },
  },
  el("span", {class: item.verdict === "wrong" ? "err" : "ok",
    text: {ok: "✓ ", wrong: "✗ "}[item.verdict] || "\u3000 "}),
  el("span", {class: "rid", text: `${index + 1}. ${item.record.id}`}),
  item.changed ? el("span", {class: "tag", text: "抽出来之后改过"}) : null,
  String(item.record.question || ""))));
}

function showSpot(id) {
  const item = C.items.find((i) => i.record.id === id);
  if (!item) return;
  const r = item.record;
  spot = id;
  dirty.spot = false;
  $("spot-form").classList.remove("hidden");
  $("spot-id").textContent = r.id;
  const types = item.file === "qa.jsonl" ? S.labels.qa_types : S.labels.refusal_types;
  $("spot-tags").textContent = `${item.file === "qa.jsonl" ? "问答题" : "拒答题"} · ${r.type}：${types[r.type] || ""}`
    + (item.changed ? " · 抽出来之后改过，这里是改之前的版本" : "");
  $("spot-question").textContent = r.question;
  const part = (title, ...body) => [el("h4", {text: title}), ...body];
  const note = r.note ? part("备注", el("div", {text: r.note})) : [];
  if (item.file === "qa.jsonl") {
    $("spot-answer").replaceChildren(
      ...part("答案要点", el("ul", {}, ...r.answer_points.map((p) => el("li", {text: p})))),
      ...part("答案位置（点一下翻到那一页）", ...r.evidence.map((ev) => el("div", {class: "ev"},
        el("button", {type: "button", text: `${ev.doc} 第 ${ev.page} 页`, onclick: () => showPage(ev.doc, ev.page)}),
        el("span", {text: ev.where || ""})))),
      ...note);
    if (r.evidence.length) showPage(r.evidence[0].doc, r.evidence[0].page);
  } else {
    $("spot-answer").replaceChildren(
      ...part("为什么资料里没有", el("div", {text: r.why_absent})),
      ...part("起草时搜过的关键词（点一个在全部文档里再搜一次）", el("div", {class: "line"},
        ...(r.searched || []).map((word) => el("button", {type: "button", class: "kw", text: word,
          onclick: () => runSearch(word)})))),
      ...note);
  }
  $("spot-comment").value = item.comment;
  $("spot-ok").classList.toggle("active", item.verdict === "ok");
  $("spot-wrong").classList.toggle("active", item.verdict === "wrong");
  renderSpot();
}

// The next question without a verdict after `id`, going round; null when all are judged.
function nextSpot(id) {
  const at = C.items.findIndex((i) => i.record.id === id);
  const order = [...C.items.slice(at + 1), ...C.items.slice(0, at + 1)];
  const next = order.find((i) => !i.verdict);
  return next ? next.record.id : null;
}

function openSpot() {
  const first = nextSpot(null) || (C.items[0] && C.items[0].record.id);
  if (!spot && first) showSpot(first);
}

async function judgeSpot(verdict) {
  const id = spot;
  C = await api("/api/spotcheck", {id, verdict, comment: $("spot-comment").value});
  dirty.spot = false;
  const next = nextSpot(id);
  showSpot(next || id);
  renderProgress();
  toast(next ? `${id} 已记下` : `${C.items.length} 道都查完了`);
}

$("spot-form").addEventListener("input", () => { dirty.spot = true; });
$("spot-form").addEventListener("submit", (event) => event.preventDefault());
$("spot-ok").addEventListener("click", () => judgeSpot("ok").catch(fail));
$("spot-wrong").addEventListener("click", () => judgeSpot("wrong").catch(fail));
$("spot-next").addEventListener("click", () => {
  const next = nextSpot(spot);
  if (next && leave("spot")) showSpot(next);
});

// ---- search -----------------------------------------------------------------------------------

function highlight(text, needle) {
  const span = el("span");
  let start = 0;
  while (needle) {
    const at = text.indexOf(needle, start);
    if (at < 0) break;
    span.append(text.slice(start, at), el("mark", {text: text.slice(at, at + needle.length)}));
    start = at + needle.length;
  }
  span.append(text.slice(start));
  return span;
}

$("search-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const query = $("search-query").value;
  if (!query.trim()) return;
  try {
    const data = await api("/api/search", {query});
    const needle = query.normalize("NFKC").replace(/\s+/g, " ").trim().toLowerCase();
    const summary = data.hits.length
      ? el("p", {text: `${data.hits.length} 页有「${query}」${data.hits.length >= 200 ? "（只列前 200 页）" : ""}：`})
      : el("p", {class: "ok", text: `全部文档里都没有「${query}」`});
    $("search-results").replaceChildren(summary, ...data.hits.map((hit) =>
      el("div", {class: "hit", onclick: () => showPage(hit.doc, hit.page)},
        el("b", {text: `${hit.doc} 第 ${hit.page} 页`}),
        hit.count > 1 ? ` ×${hit.count}  ` : "  ",
        highlight(hit.snippet, needle))));
  } catch (error) { fail(error); }
});

// ---- documents --------------------------------------------------------------------------------

function renderDocs() {
  const head = el("tr", {}, ...["编号", "类型", "语言", "页数", "标题或文件", "预填"].map((t) => el("th", {text: t})));
  const rows = S.docs.map((d) => el("tr", {},
    el("td", {}, el("a", {href: "#", text: d.id, onclick: (e) => { e.preventDefault(); showPage(d.id, 1); }})),
    el("td", {text: kindShort(d.kind)}),
    el("td", {text: d.lang}),
    el("td", {text: d.pages}),
    el("td", {class: "file", title: d.file, text: d.title || d.file}),
    el("td", {class: d.prefill ? "ok" : "err", text: d.prefill ? "有" : "没有"})));
  $("docs-table").replaceChildren(
    el("p", {text: `已登记 ${S.docs.length} 份文档，共 ${S.docs.reduce((n, d) => n + d.pages, 0)} 页。`}),
    el("table", {class: "plain"}, head, ...rows));
  const box = $("docs-new");
  if (!S.unregistered.length) {
    box.replaceChildren(el("p", {class: "hint",
      text: "没有。新的截图放 docs/screenshots/，拍屏照片放 docs/photos/，放好后刷新这个页面。"}));
    return;
  }
  box.replaceChildren(...S.unregistered.map(registerRow));
}

function registerRow(item) {
  const id = el("input", {value: item.id, class: "short", title: "文档编号"});
  const kind = el("select", {}, ...Object.keys(S.labels.kinds).map((k) => el("option", {value: k, text: kindShort(k)})));
  kind.value = item.kind || "text_pdf";
  const lang = el("select", {}, el("option", {value: "", text: "文档语言？"}),
    ...Object.entries(S.labels.doc_langs).map(([k, v]) => el("option", {value: k, text: v})));
  const title = el("input", {placeholder: "标题（可选）"});
  const button = el("button", {type: "button", text: "登记", onclick: async () => {
    if (!lang.value) { toast("先选文档的语言", true); return; }
    try {
      const result = await api("/api/register", {
        file: item.file, id: id.value.trim(), kind: kind.value, lang: lang.value, title: title.value,
      });
      toast(`已登记 ${result.doc.id}（${result.doc.pages} 页）`, result.problems.length > 0);
      await loadState();
      renderDocs();
    } catch (error) { fail(error); }
  }});
  return el("div", {class: "line"}, el("code", {text: item.file}), id, kind, lang, title, button);
}

// ---- check ------------------------------------------------------------------------------------

$("check-run").addEventListener("click", async () => {
  const out = $("check-out");
  out.replaceChildren(el("p", {class: "hint", text: "检查中……"}));
  try {
    const data = await api("/api/check", {});
    const labels = {"docs.jsonl": "文档", "qa.jsonl": "问答题", "refusal.jsonl": "拒答题", "ocr.jsonl": "OCR 标注页", "tables.jsonl": "表格"};
    const counts = el("table", {class: "plain"},
      el("tr", {}, el("th", {text: "文件"}), el("th", {text: "现在"}), el("th", {text: "目标"})),
      ...Object.entries(labels).map(([file, label]) => el("tr", {},
        el("td", {text: label}), el("td", {text: data.counts[file] || 0}),
        el("td", {text: S.targets[file] ? `${S.targets[file]}` : ""}))));
    const tally = (title, values, names) => el("table", {class: "plain"},
      el("tr", {}, el("th", {text: title}), el("th", {text: "数量"})),
      ...Object.entries(values).map(([k, n]) => el("tr", {}, el("td", {text: names && names[k] ? `${k}：${names[k].split("：")[0]}` : k}), el("td", {text: n}))));
    out.replaceChildren(
      el("p", {class: data.errors.length ? "err" : "ok",
        text: `${data.errors.length} 个错误，${data.warnings.length} 个提醒`}),
      counts,
      tally("问答题题型", data.qa_types, S.labels.qa_types),
      tally("问答题提问语言", data.qa_langs, S.labels.langs),
      tally("拒答题类型", data.refusal_types, S.labels.refusal_types),
      el("ul", {class: "problems"},
        ...data.errors.map((p) => el("li", {text: p})),
        ...data.warnings.map((p) => el("li", {class: "warning", text: p}))));
    await refreshProgress();
  } catch (error) { fail(error); }
});

// ---- start --------------------------------------------------------------------------------------

async function init() {
  await loadState();
  fillSelect($("qa-lang"), S.labels.langs);
  fillSelect($("rf-lang"), S.labels.langs);
  fillSelect($("qa-type"), S.labels.qa_types, true);
  fillSelect($("rf-type"), S.labels.refusal_types);
  await Promise.all([...["qa", "rf", "ocr", "tb"].map(loadRecords), loadDrafts()]);
  editQa(null);
  editRf(null);
  clearOcr();
  editTb(null);
  await loadSpot().catch(fail);
  const unchecked = C.summary && C.summary.checked < C.summary.size;
  openTab(draftCount() ? "drafts" : unchecked ? "spot" : "qa");
  refreshText();
}

init().catch(fail);
