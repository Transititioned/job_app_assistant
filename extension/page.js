// Runs inside the employer's page, only after you click something in the panel.
// The question scan is adapted from OpenApply (nturl/openapply 20f2dfb, src/apply/adapters/common.ts), MIT, (c) 2026 Noel Turlington.
// It never presses a button that sends, saves or moves the form on, and never presses Enter.
(() => {
  if (globalThis.__jobfriend) return;
  const clean = s => (s || "").replace(/[*✱]/g, "").replace(/\s+/g, " ").trim();
  const norm = s => (s || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[’']/g, "").replace(/&/g, " and ").replace(/[^a-z0-9+#]+/g, " ").trim();
  const KEY = "data-jobfriend";
  const CONTAINER = "fieldset, [role=group], [role=radiogroup], .application-question, .field-wrapper, .ashby-application-form-field-entry, [class*='_fieldEntry_'], .field, .form-group, .form-field";
  const LABEL = "legend, .application-label, .ashby-application-form-question-title, [class*='_heading_'], .label, label";
  const HANDS = /password|passcode|one.?time|verification code|card number|\bcvv?\b|\bbsb\b|account number|tax file|\btfn\b|captcha|passport n/i;
  const AGREE = /\b(i (agree|consent|accept|declare|certify|confirm|acknowledge|understand|have read)|terms|privacy|declaration|consent)\b/i;

  const shown = el => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && s.visibility !== "hidden" && s.display !== "none" && Number(s.opacity) !== 0 && r.right > 0 && r.bottom + scrollY > 0;
  };
  const labelOf = el => {
    const own = el.id ? document.querySelector(`label[for="${CSS.escape(el.id)}"]`) : null;
    if (own && clean(own.textContent)) return own.textContent;
    const by = (el.getAttribute("aria-labelledby") || "").split(/\s+/).map(i => i && document.getElementById(i)?.textContent || "").join(" ");
    if (clean(by)) return by;
    if (el.getAttribute("aria-label")) return el.getAttribute("aria-label");
    const wrap = el.closest("label");
    if (wrap && clean(wrap.textContent)) return wrap.textContent;
    const c = el.closest(CONTAINER)?.querySelector(LABEL);
    return c && clean(c.textContent) ? c.textContent : el.getAttribute("placeholder") || el.name || "";
  };
  const groupLabel = els => {
    const c = els[0].closest(CONTAINER), l = c?.querySelector("legend, .application-label, .ashby-application-form-question-title, [class*='_heading_'], .label");
    if (l && clean(l.textContent)) return l.textContent;
    const by = (c?.getAttribute("aria-labelledby") || "").split(/\s+/).map(i => i && document.getElementById(i)?.textContent || "").join(" ");
    return clean(by) ? by : c?.getAttribute("aria-label") || (els.length === 1 ? optionOf(els[0]) : "");
  };
  const optionOf = i => clean((i.id && document.querySelector(`label[for="${CSS.escape(i.id)}"]`)?.textContent) || i.closest("label")?.textContent || i.value);
  const kind = el => el.isContentEditable ? "text" : el.tagName === "SELECT" ? "select" : el.tagName === "TEXTAREA" ? "text" : el.getAttribute("role") === "combobox" ? "combobox" : (el.type || "text").toLowerCase();
  const usable = el => !el.disabled && !el.readOnly && !HANDS.test(`${labelOf(el)} ${el.name || ""} ${el.autocomplete || ""}`) && el.type !== "password";
  const TEXTY = ["text", "email", "tel", "url", "number", "date", "combobox", "select"];

  function scan() {
    document.querySelectorAll(`[${KEY}]`).forEach(e => e.removeAttribute(KEY));
    const out = [], at = [], groups = new Map();
    let n = 0;
    for (const el of document.querySelectorAll("input, select, textarea")) {
      const k = kind(el);
      if (k === "radio" || k === "checkbox") {
        const g = k === "radio" && el.name ? `${el.form ? "f" : ""}:${el.name}` : el.closest("fieldset, [role=group], .application-question, [class*='_fieldEntry_']") || el;
        groups.set(g, [...(groups.get(g) || []), el]);
        continue;
      }
      if (!TEXTY.includes(k) || !shown(el) || !usable(el) || el.getAttribute("aria-hidden") === "true") continue;
      const raw = labelOf(el), key = `jf${++n}`;
      el.setAttribute(KEY, key);
      out.push({ key, question: clean(raw), kind: k, required: el.required || el.getAttribute("aria-required") === "true" || /[*✱]/.test(raw), limit: el.maxLength > 0 ? el.maxLength : null,
        filled: !!(k === "combobox" ? comboValue(el) : el.value), options: k === "select" ? [...el.options].filter(o => o.value !== "" && !/^(select|choose|please|--)/i.test(clean(o.text))).map(o => clean(o.text)) : [] });
      at.push(el);
    }
    for (const els of groups.values()) {
      const live = els.filter(e => !e.disabled && (shown(e) || (e.id && document.querySelector(`label[for="${CSS.escape(e.id)}"]`) && shown(document.querySelector(`label[for="${CSS.escape(e.id)}"]`))) || (e.closest("label") && shown(e.closest("label")))));
      if (!live.length) continue;
      const raw = groupLabel(live) || "", key = `jf${++n}`;
      live.forEach(e => e.setAttribute(KEY, key));
      const agree = live[0].type === "checkbox" && live.length === 1 && AGREE.test(`${raw} ${optionOf(live[0])}`);
      out.push({ key, question: clean(raw), kind: agree ? "agree" : live[0].type, required: live.some(e => e.required) || /[*✱]/.test(raw), limit: null, filled: live.some(e => e.checked), options: live.map(optionOf) });
      at.push(live[0]);
    }
    for (const g of document.querySelectorAll("[class*='_yesno_']")) {       // Ashby's Yes and No are buttons, so they stay yours
      out.push({ key: `jf${++n}`, question: clean(g.closest(CONTAINER)?.querySelector(LABEL)?.textContent), kind: "agree", required: true, limit: null, filled: !!g.querySelector("[aria-pressed=true], [class*=active]"), options: ["Yes", "No"] });
      at.push(g);
    }
    return out.filter(f => f.question).sort((a, b) => at[out.indexOf(a)].compareDocumentPosition(at[out.indexOf(b)]) & 4 ? -1 : 1);
  }
  const comboValue = el => el.value || clean(el.closest("[class*=control], .select__control")?.querySelector("[class*=singleValue], [class*=single-value]")?.textContent);

  function setValue(el, v) {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement : el.tagName === "SELECT" ? HTMLSelectElement : HTMLInputElement;
    Object.getOwnPropertyDescriptor(proto.prototype, "value").set.call(el, v);
    el.dispatchEvent(new InputEvent("input", { bubbles: true, data: v, inputType: "insertText" }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }
  // The option that says the same thing, or nothing. Never the nearest guess.
  function pick(options, v) {
    const n = norm(v), i = options.findIndex(o => norm(o) === n);
    if (i >= 0) return i;
    const lead = n.match(/^(yes|no)\b/)?.[1];
    if (!lead) return -1;
    const c = options.map((o, j) => [norm(o), j]).filter(([o]) => new RegExp(`^${lead}\\b`).test(o));
    return c.length === 1 ? c[0][1] : -1;
  }
  const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
  function auDate(v) {                                     // day first, always
    let m = v.trim().match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/), y, mo, d;
    if (m) [y, mo, d] = [+m[1], +m[2], +m[3]];
    else if ((m = v.trim().match(/^(\d{1,2})(?:st|nd|rd|th)?[ /.-]+([A-Za-z]{3,9}|\d{1,2})[ /.,-]+(\d{4})$/))) [d, mo, y] = [+m[1], /\d/.test(m[2]) ? +m[2] : MONTHS.indexOf(m[2].slice(0, 3).toLowerCase()) + 1, +m[3]];
    else return null;
    const t = new Date(Date.UTC(y, mo - 1, d));
    return t.getUTCMonth() === mo - 1 && t.getUTCDate() === d ? t.toISOString().slice(0, 10) : null;
  }
  const mark = (el, ok = true) => { const t = el.closest("label") || el; t.style.outline = `3px solid ${ok ? "#1f7a4d" : "#b36b00"}`; t.style.outlineOffset = "2px"; };
  const no = message => ({ ok: false, message });
  const wait = ms => new Promise(r => setTimeout(r, ms));

  async function put(el, value) {
    if (!el || !el.isConnected) return no("That field has gone. Scan the page again.");
    if (!usable(el)) return no("Fill this one in yourself.");
    const k = kind(el);
    if (k === "radio" || k === "checkbox") {
      const key = el.getAttribute(KEY), els = key ? [...document.querySelectorAll(`[${KEY}="${key}"]`)] : k === "radio" && el.name ? [...document.querySelectorAll(`input[type=radio][name="${CSS.escape(el.name)}"]`)] : [el];
      if (k === "checkbox" && els.length === 1 && AGREE.test(`${groupLabel(els)} ${optionOf(els[0])}`)) return no("Read this one and tick it yourself.");
      const i = pick(els.map(optionOf), value);
      if (i < 0) return no("None of the options match your answer. Choose one yourself.");
      if (!els[i].checked) els[i].click();
      if (!els[i].checked) return no("The page didn't keep that choice. Choose it yourself.");
      mark(els[i]);
      return { ok: true, shown: optionOf(els[i]) };
    }
    if (k === "select") {
      const opts = [...el.options], i = pick(opts.map(o => clean(o.text)), value);
      if (i < 0) return no("None of the options match your answer. Choose one yourself.");
      setValue(el, opts[i].value);
      mark(el);
      return el.value === opts[i].value ? { ok: true, shown: clean(opts[i].text) } : no("The page didn't keep that choice.");
    }
    if (k === "combobox") return combo(el, value);
    if (k === "file") return no("Use the Attach button for files.");
    if (el.isContentEditable) {
      el.focus();
      el.textContent = value;
      el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: value }));
      mark(el);
      return { ok: true, shown: clean(el.textContent) };
    }
    let v = value;
    if (k === "date") { v = auDate(value); if (!v) return no("This field needs a date."); }
    if (k === "number") { const m = value.replace(/,/g, "").match(/^\$?\s*(\d+(?:\.\d+)?)\s*(?:years?|weeks?|days?)?$/i); if (!m) return no("This field needs a number only."); v = m[1]; }
    if (el.maxLength > 0 && v.length > el.maxLength) return no(`Your answer is ${v.length} characters. This field allows ${el.maxLength}.`);
    if (el.tagName === "INPUT" && /\n/.test(v)) v = v.replace(/\s*\n\s*/g, " ");
    el.focus();
    setValue(el, v);
    el.dispatchEvent(new FocusEvent("blur"));
    await wait(30);
    if (el.value !== v) return no(`The page changed it to "${el.value}". Check this one.`);
    mark(el);
    return { ok: true, shown: v };
  }
  async function combo(el, value) {
    const options = () => {
      const box = document.getElementById(el.getAttribute("aria-controls") || el.getAttribute("aria-owns") || "");
      return [...(box || document).querySelectorAll("[role=option]")].filter(shown);
    };
    el.focus();
    el.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    await wait(120);
    if (!options().length) { setValue(el, /^(yes|no)\b/i.exec(value)?.[0] || value); await wait(500); }
    const list = options(), i = pick(list.map(o => clean(o.textContent)), value);
    if (i < 0) { setValue(el, ""); el.blur(); return no("Choose this one from its list yourself."); }
    const text = clean(list[i].textContent);
    for (const t of ["mousedown", "mouseup"]) list[i].dispatchEvent(new MouseEvent(t, { bubbles: true }));
    if (list[i].isConnected && !list[i].closest("button, a")) list[i].click();
    await wait(80);
    mark(el);
    return { ok: true, shown: text };
  }

  async function fill(jobs) {
    const out = [];
    for (const j of jobs) {
      const el = document.querySelector(`[${KEY}="${j.key}"]`);
      out.push({ key: j.key, ...(await put(el, j.value)) });
      if (/ashbyhq\.com$/.test(location.hostname)) await wait(900);      // Ashby saves each field as it changes, and drops saves that overlap
    }
    return out;
  }
  const canTake = el => el && (el.isContentEditable || ["INPUT", "SELECT", "TEXTAREA"].includes(el.tagName)) && !["file", "submit", "button", "reset", "image", "hidden"].includes(el.type);

  // Insert at the field you're in, or wait for the next field you click.
  let armed = null;
  async function insert(value) {
    const el = document.activeElement;
    if (canTake(el) && !el.value && !clean(el.isContentEditable ? el.textContent : "") && !["radio", "checkbox"].includes(el.type)) return { ...(await put(el, value)), question: clean(labelOf(el)) };
    if (armed) armed.stop();
    return new Promise(done => {
      const end = r => { document.removeEventListener("click", on, true); clearTimeout(t); armed = null; document.documentElement.style.cursor = ""; done(r); };
      const on = async e => {
        const el = e.target.closest("input, select, textarea, [contenteditable=''], [contenteditable=true]") || e.target.closest("label")?.control;
        if (!canTake(el)) return;
        e.preventDefault();
        document.removeEventListener("click", on, true);
        await wait(0);
        end({ ...(await put(el, value)), question: clean(["radio", "checkbox"].includes(el.type) ? groupLabel([el]) : labelOf(el)) });
      };
      const t = setTimeout(() => end(no("Nothing was clicked, so nothing was inserted.")), 30000);
      armed = { stop: () => end(no("")) };
      document.documentElement.style.cursor = "copy";
      document.addEventListener("click", on, true);
    });
  }
  const FILES = { resume: /resume|résumé|curriculum|\bcv\b/i, cover_letter: /cover/i, criteria: /criteria|supporting|additional|other/i };
  function attach(role, name, type, b64) {
    const all = [...document.querySelectorAll("input[type=file]")].filter(e => !e.disabled);
    const about = e => `${labelOf(e)} ${e.closest(CONTAINER)?.querySelector(LABEL)?.textContent || ""} ${e.name} ${e.id}`;
    let c = all.filter(e => FILES[role].test(about(e)));
    if (!c.length && role === "resume" && all.length === 1 && !FILES.cover_letter.test(about(all[0]))) c = all;
    if (c.length !== 1) return no(`Attach ${name} by hand. The page has ${c.length ? "more than one" : "no clear"} place for it.`);
    const ext = "." + name.split(".").pop(), accept = c[0].accept || "";
    if (accept && !accept.split(",").some(a => a.trim().toLowerCase() === ext || a.trim() === type || a.trim() === "application/*" || a.trim() === "*/*")) return no(`This form doesn't take ${ext} files. Attach the other version by hand.`);
    const dt = new DataTransfer();
    dt.items.add(new File([Uint8Array.from(atob(b64), x => x.charCodeAt(0))], name, { type }));
    c[0].files = dt.files;
    c[0].dispatchEvent(new Event("input", { bubbles: true }));
    c[0].dispatchEvent(new Event("change", { bubbles: true }));
    mark(c[0].closest(CONTAINER) || c[0]);
    return { ok: true, shown: name };
  }
  const human = () => !!document.querySelector("iframe[src*='captcha'][title*='challenge' i], iframe[src*='challenges.cloudflare'], .h-captcha iframe, .g-recaptcha:not([data-size=invisible]) iframe");
  globalThis.__jobfriend = { scan, fill, insert, attach, human, html: () => document.documentElement.outerHTML.slice(0, 3900000) };
})();
