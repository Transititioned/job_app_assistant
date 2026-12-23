const $ = id => document.getElementById(id);
const REFUSED = /(^|\.)(seek\.(com(\.au)?|co\.nz)|linkedin\.com)$/i;
const FILLS = /(^|\.)(greenhouse\.io|lever\.co|ashbyhq\.com)$/i;
const TYPES = { pdf: "application/pdf", docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document" };
let conf = {}, pack = null;

const say = t => { $("say").textContent = t || ""; };
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text) e.textContent = text; if (cls) e.className = cls; return e; };

async function api(path, body = {}, blob = false) {
  let r;
  try {
    r = await fetch(`http://127.0.0.1:${conf.port}/bridge/${path}`, { method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${conf.code}` }, body: JSON.stringify(body) });
  } catch { throw new Error("JobFriend isn't running. Start it, then press Refresh."); }
  if (!r.ok) {
    const d = (await r.json().catch(() => ({}))).detail;
    const e = new Error(typeof d === "string" ? d : `JobFriend replied with error ${r.status}.`);
    e.status = r.status;
    throw e;
  }
  return blob ? r.blob() : r.json();
}

async function tab() {
  const fixed = new URLSearchParams(location.search).get("tabId");
  const t = fixed ? await chrome.tabs.get(+fixed) : (await chrome.tabs.query({ active: true, currentWindow: true }))[0];
  let host = "";
  try { host = new URL(t.url).hostname; } catch { throw new Error("Click the JobFriend icon in the toolbar while you're on the form, then try again."); }
  if (REFUSED.test(host)) throw new Error("SEEK and LinkedIn don't allow automated tools, so the helper is off here. Use the copy sheet in JobFriend.");
  return { id: t.id, url: t.url, host };
}
async function page(name, ...args) {
  const t = await tab();
  try {
    await chrome.scripting.executeScript({ target: { tabId: t.id }, files: ["page.js"] });
    const [r] = await chrome.scripting.executeScript({ target: { tabId: t.id }, func: (n, a) => globalThis.__jobfriend[n](...a), args: [name, args] });
    return r.result;
  } catch (e) {
    throw new Error("The helper can't read this page yet. Click the JobFriend icon in the toolbar while you're on it, then try again.");
  }
}
const log = (question, value) => api("inserted", { application_id: pack.application_id, question: question || "Unlabelled field", value }).catch(() => say("Inserted, but JobFriend couldn't record it."));

function busy(b, fn) {
  return async () => {
    if (b.disabled) return;
    b.disabled = true;
    try { await fn(); } catch (e) { say(e.message); if (e.status === 401) show(false); } finally { b.disabled = false; }
  };
}
function result(f, state, detail, value) {
  const li = el("li");
  li.append(el("b", `${state}: `), document.createTextNode(f.question), el("div", detail, "sub"));
  if (value) {
    const b = el("button", "Insert", "quiet");
    b.onclick = busy(b, async () => {
      const [r] = await page("fill", [{ key: f.key, value }]);
      if (r.ok) { li.replaceChildren(el("b", "Filled: "), document.createTextNode(f.question), el("div", r.shown, "sub")); await log(f.question, r.shown); } else say(r.message);
    });
    li.append(b);
  }
  $("results").append(li);
}

async function scan() {
  $("results").replaceChildren();
  const t = await tab();
  if (await page("human")) return say("This page has a check for people. Finish it yourself, then come back.");
  const fields = await page("scan");
  if (!fields.length) return say("No form questions were found here. If the form sits inside another page, open it in its own tab.");
  const ask = fields.filter(f => f.kind !== "agree");
  const ans = await api("match", { application_id: pack.application_id, questions: ask.map(f => ({ question: f.question, options: f.options, limit: f.limit, required: f.required })) });
  const auto = FILLS.test(t.host), jobs = [];
  ask.forEach((f, i) => { f.a = ans[i]; if (f.a.value && !f.filled && auto) jobs.push({ key: f.key, value: f.a.value }); });
  const done = Object.fromEntries((jobs.length ? await page("fill", jobs) : []).map(r => [r.key, r]));
  let filled = 0, left = 0;
  for (const f of fields) {
    const r = done[f.key];
    if (r?.ok) { filled++; result(f, "Filled", r.shown); await log(f.question, r.shown); }
    else if (f.filled) continue;
    else if (f.kind === "agree") { left++; result(f, "Yours", f.kind === "agree" && f.options.length > 1 ? "Choose this one yourself." : "Read it and tick it yourself."); }
    else if (r) { left++; result(f, "Yours", r.message); }
    else if (f.a.value) result(f, "Ready", f.a.value, f.a.value);
    else if (f.required || f.a.state === "on_form") { left++; result(f, "Yours", f.a.note ? f.a.note + (f.a.state === "on_form" ? "" : " It's also on the Questions tab.") : "No saved answer. It's waiting on the Questions tab in JobFriend. Answer it there and scan again, or type it here."); }
  }
  say(auto ? `Filled ${filled}. ${left ? `${left} left for you.` : "Check them all before you submit."}` : "Press Insert beside each answer you want.");
}

function draw() {
  $("title").textContent = pack.active ? pack.title : "Nothing to apply for yet";
  $("company").textContent = pack.active ? pack.company : "Approve an application in JobFriend and choose it on the Apply tab.";
  $("tools").querySelector("#scan").hidden = !pack.active;
  $("warn").hidden = !pack.warning;
  $("warn").textContent = pack.warning || "";
  $("files").replaceChildren();
  $("items").replaceChildren();
  if (!pack.active) return;
  $("files").append(el("h2", "Files"));
  for (const f of pack.files) {
    const row = el("div", "", "row"), b = el("button", "Attach");
    b.setAttribute("aria-label", `Attach ${f.name}`);
    row.append(el("div", f.name), b);
    b.onclick = busy(b, async () => {
      await tab();
      const blob = await api("file", { application_id: pack.application_id, role: f.role }, true);
      const b64 = await new Promise(ok => { const r = new FileReader(); r.onload = () => ok(r.result.split(",")[1]); r.readAsDataURL(blob); });
      const r = await page("attach", f.role, f.name, TYPES[f.name.split(".").pop()], b64);
      if (r.ok) await log(`File: ${f.role.replace("_", " ")}`, f.name);
      say(r.ok ? `Attached ${f.name}. Check the page shows it.` : r.message);
    });
    $("files").append(row);
  }
  let group = "";
  for (const x of pack.items) {
    if (x.group !== group) $("items").append(el("h2", (group = x.group) === "This job" ? "Answers for this job" : group === "Common" ? "Common answers" : group));
    const row = el("div", "", "row"), left = el("div"), b = el("button", "Insert", "quiet");
    b.setAttribute("aria-label", `Insert ${x.question}`);
    left.append(el("div", x.question, "sub"), el("div", x.value, "v"));
    row.append(left, b);
    b.onclick = async () => {
      b.classList.add("armed"); b.textContent = "Click a field"; say("Click the field on the page where this goes.");
      try {
        const r = await page("insert", x.value);
        if (r?.ok) { say(`Inserted into "${r.question || "the field"}": ${r.shown.slice(0, 120)}`); await log(r.question || x.question, r.shown); } else say(r?.message || "");
      } catch (e) { say(e.message); }
      b.classList.remove("armed"); b.textContent = "Insert";
    };
    $("items").append(row);
  }
}
function show(paired) { $("pair").hidden = paired; $("main").hidden = !paired; }
async function refresh() { pack = await api("pack"); show(true); draw(); say(""); }

$("pairForm").onsubmit = async e => {
  e.preventDefault();
  conf = { ...conf, code: $("code").value.trim(), port: +$("port").value || 7865 };
  try { await refresh(); await chrome.storage.local.set({ code: conf.code, port: conf.port }); $("code").value = ""; } catch (x) { $("pair").querySelector("p").textContent = x.message; }
};
$("scan").onclick = busy($("scan"), scan);
$("refresh").onclick = busy($("refresh"), refresh);
$("capture").onclick = busy($("capture"), async () => { const t = await tab(); say((await api("capture", { url: t.url, html: await page("html") })).message); });
$("unpair").onclick = async () => { await chrome.storage.local.remove(["code", "port"]); conf = {}; show(false); };
addEventListener("focus", () => { if (conf.code && !document.querySelector(".armed")) refresh().catch(() => {}); });
(async () => {
  conf = await chrome.storage.local.get(["code", "port"]);
  if (!conf.code) return show(false);
  show(true);
  try { await refresh(); } catch (e) { e.status === 401 ? show(false) : say(e.message); }
})();
