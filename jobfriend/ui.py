"""The Gradio interface. It only calls Service, so the command line and tests exercise the same rules."""
from __future__ import annotations

import difflib
import functools
import re
from html import escape as h

import gradio as gr

from . import library
from .answers import remember
from .contracts import ApplicationPack, Assessment, JobPosting, Profile, Settings
from .service import STATES, Service
from .store import UserError
from .text import same_company

CSS = """
.gradio-container{max-width:1180px!important;margin:0 auto!important}.gradio-container main,.gradio-container .contain,.gradio-container .tabs{width:100%!important;min-width:0}
.gradio-container{--font-mono:var(--font);--block-info-text-color:#50606d;--block-label-text-color:#334450}.dark.gradio-container,.dark .gradio-container{--block-info-text-color:#a3b3be;--block-label-text-color:#c5d2da}
.jf h2{font-size:1.35rem;margin:0 0 2px;font-weight:650}.jf h3{font-size:1rem;margin:14px 0 6px;font-weight:650}
.jf .sub{color:#50606d}.dark .jf .sub{color:#a3b3be}.jf tr,.jf tbody,.jf thead{border:0!important}.jf p{margin:4px 0}
.jf table{width:100%;border-collapse:collapse;font-size:.94rem;border:0!important}.jf td,.jf th{padding:8px 12px 8px 0!important;border:0!important;border-bottom:1px solid var(--border-color-primary)!important;vertical-align:top;text-align:left}
.jf .tag{display:inline-block;min-width:62px;font-weight:650}.jf .met{color:#1f7a4d}.jf .partial{color:#9a6200}.jf .gap,.jf .block{color:#b3261e}
.dark .jf .met{color:#6fd3a0}.dark .jf .partial{color:#f0c060}.dark .jf .gap,.dark .jf .block{color:#ff9a90}
.jf ins{background:#cdeedb;color:#0d3b24;text-decoration:none;border-radius:3px;padding:0 2px}.jf del{background:#f8d7d4;color:#5c1712;border-radius:3px;padding:0 2px}
.jf ol{margin:4px 0 4px 20px;padding:0;list-style:decimal}.jf ul{margin:4px 0 4px 20px;padding:0;list-style:disc}.jf li{margin:3px 0}.jf li.up{font-weight:650}
.jf .ok{border-left:4px solid #1f7a4d;padding:8px 14px}.jf .stop{border-left:4px solid #b3261e;padding:8px 14px}
.jf-card{border:1px solid var(--border-color-primary)!important;border-radius:8px!important;padding:12px 14px!important}
[data-testid="status-tracker"]:has(.error){display:none!important} /* the message already shows as a notice; the overlay would cover the buttons */
.jf iframe{width:100%;height:72vh;border:1px solid var(--border-color-primary);border-radius:8px;background:#fff}
"""


def theme():
    font = ["system-ui", "Segoe UI", "Arial", "sans-serif"]
    return gr.themes.Base(primary_hue="teal", neutral_hue="slate", font=font, font_mono=["Consolas", "monospace"]).set(
        button_primary_background_fill="#0b5c5c", button_primary_background_fill_hover="#0e7373", button_primary_text_color="#ffffff",
        button_primary_background_fill_dark="#0e7373", button_primary_background_fill_hover_dark="#128a8a", block_label_text_size="*text_sm")


def safe(fn):
    """Show a clear message instead of a stack trace."""
    @functools.wraps(fn)
    def run(*a, **k):
        try:
            return fn(*a, **k)
        except UserError as e:
            raise gr.Error(str(e), title="Not done", duration=8, print_exception=False) from e
    return run


def box(html: str) -> str:
    return f'<div class="jf">{html}</div>'


def diff(a: str, b: str) -> str:
    x, y = re.findall(r"\s+|[^\s]+", a), re.findall(r"\s+|[^\s]+", b)
    out = []
    for op, i, j, m, n in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
        if op == "equal":
            out.append(h("".join(x[i:j])))
        else:
            out.append((f"<del>{h(''.join(x[i:j]))}</del>" if j > i else "") + (f"<ins>{h(''.join(y[m:n]))}</ins>" if n > m else ""))
    return "".join(out)


def build(svc: Service) -> gr.Blocks:
    st = svc.store

    # ---- views
    def ordered():
        """Highest priority first, then the best match."""
        return sorted(st.rows(), key=lambda r: (-(r["priority"] or 0), -(r["fit"] or 0)))

    def full_id(short):
        return next((r["id"] for r in st.rows() if r["id"].endswith(str(short))), "")

    def job_rows():
        out = []
        for r in st.rows():
            p = st.get(r["id"], JobPosting)
            out.append([r["state"] == "new" and not svc.duplicate_block(r["id"]), r["title"], r["company"], r["fit"] if r["recommendation"] else None,
                        {"apply": "Good match", "consider": "Possible", "skip": "Weak match"}.get(r["recommendation"], ""), STATES.get(r["state"], r["state"]),
                        {0: "", 1: "Low", 2: "Medium", 3: "High"}[r["priority"] or 0], f"{p.closes_on:%d/%m/%Y}" if p and p.closes_on else "",
                        svc.duplicate_block(r["id"]) if r["state"] == "new" else r["note"] or "", r["id"][-6:]])
        return out

    def blocked():
        return [(f"{r['title']}, {r['company']}", r["id"]) for r in st.rows() if r["state"] == "new" and svc.duplicate_block(r["id"])]

    def review_choices():
        return [(f"{r['title']}, {r['company']}" + (" (approved)" if r["state"] == "approved" else ""), r["id"]) for r in ordered() if r["state"] in ("draft", "approved")]

    def apply_choices():
        return [(f"{r['title']}, {r['company']}" + (" (check if sent)" if r["state"] == "unconfirmed" else ""), r["id"]) for r in st.rows() if r["state"] in ("approved", "unconfirmed")]

    def head_html(i):
        if not i:
            return box("<h2>Nothing to review</h2><p class='sub'>Add jobs and prepare them on the Jobs tab.</p>")
        p, a, r = st.need(i, JobPosting), st.get(i, Assessment), st.row(i)
        bits = [x for x in (p.company, p.location, p.work_type, p.salary_text) if x]
        advice = {"apply": "Good match", "consider": "Possible match", "skip": "Weak match"}.get(a.recommendation, "") if a else ""
        checks = "".join(f"<li>{h(c)}</li>" for c in a.checks) if a else ""
        link = f' <a href="{h(p.source_url, quote=True)}" target="_blank" rel="noopener noreferrer">See the ad</a>' if p.source_url and p.source_url.startswith("http") else ""
        return box(f"<h2>{h(p.title)}</h2><p class='sub'>{h(', '.join(bits))}</p><p><b>{advice}</b>, {a.fit if a else 0}% of what the ad asks for is backed by your facts.{link}</p>"
                   + (f"<ul>{checks}</ul>" if checks else "") + (f"<p class='sub'>{h(r['note'])}</p>" if r["note"] else ""))

    def req_html(i):
        a = st.get(i, Assessment) if i else None
        if not a:
            return ""
        by = {e.evidence_id: e for e in st.evidence()}
        word = {"met": "Met", "partial": "Partly", "gap": "Gap", "unknown": "Check"}
        rows = "".join(f"<tr><td><span class='tag {q.match}'>{word[q.match]}</span></td><td>{h(q.text)}" + (" <span class='sub'>(desirable)</span>" if q.kind == "desirable" else "") +
                       (f"<br><span class='sub'>{h(q.note)}</span>" if q.note else "") + "</td><td>" + "".join(f"<p>{h(by[x].claim)}</p>" for x in q.evidence_ids[:2] if x in by) + "</td></tr>"
                       for q in a.requirements)
        return box(f"<table><tr><th></th><th>The ad asks for</th><th>Your evidence</th></tr>{rows}</table>" if rows else "<p>No clear requirements were found in this ad. Read it yourself before you approve.</p>")

    def status_html(i):
        if not i or not st.get(i, ApplicationPack):
            return ""
        pack = svc.pack(i)
        if svc.approved(i):
            return box(f"<div class='ok'><b>Approved.</b> Files are in {h(str(svc.ready_folder(i)))}. Changing anything here removes the approval.</div>")
        stop = svc.blockers(i)
        warn = [f"{f.where}: {f.message}" for f in pack.guard_findings if f.severity == "warn"]

        def ul(xs):
            return "<ul>" + "".join(f"<li>{h(x)}</li>" for x in xs) + "</ul>"
        ai = f"<p class='sub'>AI wording from {h(pack.ai_use[-1].provider)} ({h(pack.ai_use[-1].model)}) was used.</p>" if pack.ai_use else ""
        return box((f"<div class='stop'><b>Before you approve</b>{ul(stop)}</div>" if stop else "<div class='ok'><b>Ready for your approval.</b></div>") +
                   (f"<h3>Worth a look</h3>{ul(warn)}" if warn else "") + ai)

    def gaps(i):
        a = st.get(i, Assessment) if i else None
        return [q.text for q in a.requirements if q.match in ("gap", "partial")] if a else []

    def resumes_for(i):
        a = st.get(i, Assessment) if i else None
        names = {r.variant_id: r.internal_label for r in st.resumes()}
        rank = {x.variant_id: x for x in a.resume_ranking} if a else {}
        ids = [x.variant_id for x in a.resume_ranking if x.variant_id in names] if a else []
        return [(f"{names[v]}: {rank[v].score}" + (f" ({'; '.join(rank[v].reasons)})" if rank[v].reasons else ""), v) for v in ids]

    with gr.Blocks(title="JobFriend") as demo:
        tick = gr.State(0)
        with gr.Tabs() as tabs:
            # ================= Jobs
            with gr.Tab("Jobs", id="jobs") as t_jobs:
                with gr.Row():
                    with gr.Column(scale=3, min_width=360):
                        paste = gr.Textbox(label="Paste job ads", lines=7, max_lines=14, info="Paste one ad, or several with a line of === between them. A link to an employer's own page works too. For SEEK and LinkedIn, paste the text.")
                    with gr.Column(scale=1, min_width=220):
                        files = gr.File(label="Or add saved ads", file_count="multiple", file_types=[".txt", ".html", ".htm", ".json", ".docx"], height=150)
                        inbox = gr.Button("Read inbox folder")
                with gr.Row():
                    add = gr.Button("Add jobs", variant="primary", scale=1, min_width=160)
                    add_prep = gr.Button("Add and prepare", scale=1, min_width=160)
                said = gr.HTML()
                heads = ["Prepare", "Role", "Company", "Match %", "Advice", "Status", "Priority", "Closes", "Note", "ID"]
                table = gr.Dataframe(headers=heads, datatype=["bool", "str", "str", "number", "str", "str", "str", "str", "str", "str"], value=job_rows, interactive=True, wrap=True, type="array",
                                     static_columns=[1, 2, 3, 4, 5, 7, 8, 9], column_widths=["115px", "190px", "150px", "80px", "100px", "110px", "85px", "95px", "225px", "85px"],
                                     label="Your jobs. Tick the ones to prepare. Type High, Medium or Low as a priority.", row_count=(0, "dynamic"), column_count=(len(heads), "fixed"), max_height=460)
                with gr.Row():
                    prep = gr.Button("Prepare ticked jobs", variant="primary", scale=1, min_width=180)
                    start = gr.Button("Start reviewing", scale=1, min_width=180)
                with gr.Group(visible=bool(blocked())) as dup_box:
                    dup_pick = gr.Dropdown(blocked(), label="Possible duplicates", info="These look like jobs you already have. To prepare one anyway, say why.")
                    dup_why = gr.Textbox(label="Why go ahead?", placeholder="For example: different team, new requisition")
                    dup_go = gr.Button("Go ahead with this one")

            # ================= Review
            with gr.Tab("Review", id="review") as t_review:
                with gr.Row(equal_height=True):
                    pick = gr.Dropdown([], label="Application", scale=5, min_width=320, interactive=True)
                    nxt = gr.Button("Next to review", scale=1, min_width=150)
                head = gr.HTML()
                with gr.Column(visible=False) as body:
                    with gr.Accordion("What the ad asks for, and your evidence", open=True):
                        req = gr.HTML()
                        with gr.Accordion("Fill a gap with a fact", open=False):
                            gap = gr.Dropdown([], label="Requirement", interactive=True)
                            fact = gr.Textbox(label="What have you done that shows this?", placeholder="Start with what you did, such as: Managed rosters for 40 staff across two sites.", lines=2)
                            with gr.Row():
                                fact_emp = gr.Textbox(label="Employer", scale=1)
                                fact_role = gr.Textbox(label="Your role", scale=1)
                            fact_go = gr.Button("Save fact and match again")
                    with gr.Accordion("Résumé", open=True):
                        variant = gr.Dropdown([], label="Résumé used, best match first. Choosing another prepares the draft again.", interactive=True)
                        edits_box = gr.Column()
                        with gr.Accordion("Change another line yourself", open=False):
                            line = gr.Dropdown([], label="Line", interactive=True)
                            line_new = gr.Textbox(label="New wording. The formatting stays the same.", lines=2)
                            line_go = gr.Button("Save this line")
                    with gr.Accordion("Cover letter", open=True):
                        use_letter = gr.Checkbox(label="Include a cover letter", value=True)
                        letter = gr.Textbox(label="Letter text, without the greeting and sign-off. Leave a blank line between paragraphs.", lines=12, max_lines=30)
                        letter_go = gr.Button("Save letter")
                    crit_box = gr.Column()
                    ans_box = gr.Column()
                    with gr.Accordion("Preview documents", open=False):
                        prev_go = gr.Button("Build preview")
                        prev = gr.HTML()
                    status = gr.HTML()
                    with gr.Row():
                        approve = gr.Button("Approve this application", variant="primary", scale=2, min_width=220)
                        redo = gr.Button("Prepare again", scale=1, min_width=140)
                        drop = gr.Button("Not applying", scale=1, min_width=140)

            # ================= Questions
            with gr.Tab("Questions", id="questions") as t_q:
                gr.HTML(box("<h2>Questions waiting for you</h2><p class='sub'>Answer once. Every application that asks the same thing gets the answer. "
                            "Anything filled in below came from a similar saved answer, so check it. Leave a box empty to skip it.</p>"))
                q_box = gr.Column()

            # ================= Apply
            with gr.Tab("Apply", id="apply") as t_apply:
                ap = gr.Dropdown([], label="Approved application", interactive=True, info="The browser helper uses whichever one is chosen here.")
                ap_note = gr.HTML()
                with gr.Row():
                    with gr.Column(scale=3, min_width=420):
                        frame = gr.HTML()
                    with gr.Column(scale=1, min_width=260):
                        gr.HTML(box("<h3>After you press Submit on the employer's site</h3>"))
                        outcome = gr.Radio([("Sent, and I saw a confirmation", "confirmed"), ("Not sure it was sent", "unconfirmed"), ("Didn't send it yet", "not_submitted"), ("Decided not to apply", "abandoned")],
                                           label="What happened?")
                        ref = gr.Textbox(label="Confirmation", placeholder="Reference number, thank-you page or email")
                        dev = gr.Textbox(label="Anything you typed differently on the form", lines=3)
                        rec = gr.Button("Save outcome", variant="primary")

            # ================= My material
            with gr.Tab("My material", id="material") as t_mat:
                with gr.Accordion("Your details", open=not st.profile.full_name):
                    with gr.Row():
                        f_name = gr.Textbox(label="Full name")
                        f_email = gr.Textbox(label="Email")
                        f_phone = gr.Textbox(label="Phone")
                    with gr.Row():
                        f_loc = gr.Textbox(label="Location", placeholder="Suburb or city, state")
                        f_li = gr.Textbox(label="LinkedIn")
                        f_sign = gr.Textbox(label="Letter sign-off")
                    f_save = gr.Button("Save details", variant="primary")
                with gr.Accordion("Résumés", open=True):
                    cv_up = gr.File(label="Add Word résumés (.docx)", file_count="multiple", file_types=[".docx"], height=130)
                    cv_msg = gr.HTML()
                    cv_tab = gr.Dataframe(headers=["Your label", "Use for (words in the job title or ad)", "Facts", "File", "ID"], datatype="str", type="array", interactive=True, static_columns=[2, 3, 4], wrap=True,
                                          label="Labels are only for you. Employers never see them.", row_count=(0, "dynamic"), column_count=(5, "fixed"))
                    with gr.Row():
                        cv_save = gr.Button("Save labels")
                        cv_del = gr.Dropdown([], label="Remove a résumé", interactive=True)
                        cv_rm = gr.Button("Remove")
                with gr.Accordion("Facts from your résumés", open=True):
                    ev_msg = gr.HTML()
                    ev_pick = gr.CheckboxGroup([], label="Untick anything that is wrong, then confirm the rest", show_select_all=True)
                    ev_go = gr.Button("Confirm ticked facts", variant="primary")
                    with gr.Accordion("Add a fact that isn't in a résumé", open=False):
                        nf = gr.Textbox(label="Fact", placeholder="Managed a $900K software renewal and saved 12%.")
                        with gr.Row():
                            nf_e = gr.Textbox(label="Employer")
                            nf_r = gr.Textbox(label="Your role")
                        nf_go = gr.Button("Save fact")
                    secret = gr.Dropdown([], multiselect=True, label="Employers or clients never to name in new wording", interactive=True)
                with gr.Accordion("Saved answers", open=False):
                    an_tab = gr.Dataframe(headers=["Question", "Answer", "Company", "Check again by", "ID"], datatype="str", type="array", interactive=True, static_columns=[0, 2, 3, 4], wrap=True,
                                          label="Edit an answer, then save. Clear an answer to delete it.", row_count=(0, "dynamic"), column_count=(5, "fixed"))
                    an_save = gr.Button("Save answers")
                with gr.Accordion("AI, files and browser helper", open=False):
                    with gr.Row():
                        s_prov = gr.Dropdown([("Off (rules only)", "none"), ("Claude Code on this computer", "claude-cli"), ("Anthropic API", "anthropic"), ("OpenAI or compatible server", "openai")], label="AI wording",
                                             info="When on, the ad and your confirmed facts go to that service. Your contact details don't.")
                        s_model = gr.Textbox(label="Model", info="Leave empty for the default.")
                        s_url = gr.Textbox(label="Server address", info="Only for a compatible server, such as http://localhost:11434/v1")
                    with gr.Row():
                        s_pat = gr.Textbox(label="File names employers see", info="You can use {name}, {document}, {title} and {company}.")
                        s_att = gr.Radio([("PDF", "pdf"), ("Word", "docx")], label="File type the browser helper attaches")
                    s_save = gr.Button("Save settings", variant="primary")
                    code = gr.Textbox(label="Pairing code for the browser helper", interactive=False, buttons=["copy"])
                    code_new = gr.Button("Make a new code")

        # ---------------- Jobs events
        def jobs_view(msgs=None):
            b = blocked()
            html = box("<ul>" + "".join(f"<li>{h(m)}</li>" for _, m in msgs) + "</ul>") if msgs else ""
            return html, job_rows(), gr.update(visible=bool(b)), gr.update(choices=b, value=b[0][1] if b else None)
        jobs_out = [said, table, dup_box, dup_pick]

        @safe
        def do_add(text, fs, prepare, progress=gr.Progress()):
            msgs = svc.add_text(text) if text and text.strip() else []
            for f in fs or []:
                msgs += svc.add_file(f)
            if not msgs:
                raise UserError("Paste an ad or choose a file first.")
            if prepare:
                ids = [i for i, m in msgs if i and m.startswith("Added") and not svc.duplicate_block(i)]
                if ids:
                    msgs = msgs + run_batch(ids, progress)
            bad = any(i is None for i, _ in msgs)
            return "" if not bad else gr.update(), None, *jobs_view(msgs)

        def run_batch(ids, progress):
            res = svc.prepare_batch(ids, lambda n, t, title: progress((n, t), desc=f"Prepared {title}"))
            return [(i, f"{st.row(i)['title']}: {m or 'ready to review.'}") for i, m in res]
        add.click(lambda t, f: do_add(t, f, False), [paste, files], [paste, files, *jobs_out])
        add_prep.click(lambda t, f, progress=gr.Progress(): do_add(t, f, True, progress), [paste, files], [paste, files, *jobs_out])
        inbox.click(safe(lambda: jobs_view(svc.read_inbox() or [(None, f"No new files in {st.home / 'inbox'}.")])), None, jobs_out)

        @safe
        def do_prepare(rows, progress=gr.Progress()):
            save_priority(rows)
            ids = [full_id(r[9]) for r in rows or [] if r[9] and str(r[0]).lower() == "true"]
            if not ids:
                raise UserError("Tick at least one job.")
            return jobs_view(run_batch(ids, progress))

        def save_priority(rows):
            now = {r["id"]: r["priority"] for r in st.rows()}
            for r in rows or []:
                n = {"low": 1, "medium": 2, "high": 3}.get(str(r[6] or "").strip().lower(), 0)
                i = full_id(r[9]) if r[9] else ""
                if i and n != now[i]:
                    svc.set_priority(i, n)
        prep.click(do_prepare, table, jobs_out)
        table.input(safe(save_priority), table, None, show_progress="hidden")

        @safe
        def do_dup(i, why):
            if not i:
                raise UserError("Choose a job.")
            svc.override_duplicate(i, why or "")
            svc.prepare(i)
            return "", *jobs_view([(i, f"{st.row(i)['title']}: ready to review.")])
        dup_go.click(do_dup, [dup_pick, dup_why], [dup_why, *jobs_out])
        t_jobs.select(lambda: jobs_view()[1:], None, jobs_out[1:], show_progress="hidden")

        # ---------------- Review events
        rev_out = [head, body, req, gap, variant, line, line_new, use_letter, letter, prev, status, tick]

        def show(i, n):
            pack = st.get(i, ApplicationPack) if i else None
            if not pack:
                return head_html(None), gr.update(visible=False), "", *[gr.update()] * 6, "", "", n + 1
            g, lines = gaps(i), svc.resume_lines(i)
            return (head_html(i), gr.update(visible=True), req_html(i), gr.update(choices=g, value=g[0] if g else None), gr.update(choices=resumes_for(i), value=pack.variant_id),
                    gr.update(choices=[(t.replace("\t", "  ")[:140], a) for a, t in lines], value=None), "", pack.include_letter, "\n\n".join(x.text for x in pack.letter), "", status_html(i), n + 1)

        def open_review(cur):
            c = review_choices()
            ids = [x[1] for x in c]
            v = cur if cur in ids else next((r["id"] for r in ordered() if r["state"] == "draft"), ids[0] if ids else None)
            return gr.update(choices=c, value=v)

        def next_id(cur):
            ids = [r["id"] for r in ordered() if r["state"] == "draft"]
            after = ids[ids.index(cur) + 1:] if cur in ids else ids
            return next(iter(after or [x for x in ids if x != cur]), None)

        def go_next(cur):
            n = next_id(cur)
            if not n:
                gr.Info("Nothing else to review.")
            return gr.update(choices=review_choices(), value=n or cur)
        t_review.select(open_review, pick, pick, show_progress="hidden").then(show, [pick, tick], rev_out, show_progress="hidden")
        pick.input(show, [pick, tick], rev_out, show_progress="hidden")
        nxt.click(go_next, pick, pick).then(show, [pick, tick], rev_out, show_progress="hidden")
        start.click(lambda: gr.Tabs(selected="review"), None, tabs).then(open_review, pick, pick).then(show, [pick, tick], rev_out, show_progress="hidden")

        @safe
        def do_fact(i, claim, emp, role):
            svc.add_fact(i, claim, emp, role)
            gr.Info("Saved. It counts for later jobs too.")
            return "", head_html(i), req_html(i), gr.update(choices=gaps(i)), status_html(i)
        fact_go.click(do_fact, [pick, fact, fact_emp, fact_role], [fact, head, req, gap, status]).success(lambda n: n + 1, tick, tick, show_progress="hidden")

        @safe
        def do_variant(i, v, use, n):
            if v and v != svc.pack(i).variant_id:
                svc.prepare(i, v, use)
            return show(i, n)
        variant.input(do_variant, [pick, variant, use_letter, tick], rev_out)

        @safe
        def do_redo(i, v, use, n):
            svc._change(i)
            svc.prepare(i, v, use)
            return show(i, n)
        redo.click(do_redo, [pick, variant, use_letter, tick], rev_out)
        line.input(lambda i, a: next((t for x, t in svc.resume_lines(i) if x == a), ""), [pick, line], line_new, show_progress="hidden")

        @safe
        def do_line(i, a, t, n):
            svc.add_own_edit(i, a, t)
            return "", status_html(i), n + 1
        line_go.click(do_line, [pick, line, line_new, tick], [line_new, status, tick])

        @safe
        def do_letter(i, t):
            if i and t.strip() != "\n\n".join(x.text for x in svc.pack(i).letter):
                svc.set_letter(i, t)
            return status_html(i)
        letter.blur(do_letter, [pick, letter], status, show_progress="hidden")
        letter_go.click(do_letter, [pick, letter], status).success(lambda: gr.Info("Letter saved."), None, None)

        @safe
        def do_use(i, on):
            p = svc.set_letter(i, include=on)
            return "\n\n".join(x.text for x in p.letter), status_html(i)
        use_letter.input(do_use, [pick, use_letter], [letter, status], show_progress="hidden")

        @safe
        def do_preview(i, t):
            do_letter(i, t)
            r = svc.preview(i)
            n = st.row(i)["updated_at"] + str(svc.digest(svc.pack(i)))[:8]
            names = {"resume": "Résumé", "cover_letter": "Cover letter", "criteria": "Selection criteria"}
            out = "".join(f"<p><b>{h(w)}</b></p>" for w in r["warnings"])
            for f in r["files"]:
                url = f"/preview/{i}/{f['role']}?v={h(n)}"
                pages = f", {f['pages']} page{'s' if f['pages'] != 1 else ''}" if f["pages"] else ""
                out += f"<h3>{names[f['role']]}{pages} <a href='{url}' target='_blank'>Open in a new tab</a></h3>" + (f"<iframe src='{url}' title='{names[f['role']]}'></iframe>" if f["pages"] else "")
            return box(out)
        prev_go.click(do_preview, [pick, letter], prev)

        @safe
        def do_approve(i, t, n):
            if not i:
                raise UserError("Choose an application.")
            do_letter(i, t)
            svc.approve(i)
            title = st.row(i)["title"]
            v = next_id(i) or i
            gr.Info(f"{title} is approved and ready on the Apply tab." + (" Here's the next one." if v != i else ""))
            return gr.update(choices=review_choices(), value=v), *show(v, n)
        approve.click(do_approve, [pick, letter, tick], [pick, *rev_out])

        @safe
        def do_drop(i, n):
            v = next_id(i)
            svc.record(i, "abandoned")
            return gr.update(choices=review_choices(), value=v), *show(v, n)
        drop.click(do_drop, [pick, tick], [pick, *rev_out])

        with edits_box:
            @gr.render(inputs=[pick, tick], triggers=[tick.change])
            def edits_view(i, n):
                pack = st.get(i, ApplicationPack) if i else None
                if not pack:
                    return
                if not pack.edits:
                    gr.HTML(box("<p class='sub'>No changes suggested. This résumé goes out exactly as it is.</p>"))
                    return
                by = {e.evidence_id: e for e in st.evidence()}
                if sum(e.decision == "pending" for e in pack.edits) > 1:
                    all_go = gr.Button("Accept all changes below", size="sm")

                    @safe
                    def do_all(n=n):
                        a, left = svc.accept_all(i)
                        gr.Info(f"Accepted {a}." + (f" {left} need your attention first." if left else ""))
                        return status_html(i), n + 1
                    all_go.click(do_all, None, [status, tick])
                for k, e in enumerate(pack.edits, 1):
                    name = {"insert": "Add a line", "reorder": "Change the order", "replace_text": "Reword a line", "remove": "Remove a line"}[e.op]
                    state = {"pending": "", "accepted": ". Accepted", "edited": ". Accepted with your wording", "rejected": ". Rejected, so the original stays"}[e.decision]
                    with gr.Column(elem_classes=["jf-card"]):
                        if e.op == "reorder":
                            a, b = (e.before or "").split("\n"), (e.after or "").split("\n")
                            show_ = "<ol>" + "".join(f"<li class='{'up' if a.index(x) > j else ''}'>{h(x)}{' (moved up)' if a.index(x) > j else ''}</li>" for j, x in enumerate(b)) + "</ol>"
                        else:
                            show_ = f"<p>{diff(e.before or '', e.after or '') if e.before else '<ins>' + h(e.after or '') + '</ins>'}</p>"
                        src = "".join(f"<br>Evidence: {h(by[x].claim)}" for x in e.evidence_ids[:2] if x in by and by[x].claim != (e.after or ""))
                        bad = "".join(f"<p class='{'block' if f.severity == 'block' else 'partial'}'>{h(f.message)}</p>" for f in pack.guard_findings if f.where == f"Résumé change {k}")
                        gr.HTML(box(f"<b>{k}. {name}{state}</b>{show_}<p class='sub'>{h(e.reason)}{src}</p>{bad}"))
                        with gr.Row():
                            yes = gr.Button("Accept", size="sm", variant="secondary" if e.decision in ("accepted", "edited") else "primary", min_width=90, interactive=e.decision not in ("accepted", "edited"))
                            no = gr.Button("Reject", size="sm", min_width=90, interactive=e.decision != "rejected")
                            own = gr.Textbox(e.after, show_label=False, container=False, scale=5, min_width=300, visible=e.op in ("insert", "replace_text"), elem_id=f"own-{e.edit_id}")

                        @safe
                        def do_yes(text, eid=e.edit_id, op=e.op, n=n):
                            svc.decide(i, eid, "accepted", text if op != "reorder" else None)
                            return status_html(i), n + 1

                        @safe
                        def do_no(eid=e.edit_id, n=n):
                            svc.decide(i, eid, "rejected")
                            return status_html(i), n + 1
                        yes.click(do_yes, own, [status, tick], show_progress="hidden")
                        own.submit(do_yes, own, [status, tick], show_progress="hidden")
                        no.click(do_no, None, [status, tick], show_progress="hidden")
        with crit_box:
            @gr.render(inputs=[pick, tick], triggers=[tick.change])
            def crit_view(i, n):
                pack = st.get(i, ApplicationPack) if i else None
                if not pack or not pack.criteria:
                    return
                with gr.Accordion("Selection criteria", open=True):
                    for k, c in enumerate(pack.criteria):
                        t = gr.Textbox(c.text, label=f"{k + 1}. {c.criterion}", lines=5, max_lines=20, info=f"{len(c.text.split())} words" + (f" of {c.max_words}" if c.max_words else ""))

                        @safe
                        def save(text, k=k):
                            svc.set_criterion(i, k, text)
                            return status_html(i)
                        t.blur(save, t, status, show_progress="hidden")

                        @safe
                        def rm(k=k, n=n):
                            svc.drop_criterion(i, k)
                            return status_html(i), n + 1
                        gr.Button("This isn't a criterion", size="sm").click(rm, None, [status, tick])
        with ans_box:
            @gr.render(inputs=[pick, tick], triggers=[tick.change])
            def ans_view(i, n):
                pack = st.get(i, ApplicationPack) if i else None
                if not pack:
                    return
                with gr.Accordion(f"Screening answers ({sum(a.state in ('needs_answer', 'suggested') for a in pack.answers)} to check)", open=True):
                    for a in pack.answers:
                        if a.state == "on_form":
                            gr.HTML(box(f"<b>{h(a.question)}</b><p class='sub'>{h(a.note)}</p>"))
                            continue
                        note = {"ready": "Ready", "suggested": f"Check this. {a.note}", "needs_answer": f"Needs an answer. {a.note}"}[a.state]
                        with gr.Row(equal_height=True):
                            v = gr.Dropdown(a.options, value=a.value, label=a.question, info=note, scale=5, interactive=True) if a.options else \
                                gr.Textbox(a.value, label=a.question, info=note + (f" Up to {a.limit} characters." if a.limit else ""), scale=5, lines=1, max_lines=8)

                            @safe
                            def save_a(text, q=a.question, o=a.options, n=n):
                                svc.answer(q, text, o, [i])
                                return status_html(i), n + 1

                            @safe
                            def rm_a(q=a.question, n=n):
                                svc.drop_question(i, q)
                                return status_html(i), n + 1
                            with gr.Column(scale=1, min_width=110):
                                gr.Button("Save" if a.state == "ready" else "Use this", size="sm", variant="secondary" if a.state == "ready" else "primary").click(save_a, v, [status, tick], show_progress="hidden")
                                gr.Button("Not asked", size="sm").click(rm_a, None, [status, tick], show_progress="hidden")
                    with gr.Row(equal_height=True):
                        nq = gr.Textbox(label="Add a question the form asks", scale=5)

                        @safe
                        def add_q(q, n=n):
                            if not q.strip():
                                raise UserError("Type the question first.")
                            svc.add_question(i, q)
                            return status_html(i), n + 1
                        gr.Button("Add", size="sm", scale=1, min_width=110).click(add_q, nq, [status, tick])

        # ---------------- Questions events
        q_tick = gr.State(0)
        t_q.select(lambda n: n + 1, q_tick, q_tick, show_progress="hidden")
        with q_box:
            @gr.render(inputs=q_tick, triggers=[q_tick.change])
            def q_view(n):
                pend = svc.pending_questions()
                items = [(q["question"], q["options"], [a["id"] for a in q["apps"]]) for q in pend]
                comps = []
                for q in pend:
                    who = ", ".join(f"{a['title']} at {a['company']}" for a in q["apps"][:3]) + (f" and {len(q['apps']) - 3} more" if len(q["apps"]) > 3 else "")
                    info = f"Asked by {who}." + (f" {q['note']}." if q["note"] else "") + (f" Up to {q['limit']} characters." if q["limit"] else "")
                    comps.append(gr.Dropdown(q["options"], value=q["value"] or None, label=q["question"], info=info, interactive=True) if q["options"] else
                                 gr.Textbox(q["value"], label=q["question"], info=info, lines=1, max_lines=8))
                more = [q for q in svc.starter_questions() if q not in {x[0] for x in items}]
                if more:
                    gr.HTML(box("<h3>Common questions on Australian forms</h3><p class='sub'>Answer these now and most forms are partly done before you open them.</p>"))
                for q in more:
                    comps.append(gr.Textbox(label=q))
                    items.append((q, [], []))
                if not comps:
                    gr.HTML(box("<p>No questions are waiting.</p>"))
                    return

                @safe
                def save_all(*vals):
                    c = 0
                    for (q, o, ids), v in zip(items, vals):
                        if v and str(v).strip():
                            svc.answer(q, str(v), o, ids)
                            c += 1
                    if not c:
                        raise UserError("Nothing to save yet.")
                    gr.Info(f"Saved {c} answer{'s' if c > 1 else ''}.")
                    return n + 1
                gr.Button("Save all answers", variant="primary").click(save_all, comps, q_tick)

        # ---------------- Apply events
        def show_apply(i):
            if not i:
                return "", box("<h2>Nothing waiting to send</h2><p class='sub'>Approve an application on the Review tab and it appears here.</p>"), None, "", ""
            sent = svc.retry_check(i)
            if svc.approved(i):
                svc.set_active(i)
                return box(f"<div class='stop'>{h(sent)}</div>" if sent else f"<p class='sub'>Files are also saved in {h(str(svc.ready_folder(i)))}</p>"), box(f"<iframe src='/sheet/{h(i)}' title='Copy sheet'></iframe>"), None, "", ""
            return box("<div class='stop'>The approved files have changed. Review and approve this one again.</div>"), "", None, "", ""

        def open_apply(cur):
            c = apply_choices()
            ids = [x[1] for x in c]
            return gr.update(choices=c, value=cur if cur in ids else svc.active if svc.active in ids else ids[0] if ids else None)
        ap_out = [ap_note, frame, outcome, ref, dev]
        t_apply.select(open_apply, ap, ap, show_progress="hidden").then(safe(show_apply), ap, ap_out, show_progress="hidden")
        ap.input(safe(show_apply), ap, ap_out, show_progress="hidden")

        @safe
        def do_record(i, o, r, d):
            if not i:
                raise UserError("Choose an application.")
            svc.record(i, o, r or "", d or "")
            gr.Info({"confirmed": "Saved as sent. The Application Pipeline Manager can pick it up from the outbox folder.", "unconfirmed": "Saved. Check your email before you try again.",
                     "not_submitted": "It stays on this list.", "abandoned": "Closed."}[o])
            return open_apply(i)
        rec.click(do_record, [ap, outcome, ref, dev], ap).success(safe(show_apply), ap, ap_out, show_progress="hidden")

        # ---------------- My material events
        def ev_label(e):
            where = " at ".join(x for x in (e.role, e.employer) if x)
            return e.claim + (f"  [{where}, {e.period}]" if where else "")

        def material():
            p, s, ev = st.profile, st.settings, st.evidence()
            todo = [e for e in ev if e.status == "stated"]
            done = sum(e.status == "confirmed" for e in ev)
            clash = library.conflicts(ev)
            msg = f"<p>{done} confirmed. {len(todo)} waiting for you.</p>" + ("<h3>Your résumés disagree</h3><ul>" + "".join(f"<li>{h(c)}</li>" for c in clash) + "</ul>" if clash else "")
            emps = sorted({e.employer for e in ev if e.employer})
            rs = st.resumes()
            warns = "".join(f"<p class='partial'>{h(r.internal_label)}: {h(w)}</p>" for r in rs for w in r.warnings)
            return (p.full_name, p.email, p.phone, p.location, p.linkedin, p.letter_sign_off, box(warns), [[r.internal_label, ", ".join(r.use_for), str(len(r.evidence_ids)), r.original_name, r.variant_id] for r in rs],
                    gr.update(choices=[(r.internal_label, r.variant_id) for r in rs], value=None), box(msg), gr.update(choices=[(ev_label(e), e.evidence_id) for e in todo], value=[e.evidence_id for e in todo], visible=bool(todo)),
                    gr.update(visible=bool(todo)), gr.update(choices=emps, value=sorted({e.employer for e in ev if e.employer and not e.may_name_client})),
                    [[a.question, a.value, a.employer_scope or "", f"{a.review_on:%d/%m/%Y}" if a.review_on else "", a.answer_id] for a in st.answers()],
                    s.provider, s.model, s.base_url, s.filename_pattern, s.attach, st.token)
        mat_out = [f_name, f_email, f_phone, f_loc, f_li, f_sign, cv_msg, cv_tab, cv_del, ev_msg, ev_pick, ev_go, secret, an_tab, s_prov, s_model, s_url, s_pat, s_att, code]
        t_mat.select(material, None, mat_out, show_progress="hidden")

        def do_profile(n, e, p, loc, li, sg):
            st.save_profile(Profile(full_name=n.strip(), email=e.strip(), phone=p.strip(), location=loc.strip(), linkedin=li.strip(), letter_sign_off=sg.strip() or "Kind regards,"))
            gr.Info("Details saved.")
        f_save.click(safe(do_profile), [f_name, f_email, f_phone, f_loc, f_li, f_sign], None)

        @safe
        def do_upload(fs):
            for f in fs or []:
                with open(f, "rb") as fh:
                    library.import_resume(st, str(f).replace("\\", "/").rsplit("/", 1)[-1], fh.read())
            return None, *material()
        cv_up.upload(do_upload, cv_up, [cv_up, *mat_out])

        @safe
        def do_labels(rows):
            for lab, use, _, _, vid in rows or []:
                if vid:
                    r = st.resume(vid)
                    r.internal_label, r.use_for = (lab or "").strip() or r.internal_label, [x.strip() for x in (use or "").split(",") if x.strip()]
                    st.save_resume(r)
            gr.Info("Labels saved.")
            return material()
        cv_save.click(do_labels, cv_tab, mat_out)

        @safe
        def do_rm(v):
            if not v:
                raise UserError("Choose a résumé to remove.")
            if any((p := st.get(r["id"], ApplicationPack)) and p.variant_id == v for r in st.rows() if r["state"] in ("draft", "approved")):
                raise UserError("An open application uses this résumé. Finish it, or choose another résumé there first.")
            st.delete_resume(v)
            return material()
        cv_rm.click(do_rm, cv_del, mat_out)

        @safe
        def do_confirm(ids):
            todo = [e.evidence_id for e in st.evidence() if e.status == "stated"]
            n = library.confirm(st, ids or [])
            library.confirm(st, [x for x in todo if x not in set(ids or [])], "rejected")
            gr.Info(f"Confirmed {n} facts.")
            return material()
        ev_go.click(do_confirm, ev_pick, mat_out)

        @safe
        def do_new_fact(c, e, r):
            svc.add_fact(None, c or "", e or "", r or "")
            gr.Info("Fact saved.")
            return "", *material()
        nf_go.click(do_new_fact, [nf, nf_e, nf_r], [nf, *mat_out])

        def do_secret(names):
            for e in st.evidence():
                ok = not any(same_company(e.employer, n) for n in names or [])
                if e.employer and e.may_name_client != ok:
                    e.may_name_client = ok
                    st.save_evidence(e)
        secret.input(safe(do_secret), secret, None, show_progress="hidden")

        @safe
        def do_answers(rows):
            old = {a.answer_id: a for a in st.answers()}
            for _, v, _, _, aid in rows or []:
                a = old.get(aid)
                if a and not (v or "").strip():
                    st.delete_answer(aid)
                elif a and v.strip() != a.value:
                    a.value = v.strip()
                    st.save_answer(a)
                    if a.reuse != "employer" and not a.options_hash:
                        remember(st, a.question, v, reuse=a.reuse)          # also moves the review date on
            gr.Info("Answers saved.")
            return material()
        an_save.click(do_answers, an_tab, mat_out)

        @safe
        def do_settings(p, m, u, pat, att):
            if "{document}" not in pat:
                raise UserError("The file name needs {document} in it, so the résumé and letter get different names.")
            s = Settings(provider=p, model=m.strip(), base_url=u.strip(), filename_pattern=pat.strip(), attach=att)
            svc._provider(s)                              # say what is missing now, not at the first draft
            st.save_settings(s)
            gr.Info("Settings saved.")
        s_save.click(do_settings, [s_prov, s_model, s_url, s_pat, s_att], None)
        code_new.click(lambda: st.reset_token(), None, code)

        def first():
            return gr.Tabs(selected="jobs" if st.resumes() and st.evidence(True) else "material")
        demo.load(first, None, tabs, show_progress="hidden").then(material, None, mat_out, show_progress="hidden").then(lambda: jobs_view()[1:], None, jobs_out[1:], show_progress="hidden")
    demo.queue(default_concurrency_limit=4)
    return demo
