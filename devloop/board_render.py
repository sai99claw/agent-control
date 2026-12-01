#!/usr/bin/env python3
"""board_render : the board's HTML and SVG, built from board_data's plain values.

Each tab is one render_*_tab(cfg, snap, ...) function; render() puts the header, the four numbers,
the tab links and the asked tab into one page. Nothing here writes.
"""

import html
import os
import sys
import time
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import chain as chainmod  # noqa: E402
from core import dag as dagmod  # noqa: E402
from core import memory, osx, phase, release_pause  # noqa: E402
from core import pages as pagemod  # noqa: E402
from board_data import (USAGE_WINDOWS, account_usage, cooldown_text, cooldowns, countdown, row_until,
    BLOCKED_TEXT, BLOCKER_TEXT, CATEGORY_TEXT, FILTER_STATES, HOST_CHARTS,
    HOST_WINDOWS, JOB_DIED, MEMBER_TEXT, NOTE_ACTIONS, RELEASE_TEXT, STATE_TEXT, TABLE_MEASURES, TOKEN_MEASURES, UNKNOWN,
    WAIT_PATH_TEXT, _clip, _num_key, _number, act_draft, act_label, cache_written, card_actions, cell, clock, cost_rows,
    cost_value, dag_blocked, dag_blockers, dag_group_rows, dag_lanes, dag_last_regression, dag_layers, dag_node_live,
    dag_now_parts, dag_opening, dag_shown, dag_wait_marks, dag_waits, decide_default, detail_wanted, feedback_text,
    group_category, group_shown, group_state_text, host_buckets, host_files, host_runs, host_samples, host_text,
    host_value, job_names, job_state, jobs_dir, last_acts, live_clock, live_decision_rows, live_elapsed,
    live_hold_rows, live_idle_reason, live_pid, live_rows, live_tail, live_ticket_rows, measure_sum, median_text,
    metrics, minutes, money, row_day, run_count, seconds_text, subagent_tokens, ticket_category, ticket_complexity,
    ticket_dollars, ticket_filters, ticket_shown, ticket_tokens, timeline, token_days, tokens, waiting_cards)  # noqa: E402


# ---------------------------------------------------------------- page

def e(text):
    return html.escape("" if text is None else str(text))


TABS = (
    ("decide", "要你判", lambda cfg, snap, key, query, now: render_decide_tab(cfg, snap, key, query, now)),
    ("live", "進行中", lambda cfg, snap, key, query, now: render_live_tab(cfg, snap, key, query, now)),
    ("tickets", "票", lambda cfg, snap, key, query, now: render_tickets_tab(cfg, snap, key, query, now)),
    ("dag", "DAG", lambda cfg, snap, key, query, now: render_dag_tab(cfg, snap, query, now)),
    ("tokens", "Token", lambda cfg, snap, key, query, now: render_tokens_tab(cfg, snap, query, now)),
    ("host", "主機", lambda cfg, snap, key, query, now: render_host_tab(cfg, snap, query, now)),
)


def shown_tab(query, default="tickets"):
    """The name of the tab a query asks for; anything unknown is `default`."""
    wanted = (query or {}).get("tab")
    return wanted if wanted in [name for name, _, _ in TABS] else default


def render_nav(shown, waiting=0):
    """The tab links; 要你判 carries the number of cards when there is any."""
    links = []
    for name, label, _ in TABS:
        current = ' aria-current="page"' if name == shown else ""
        if name == "decide" and waiting:
            label = "%s (%d)" % (label, waiting)
        links.append('<a href="?tab=%s"%s>%s</a>' % (e(name), current, e(label)))
    return '<nav class="tabs">%s</nav>' % "".join(links)


def render_phase(cfg, snap):
    """One small label under the four numbers: the project phase in force (D-114)."""
    name = phase.current(cfg, snap)
    return '<p id="phase" class="why" data-phase="%s">專案階段:%s(%s)</p>' % (e(name), e(phase.LABELS[name]), e(name))


def render_release_pause(snap):
    """One line under the four numbers while releases are paused; empty otherwise."""
    mark = release_pause.paused(snap)
    if mark is None:
        return ""
    return ('<p id="release-paused" class="why">發版暫停中(pause %s,%s 起,由 %s,原因:%s):'
            '落地照常,發版記為暫緩;actl release resume 只發最新一次落地</p>'
            % (e(mark.get("id")), e(mark.get("at")),
               e("-" if mark.get("by") is None else mark["by"]),
               e("-" if mark.get("reason") is None else mark["reason"])))


def render_metrics(snap):
    m = metrics(snap)
    out = ['<section><h2>四個指標</h2><div class="cards">']
    for label, name, note in (("每張落地票的 token(中位,含快取讀)", "tokens", "越少越好"),
                              ("每張落地票的時間(中位)", "minutes", "派工到落地"),
                              ("一次就過", "first_pass", "第 1 輪就合進、沒改過票"),
                              ("每張票要你介入幾次", "asks", "決定頁與環境頁 ÷ 落地或卡住的票"),
                              ("等你處理的", "waiting", "未讀頁(created 除外)+ 卡住的票")):
        out.append('<div class="card"><div class="k">%s</div><div class="v">%s</div><div class="n">%s</div></div>'
                   % (e(label), e(m[name]), e(note)))
    out.append("</div></section>")
    return "\n".join(out)


def render(cfg, snap, key=None, query=None, now=None):
    """The page: header and the four numbers on every tab, then the tab `query` asks for (?tab=)."""
    now = time.time() if now is None else now
    wanted = detail_wanted(query)
    if wanted:
        shown, body = "tickets", render_detail(snap, wanted, now)
    else:
        shown = shown_tab(query, decide_default(snap, query, now))
        body = dict((name, fn) for name, _, fn in TABS)[shown](cfg, snap, key, query, now)
    waiting = len(waiting_cards(snap, now))
    title = "devloop · " + cfg.name
    doc_title = ("(%d) " % waiting if waiting else "") + title
    return "\n".join([PAGE_HEAD % {"title": e(title), "doc_title": e(doc_title), "now": e(clock(now))},
                      render_metrics(snap), render_phase(cfg, snap), render_release_pause(snap),
                      render_nav(shown, waiting),
                      '<div id="tab-%s" class="tab">' % e(shown), body, "</div>",
                      PAGE_SCRIPT + "</main></body></html>"])


# ---------------------------------------------------------------- tab: 要你判

DECIDE_STYLE = ("<style>section.wait{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--warn);"
                "border-radius:8px;padding:10px 12px}section.wait p.want{margin:0;font-weight:700}"
                "section.wait span.cat{color:var(--quiet);font-size:12px}section.wait p.last-act{margin:6px 0 0;font-size:12.5px}"
                "form.act{display:grid;gap:6px;margin-top:8px}section.wait p.question{margin:8px 0 0;font-weight:700}"
                ".option{display:grid;gap:4px;margin-top:6px;padding:6px 8px;border:1px solid var(--line);border-radius:8px}"
                ".option[data-recommended]{border-color:var(--accent)}.option p.consequence{margin:0;font-size:12.5px;"
                "color:var(--quiet)}section.wait p.recommendation{margin:6px 0 0;font-size:12.5px}</style>")


# ---------------------------------------------------------------- tab: 進行中

LIVE_STYLE = ("<style>#tab-live table.live td{vertical-align:top}#tab-live td.detail pre{max-height:20em;overflow:auto;"
              "font-size:12px;margin:4px 0 0}#tab-live tr[data-state=ended]{color:var(--quiet)}"
              "#tab-live a.refresh{float:right;font-size:13px}</style>")


def render_live_row(row, now, slots_text):
    attrs = [("data-kind", row["kind"]), ("data-state", row["state"])]
    if not row.get("bare"):
        attrs += [("data-pid", live_pid(row["rec"])), ("data-started", row["started"])]
    attrs += sorted(row["attrs"].items())
    if slots_text is not None:
        attrs.append(("data-slots", slots_text))
    started = row["started"]
    detail = []
    if row["run_dir"]:
        detail.append('<code class="run-dir">%s</code>' % e(row["run_dir"]))
    if row.get("link"):
        detail.append('<a href="?tab=decide">去判</a>')
    left = countdown(row_until(row), now) if row["state"] == "quota" else None
    if left:
        attrs.append(("data-left", left))
        detail.insert(0, '<span class="left">到 %s</span>' % e(left))
    if row["tail"]:
        detail.append("<details><summary>log</summary><pre>%s</pre></details>" % e(live_tail(row["log"])))
    cells = [("what", e(row["what"])), ("state", e(row["text"])), ("model", e(row["model"])),
             ("start", e(live_clock(started)) if started is not None else ""),
             ("elapsed", e(live_elapsed(now - started)) if started is not None else ""),
             ("detail", "".join(detail))]
    if slots_text is not None:
        cells.append(("slots", e("名額 " + slots_text)))
    return "<tr %s>%s</tr>" % (" ".join('%s="%s"' % (k, e("" if v is None else v)) for k, v in attrs),
                               "".join('<td class="%s">%s</td>' % c for c in cells))


def render_live_tab(cfg, snap, key, query, now):
    """One row per running opener, agent, agent-less issuer, regression, fixer and release (and per
    record whose process ended without handing in), oldest first. Writes and creates nothing."""
    from core import host as hostmod
    rows = live_rows(cfg, snap, now)
    ended = [r for r in rows if r["state"] == "ended"]
    holds = live_hold_rows(cfg)
    rows = holds + [r for r in rows if r["state"] != "ended"] + live_ticket_rows(snap) + live_decision_rows(snap, now) + ended
    used = hostmod.slots_in_use(cfg)
    slots_text = None if used is None else "%d/%d" % (used, cfg.machine_slots)
    out = [LIVE_STYLE, '<section><a class="refresh" href="?tab=live">重新整理</a><h2>進行中</h2>']
    from core import inflight
    if not holds and not any(inflight.status(rec) == "running" for _, rec in inflight.records(cfg)):
        reason, sentence = live_idle_reason(cfg, snap, now)
        out.append('<p class="why" data-why="%s">%s</p>' % (e(reason), e(sentence)))
    if not rows:
        out.append('<p class="quiet">沒有在跑的。</p>')
    out.append('<div class="scroll"><table class="live">')
    out.extend(render_live_row(r, now, slots_text) for r in rows)
    out.append("</table></div></section>")
    if key:
        # the page / opens when nothing waits, so it keeps the request form and the web jobs (#46, #47)
        out.append(REQUEST_FORM)
        out.append(render_jobs(cfg))
    return "\n".join(out)


def render_act_form(c, actions):
    """One card's form: POST act with its subject and page, a text box kept as a draft, and its buttons."""
    if not actions:
        return ""
    buttons = " ".join('<button name="action" value="%s">%s</button>' % (e(a), e(act_label(c, a))) for a in actions)
    return ('<form method="post" action="act" class="act">'
            '<input type="hidden" name="subject" value="%s"><input type="hidden" name="page" value="%s">'
            '<textarea name="text" maxlength="8000" rows="2" data-draft="%s" '
            'placeholder="你的話(照我的話改時必填;重驗時當作備註)"></textarea><div>%s</div></form>'
            % (e(c["subject"]), e(c["page"]), e(act_draft(c["subject"], c["page"])), buttons))


def render_options(c, may_submit):
    """A page card's question, one element per option (the recommended first, marked 建議) and the
    recommendation; '' when the card has no options. A viewer who may submit gets one form per option
    (POST act with option=<1-based index>, the note in an editable box kept as a draft); a read-only
    viewer gets the same text in div.option without a form."""
    if not c.get("options"):
        return ""
    out = ['<p class="question">%s</p>' % e(c["question"])]
    for i, o in enumerate(c["options"], 1):
        action = o["action"]
        attrs = 'class="option" data-action="%s"%s' % (e(action), ' data-recommended="1"' if i == 1 else "")
        label = act_label(c, action) + ("(建議)" if i == 1 else "")
        consequence = '<p class="consequence">%s</p>' % e(o["consequence"])
        if action == "approve":
            out.append('<div %s><span class="label">%s</span>%s<p class="cli">%s</p></div>'
                       % (attrs, e(label), consequence, e(pagemod.command("approve", c["subject"], c["page"], o.get("note") or ""))))
            continue
        if not may_submit:
            out.append('<div %s><span class="label">%s</span>%s</div>' % (attrs, e(label), consequence))
            continue
        box = ""
        if action in NOTE_ACTIONS:
            box = ('<textarea name="text" maxlength="8000" rows="2" data-draft="%s">%s</textarea>'
                   % (e(act_draft(c["subject"], c["page"]) + "-o%d" % i), e(o.get("note") or "")))
        out.append('<form method="post" action="act" %s>'
                   '<input type="hidden" name="subject" value="%s"><input type="hidden" name="page" value="%s">'
                   '<input type="hidden" name="action" value="%s"><input type="hidden" name="option" value="%d">'
                   '%s<button>%s</button>%s</form>'
                   % (attrs, e(c["subject"]), e(c["page"]), e(action), i, box, e(label), consequence))
    out.append('<p class="recommendation">%s</p>' % e(c["recommendation"]))
    return "".join(out)


def render_card(c, actions=(), last=None, may_submit=False):
    parts = ['<section class="wait" data-kind="%s" data-subject="%s" data-page="%s">'
             % (e(c["kind"]), e(c["subject"]), e(c["page"])),
             '<p class="want">%s</p>' % e(c["want"])]
    if c["cat"]:
        parts.append('<span class="cat">%s</span>' % e(c["cat"]))
    if c["feedback"]:
        parts.append('<pre class="feedback">%s</pre>' % e(c["feedback"]))
    if c["text"] is not None:
        parts.append('<pre class="page-text">%s</pre>' % e(c["text"]))
        parts.append(render_options(c, may_submit))
    if c["timeline"]:
        parts.append('<a class="timeline" href="%s">時間軸</a>' % e(c["timeline"]))
    if last:
        parts.append('<p class="last-act">%s</p>' % e(last))
    parts.append(render_act_form(c, actions))
    parts.append("</section>")
    return "".join(parts)


def render_decide_tab(cfg, snap, key, query, now):
    """`key` true means the viewer may submit (as for the request form): each card then gets its buttons."""
    cards = waiting_cards(snap, now)
    out = [DECIDE_STYLE, "<section><h2>要你判</h2>"]
    if not cards:
        out.append('<p class="quiet">沒有要你判的事。</p>')
    last = last_acts(cfg) if cards else {}
    out.extend(render_card(c, card_actions(snap, c) if key else (), last.get(str(c["subject"])), bool(key))
               for c in cards)
    out.append("</section>")
    return "\n".join(out)


FILTER_STYLE = ("<style>form.filters{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center}"
                "form.filters label{display:flex;gap:6px;align-items:center}"
                "form.filters select,form.filters input[type=search]{font:inherit;padding:4px 8px;"
                "border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)}"
                "</style>")


def render_filters(snap, f):
    """The filter form; its controls show the filters f."""
    def select(name, label, options):
        out = ['<label>%s <select name="%s">' % (e(label), e(name))]
        for value, text in options:
            chosen = " selected" if f[name] == value else ""
            out.append('<option value="%s"%s>%s</option>' % (e(value), chosen, e(text)))
        out.append("</select></label>")
        return "".join(out)

    groups = chainmod.sequence(snap)
    parts = ['<form method="get" class="filters"><input type="hidden" name="tab" value="tickets">',
             select("state", "狀態", [("", "全部")] + [(s, STATE_TEXT.get(s, s)) for s in FILTER_STATES]),
             select("group", "整合分支", [("", "全部")] + [(g, g) for g in groups] + [("none", "未分組")]),
             select("cat", "原因", [("", "全部")] + list(CATEGORY_TEXT.items())),
             '<label>找 <input type="search" name="q" value="%s" placeholder="標題或 #票號"></label>' % e(f["q"]),
             '<label><input type="checkbox" name="done" value="1"%s> 顯示已落地與已取消</label>'
             % (" checked" if f["done"] else ""),
             "<noscript><button>套用</button></noscript></form>"]
    return "".join(parts)


REQUEST_FORM = ("<section><h2>交代新的事</h2><form method='post' action='request' class='ask'>"
                "<textarea name='text' data-draft='request' rows='5' maxlength='8000' required "
                "placeholder='像跟主線說話一樣寫:要做什麼、為什麼'></textarea>"
                "<div><button>交給開題者</button> <span class='quiet'>跟在主線下 ticket_creator.py "
                "一樣;網頁來的文字會先做注入檢查。</span></div></form></section>")


def render_tickets_tab(cfg, snap, key, query, now):
    out = [FILTER_STYLE]
    f = ticket_filters(query)
    if key:
        out.append(REQUEST_FORM)

    order = [i for i in dagmod.topo(snap.dag) + sorted(set(snap.tickets) - set(snap.dag)) if i in snap.tickets]
    order = [i for i in order if ticket_shown(snap.tickets[i], f)]
    out.append('<section><h2>票</h2>%s<p class="quiet">顯示 %d / 共 %d 張票</p>' % (
        render_filters(snap, f), len(order), len(snap.tickets)))
    out.append('<div class="scroll"><table><tr><th>票</th><th>狀態</th><th>輪</th>'
               '<th>整合分支</th><th>相依</th><th>驗證者</th><th>覆核</th><th>token</th>'
               '<th>快取讀</th><th>快取寫</th><th>分鐘</th><th>估 token</th><th>說明</th><th>標題</th></tr>')
    for ident in order:
        t = snap.tickets[ident]
        fresh, cached = tokens(t)
        state = t.get("state")
        note = ""
        if state == "stuck":
            note = (t.get("stuck") or {}).get("text") or ""
            note = note[:120]
        elif state == "running" and (t.get("waiting") or {}).get("reason") == "quota":
            until = t["waiting"].get("until")
            note = "%s,等到 %s 再跑" % (CATEGORY_TEXT["quota"], countdown(until, now) or until or "?")
        elif state == "running":
            run = t.get("run") or {}
            note = "issuer 跑了 %d 分" % (osx.age(run.get("started")) / 60) if run.get("started") else "剛派出"
        elif t.get("feedback"):
            note = "上一輪:" + t["feedback"][-1][:120]
        category = ticket_category(t)
        if category:
            note = "%s:%s" % (CATEGORY_TEXT[category], note)
        written = cache_written(t)
        complex_ = t.get("complexity") == "complex" or (t.get("complexity") is None and t.get("needs_review"))
        out.append("<tr class='s-%s'><td>#%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                   "<td>%s</td><td>%s</td>"
                   "<td class='num'>%s</td><td class='num'>%s</td><td class='num'>%s</td><td class='num'>%s</td>"
                   "<td class='num'>%s</td><td>%s</td><td>%s</td></tr>" % (
                       e(state), e(ident), e(STATE_TEXT.get(state, state)), e(t.get("round", 0)),
                       e(t.get("target") or ""), e(" ".join("#" + d for d in dagmod.deps(snap.dag, ident))),
                       e("有" if t.get("needs_verifier", True) else "無"), e("有" if complex_ else "無"),
                       e(UNKNOWN if fresh is None else format(fresh, ",")),
                       e(UNKNOWN if cached is None else format(cached, ",")),
                       e(UNKNOWN if written is None else format(written, ",")),
                       e(minutes(t) if minutes(t) is not None else ""),
                       e(format(t["token_estimate"], ",") if isinstance(t.get("token_estimate"), int) else UNKNOWN),
                       e(note), '<a href="?ticket=%s">%s</a>' % (quote(str(ident)), e(t.get("title")))))
    out.append("</table></div></section>")

    out.append('<section><h2>整合分支(一條 = 一個 PR)</h2><div class="scroll"><table><tr><th>組</th><th>狀態</th><th>原因</th>'
               '<th>分支</th><th>票</th><th>修補輪</th><th>最後一次 regression</th><th>發版</th></tr>')
    for g in [snap.groups[gid] for gid in reversed(chainmod.sequence(snap))]:
        if not group_shown(snap, g, f):
            continue
        out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class='num'>%s</td><td>%s</td><td>%s</td></tr>" % (
            e(g["id"]), e(group_state_text(g, now)), e(CATEGORY_TEXT.get(group_category(snap, g), "")),
            '<a href="?group=%s">%s</a>' % (quote(str(g["id"])), e(g.get("branch") or g["id"])),
            e(" ".join("#" + i for i in g.get("members") or [])), e(g.get("fix_round", 0)),
            e((g.get("last_regression") or "")[:160]), e(RELEASE_TEXT.get(g.get("release"), ""))))
    out.append("</table></div></section>")

    pages = [(k, v) for k, v in sorted(snap.inbox.items(), reverse=True) if not v.get("acked")]
    out.append('<section><h2>等你處理(收件匣未讀)</h2>')
    if not pages:
        out.append("<p class='quiet'>沒有。</p>")
    for name, p in pages:
        out.append("<div class='page k-%s'><div class='ph'>%s · %s · %s</div><pre>%s</pre>" % (
            e(p.get("kind")), e(p.get("kind")), e(p.get("ref")), e(p.get("at")), e(p.get("text"))))
        out.append("</div>")
    out.append("<p class='quiet'>要你決定的事在「要你判」分頁。收下:<code>python3 devloop/tickets.py ack &lt;頁名&gt;</code></p>"
               "</section>")
    if key:
        out.append(render_jobs(cfg))

    out.append('<section><h2>記憶</h2><div class="scroll"><table><tr><th>檔</th><th>字元</th><th>暫存區</th>'
               '<th>上次整理</th></tr>')
    last = (snap.memory_state or {}).get("last") or {}
    for path in sorted(memory.files(cfg)):
        layer = path.split("/")[1] if path.count("/") == 2 else "project"
        name = os.path.basename(path)[:-3] if layer != "project" else "project"
        text = memory.read(cfg, path) or ""
        out.append("<tr><td>%s</td><td class='num'>%s</td><td class='num'>%s</td><td>%s</td></tr>" % (
            e(path), e(len(text)), e(len(memory.pending(snap, layer, name))), e(last.get(path) or "")))
    out.append("</table></div></section>")
    return "\n".join(out)


def stub_tab(heading):
    return "<section><h2>%s</h2><p class='quiet'>還沒有內容。</p></section>" % e(heading)


# ---------------------------------------------------------------- detail views

DETAIL_STYLE = ("<style>section.detail dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 12px}"
                "section.detail dt{color:var(--quiet)}section.detail dd{margin:0}"
                "ol.timeline{padding-left:20px}ol.timeline li{margin:2px 0}"
                "ol.timeline li[data-kind=run]{color:var(--quiet)}"
                "table.cost td.n{text-align:right;font-variant-numeric:tabular-nums}</style>")
EVENT_FIELDS = ("round", "reason", "target", "group", "note", "source")
COST_COLUMNS = (("role", "角色"), ("model", "模型"), ("effort", "強度"), ("round", "輪"), ("seconds", "秒"),
                ("outcome", "結果"), ("input_tokens", "input"), ("output_tokens", "output"),
                ("cache_read_tokens", "快取讀"), ("cache_write_tokens", "快取寫"), ("subagent", "子代理"), ("usd", "美元"), ("at", "時間"))


def render_timeline(history, rows, t=None):
    out = ['<ol class="timeline">']
    for kind, at, item in timeline(history, rows):
        if kind == "event":
            parts = ["<b>%s</b>" % e(item.get("event"))]
            parts += ["%s=%s" % (e(k), e(item[k])) for k in EVENT_FIELDS if item.get(k) not in (None, "")]
            if item.get("event") == "feedback" and item.get("round") is not None:
                text = feedback_text(t, item["round"])
                if text:
                    parts.append("<q>%s</q>" % e(text))
        else:
            parts = ["<b>%s</b>" % e(item.get("role") or UNKNOWN), e(item.get("model") or UNKNOWN),
                     e(seconds_text(item.get("seconds"))), e(item.get("outcome") or UNKNOWN)]
        out.append('<li data-kind="%s" data-at="%s"><time>%s</time> %s</li>' % (
            e(kind), e(at or ""), e(at or UNKNOWN), " · ".join(parts)))
    out.append("</ol>")
    return "".join(out)


def render_cost_table(rows):
    from core import agents
    rows = [r for r in rows or [] if isinstance(r, dict)]
    out = ['<div class="scroll"><table class="cost"><tr>%s</tr>' % "".join(
        "<th>%s</th>" % e(label) for _, label in COST_COLUMNS)]
    for row in rows:
        out.append("<tr>%s</tr>" % "".join('<td class="n">%s</td>' % e(cost_value(row, k)) for k, _ in COST_COLUMNS))
    sums = agents.total(rows)
    known = [v for v in (subagent_tokens(r) for r in rows) if v is not None]
    if known:
        sums["subagent"] = sum(known)
    cells = []
    for k, _ in COST_COLUMNS:
        if k == "role":
            cells.append("<td>合計</td>")
        elif k == "subagent":
            cells.append('<td class="n">%s</td>' % e(format(sums[k], ",") if k in sums else UNKNOWN))
        elif k in sums:
            cells.append('<td class="n">%s</td>' % e(cost_value(sums, k)))
        elif k == "outcome":
            cells.append("<td>%s</td>" % e("%d 次" % sums["runs"]))
        else:
            cells.append("<td></td>")
    out.append('<tr class="total">%s</tr></table></div>' % "".join(cells))
    return "".join(out)


def _dl(pairs):
    return "<dl>%s</dl>" % "".join("<dt>%s</dt><dd>%s</dd>" % (e(k), v) for k, v in pairs)


def render_ticket_detail(snap, ident):
    t = snap.tickets.get(ident)
    if not isinstance(t, dict):
        return "<section><p>%s</p></section>" % e("沒有 #%s 這張票" % ident)
    state = t.get("state")
    category = ticket_category(t)
    acceptance = "".join("<li>%s</li>" % e(a) for a in t.get("acceptance") or [])
    pairs = [("狀態", e(STATE_TEXT.get(state, state)))]
    if category:
        pairs.append(("原因", e(CATEGORY_TEXT.get(category, category))))
    group = t.get("group")
    pairs += [("整合分支", '<a href="?group=%s">%s</a>' % (quote(str(group)), e(group)) if group else ""),
              ("輪", e(t.get("round", 0))), ("目標", e(t.get("objective"))),
              ("驗收", "<ol>%s</ol>" % acceptance)]
    return "".join(['<section class="detail" data-ticket="%s"><h2>#%s %s</h2>' % (e(ident), e(ident), e(t.get("title"))),
                    _dl(pairs), "<h3>時間線</h3>", render_timeline(t.get("history"), t.get("cost"), t),
                    "<h3>花費</h3>", render_cost_table(t.get("cost")), "</section>"])


def render_group_detail(snap, gid, now=None):
    g = snap.groups.get(gid)
    if not isinstance(g, dict):
        return "<section><p>%s</p></section>" % e("沒有 %s 這個整合分支" % gid)
    members = []
    for i in g.get("members") or []:
        t = snap.tickets.get(str(i)) or {}
        state = t.get("state")
        members.append('<li><a href="?ticket=%s">#%s</a> %s</li>' % (
            quote(str(i)), e(i), e(STATE_TEXT.get(state, state) if state else UNKNOWN)))
    notes = "".join("<li>%s</li>" % e(n.get("text") if isinstance(n, dict) else n) for n in g.get("notes") or [])
    pairs = [("狀態", e(group_state_text(g, now))),
             ("原因", e(CATEGORY_TEXT.get(group_category(snap, g), ""))),
             ("分支", e(g.get("branch"))), ("修補輪", e(g.get("fix_round", 0))),
             ("最後一次 regression", e(g.get("last_regression") or "")),
             ("發版", e(RELEASE_TEXT.get(g.get("release"), g.get("release") or ""))),
             ("票", "<ul>%s</ul>" % "".join(members))]
    if notes:
        pairs.append(("備註", "<ul>%s</ul>" % notes))
    return "".join(['<section class="detail" data-group="%s"><h2>%s</h2>' % (e(gid), e(gid)), _dl(pairs),
                    "<h3>時間線</h3>", render_timeline(g.get("history"), g.get("cost")),
                    "<h3>花費</h3>", render_cost_table(g.get("cost")), "</section>"])


def render_detail(snap, wanted, now=None):
    kind, ident = wanted
    body = render_ticket_detail(snap, ident) if kind == "ticket" else render_group_detail(snap, ident, now)
    return "\n".join([DETAIL_STYLE, '<p><a href="?tab=tickets">← 所有票</a></p>', body])


# ---------------------------------------------------------------- tab: DAG

DAG_NODE_W, DAG_NODE_H, DAG_COL_W, DAG_ROW_H = 260, 38, 310, 50
DAG_LIVE_H, DAG_NODE_GAP = 15, 12
DAG_LANE_HEAD, DAG_LANE_GAP, DAG_PAD = 26, 12, 12
DAG_OPEN_H = 22
DAG_STYLE = """<style>
#tab-dag{--s-ready:#5c6670;--s-running:#1f6f8b;--s-merged:#3d7a46;--s-landed:#2f5d3a;--s-stuck:#a23b2a;--s-cancelled:#8b8f94;--chain:#c0392b;--wait:#c27c0e}
@media (prefers-color-scheme:dark){#tab-dag{--s-ready:#98a4ad;--s-running:#6fb7d0;--s-merged:#7fc28a;--s-landed:#5f9e6c;--s-stuck:#e08a7a;--s-cancelled:#6c7378;--chain:#ff7a6b;--wait:#f2b84b}}
#tab-dag a.refresh{float:right;font-size:13px}
#tab-dag .dagbox{padding:8px}#tab-dag svg{display:block}
#tab-dag .lane rect.band{fill:var(--bg);stroke:var(--line)}#tab-dag .lane text.lh{fill:var(--quiet);font-size:12px}
#tab-dag .opening rect.band{fill:var(--bg);stroke:var(--wait)}#tab-dag .opening text.lh{fill:var(--quiet);font-size:12px}
#tab-dag .open-item rect{fill:var(--card);stroke:var(--wait)}#tab-dag .open-item text{fill:var(--ink);font-size:12px}
#tab-dag .node rect{fill:var(--card);stroke:var(--sc,var(--line));stroke-width:1.5}#tab-dag .node text{fill:var(--ink);font-size:12px}
#tab-dag .node text.st{fill:var(--sc,var(--quiet));font-size:11px}
#tab-dag .node text.live{fill:var(--ink);font-size:11px}
#tab-dag .node text.wait{fill:var(--wait);font-size:11px}
#tab-dag .s-ready{--sc:var(--s-ready)}#tab-dag .s-running{--sc:var(--s-running)}#tab-dag .s-merged{--sc:var(--s-merged)}
#tab-dag .s-landed{--sc:var(--s-landed)}#tab-dag .s-stuck{--sc:var(--s-stuck)}#tab-dag .s-cancelled{--sc:var(--s-cancelled)}
#tab-dag .node.blocked rect{stroke:var(--chain);stroke-dasharray:5 3;stroke-width:2}
#tab-dag .node.blocker rect{stroke:var(--chain);stroke-width:3.5}
#tab-dag path.edge{fill:none;stroke:var(--quiet);stroke-width:1.3}#tab-dag path.edge.wait{stroke:var(--wait);stroke-width:2.5}
#tab-dag path.edge.chain{stroke:var(--chain);stroke-width:3}
#tab-dag path.lanewait{fill:none;stroke:var(--wait);stroke-width:2;stroke-dasharray:6 3}#tab-dag path.lanewait.chain{stroke:var(--chain)}
#tab-dag .legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12.5px;align-items:center}
#tab-dag .legend span{display:inline-flex;gap:6px;align-items:center}
#tab-dag .legend i{display:inline-block;width:14px;height:10px;border-radius:3px;border:2px solid var(--sc,var(--line));background:var(--card)}
#tab-dag .legend i.blocked{border:2px dashed var(--chain)}#tab-dag .legend i.blocker{border:3px solid var(--chain)}
#tab-dag .legend i.wait{border:2px solid var(--wait)}
</style>"""


def dag_lane_title(cfg, g, gid, label, rows, now, snap):
    """(markup inside the lane's <text class="lh">, extra attributes of the lane <g>); a group in
    the chain gets its place (and the group it waits for, if any) as the last parts."""
    if g is None or cfg is None or rows is None:
        return e(gid + " · " + label if gid else label), ""
    parts, attrs = [e(gid), e(group_state_text(g, now))], []
    mine = dag_group_rows(gid, rows)
    for row in mine:
        parts.extend(e(x) for x in dag_now_parts(row))
        if row["started"] is not None:
            parts.append(e(time.strftime("%H:%M", time.localtime(row["started"])) + " 起"))
            if now is not None:
                parts.append(e(live_elapsed(now - row["started"])))
    if mine:
        attrs.append(' data-now="%s"' % e(mine[0]["kind"]))
    last, red = dag_last_regression(g.get("last_regression"))
    if last:
        parts.append('<a href="?group=%s">%s</a>' % (e(quote(gid)), e(last)))
    if red is not None:
        attrs.append(' data-red="%s"' % e(red))
    members = "%d" % len(g.get("members") or [])
    parts.append(e(members + " 張"))
    attrs.insert(0, ' data-members="%s"' % e(members))
    chain_order = chainmod.order(snap)
    if gid in chain_order:
        place = "%d" % (chain_order.index(gid) + 1)
        parts.append(e("鏈上第 %s 個" % place))
        attrs.append(' data-place="%s"' % e(place))
        earlier = chainmod.waits_for(snap, gid)
        if earlier is not None:
            parts.append(e("等 %s 落地" % earlier))
            attrs.append(' data-waits="%s"' % e(earlier))
    return " · ".join(parts), "".join(attrs)


def dag_svg(snap, shown, layers, blocked, blockers, cfg=None, live=None, now=None):
    """The <svg id="dag">: lanes as bands top to bottom, layers as columns left to right."""
    lanes = dag_lanes(snap, shown)
    cells = {}
    for ident in shown:
        cells.setdefault(((snap.tickets[ident].get("group") or ""), layers[ident]), []).append(ident)
    for v in cells.values():
        v.sort(key=_num_key)
    ncols = 1 + max(layers.values())
    width = DAG_PAD * 2 + 90 + ncols * DAG_COL_W
    pos, lane_out, y = {}, [], DAG_PAD
    opening = dag_opening(snap, live, now)
    if opening:
        oh = DAG_LANE_HEAD + len(opening) * (DAG_OPEN_H + 4)
        part = ['<g class="opening" data-lane="待開">',
                '<rect class="band" x="%d" y="%d" width="%d" height="%d" rx="8"/>'
                % (DAG_PAD, y, width - 2 * DAG_PAD, oh),
                '<text class="lh" x="%d" y="%d">待開</text>' % (DAG_PAD + 8, y + 17)]
        iy = y + DAG_LANE_HEAD
        for attrs, text, href in opening:
            box = ('<g class="open-item"%s><rect x="%d" y="%d" width="%d" height="%d" rx="5"/>'
                   '<text x="%d" y="%d">%s</text></g>' % (
                       "".join(' %s="%s"' % (a, e(v)) for a, v in attrs.items()),
                       DAG_PAD + 8, iy, width - 2 * DAG_PAD - 16, DAG_OPEN_H, DAG_PAD + 16, iy + 15, e(text)))
            part.append('<a href="%s">%s</a>' % (e(href), box) if href else box)
            iy += DAG_OPEN_H + 4
        part.append("</g>")
        lane_out.append("\n".join(part))
        y += oh + DAG_LANE_GAP
    lines = dict((i, dag_node_live(i, live, cfg, now)) for i in shown)
    waits = dag_waits(cfg, snap, shown, live) if cfg is not None else {}
    for ident, (kind, text, on, _) in waits.items():
        attrs = {"data-wait": kind}
        if kind == "deps":
            attrs["data-wait-on"] = " ".join(on)
        lines[ident] = lines[ident] + [(text, attrs)]
    wait_edges, lane_lines = dag_wait_marks(snap, shown, waits)
    lane_y = {}
    node_h = dict((i, DAG_NODE_H + DAG_LIVE_H * len(lines[i])) for i in shown)
    for gid, label in lanes:
        height = DAG_LANE_HEAD + max(
            sum(node_h[i] + DAG_NODE_GAP for i in v)
            for (g, _), v in cells.items() if g == gid)
        title, lane_attrs = dag_lane_title(cfg, snap.groups.get(gid), gid, label, live, now, snap)
        lane_y[gid] = y
        part = ['<g class="lane" data-group="%s"%s>' % (e(gid), lane_attrs),
                '<rect class="band" x="%d" y="%d" width="%d" height="%d" rx="8"/>'
                % (DAG_PAD, y, width - 2 * DAG_PAD, height),
                '<text class="lh" x="%d" y="%d">%s</text>' % (DAG_PAD + 8, y + 17, title)]
        for (g, col), idents in sorted(cells.items(), key=lambda kv: kv[0][1]):
            if g != gid:
                continue
            cur = y + DAG_LANE_HEAD
            for ident in idents:
                t = snap.tickets[ident]
                x = DAG_PAD + 90 + col * DAG_COL_W
                ny = cur
                cur += node_h[ident] + DAG_NODE_GAP
                pos[ident] = (x, ny)
                state = str(t.get("state") or "")
                cls = ["node", "s-" + state]
                extra = ""
                if ident in blocked:
                    cls.append("blocked")
                    extra = ' data-blocked-by="%s"' % e(" ".join(blocked[ident]))
                if ident in blockers:
                    cls.append("blocker")
                state_text = STATE_TEXT.get(state, state)
                if ident in waits:
                    kind, _, on, member = waits[ident]
                    extra += ' data-wait="%s"' % e(kind)
                    if kind == "deps":
                        extra += ' data-wait-on="%s"' % e(" ".join(on))
                    if member:
                        extra += ' data-member="%s"' % e(member)
                        state_text = MEMBER_TEXT
                nlive = len(lines[ident]) - (1 if ident in waits else 0)
                live_text = "".join(
                    '<text class="%s" x="%d" y="%d"%s>%s</text>' % (
                        "live" if k < nlive else "wait", x + 8, ny + 31 + DAG_LIVE_H * (k + 1),
                        "".join(' %s="%s"' % (a, e(v)) for a, v in attrs.items()), e(text))
                    for k, (text, attrs) in enumerate(lines[ident]))
                part.append('<a href="?ticket=%s"><g class="%s" data-id="%s" data-state="%s" data-group="%s" '
                            'data-layer="%d"%s><title>#%s %s</title>'
                            '<rect x="%d" y="%d" width="%d" height="%d" rx="6"/>'
                            '<text x="%d" y="%d">#%s %s</text><text class="st" x="%d" y="%d">%s</text>%s</g></a>' % (
                                e(ident), e(" ".join(cls)), e(ident), e(state), e(t.get("group") or ""),
                                layers[ident], extra, e(ident), e(t.get("title")),
                                x, ny, DAG_NODE_W, node_h[ident],
                                x + 8, ny + 16, e(ident), e(_clip(t.get("title"), 12)),
                                x + 8, ny + 31, e(state_text), live_text))
        part.append("</g>")
        lane_out.append("\n".join(part))
        y += height + DAG_LANE_GAP
    edges = []
    for a in sorted(shown, key=_num_key):
        for b in dagmod.deps(snap.dag, a):
            if b not in shown:
                continue
            chain = a in blocked and (b in blocked or b in blockers)
            (bx, by), (ax, ay) = pos[b], pos[a]
            x1, y1, x2, y2 = bx + DAG_NODE_W, by + DAG_NODE_H / 2, ax, ay + DAG_NODE_H / 2
            mid = (x1 + x2) / 2
            edges.append('<path class="edge%s%s" data-from="%s" data-to="%s" d="M%g %g C%g %g %g %g %g %g"/>' % (
                " wait" if (b, a) in wait_edges else "", " chain" if chain else "",
                e(b), e(a), x1, y1, mid, y1, mid, y2, x2, y2))
    for gid, a, stuck in lane_lines:
        if gid not in lane_y or a not in pos:
            continue
        (ax, ay), x1, y1 = pos[a], DAG_PAD + 8, lane_y[gid] + DAG_LANE_HEAD - 4
        x2, y2 = ax, ay + DAG_NODE_H / 2
        mid = (x1 + x2) / 2
        edges.append('<path class="lanewait%s" data-from="lane:%s" data-to="%s" d="M%g %g C%g %g %g %g %g %g"/>' % (
            " chain" if stuck else "", e(gid), e(a), x1, y1, mid, y1, mid, y2, x2, y2))
    height = y - DAG_LANE_GAP + DAG_PAD
    return ('<svg id="dag" xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
            'role="img" aria-label="票的相依圖">\n%s\n<g class="edges">%s</g>\n</svg>'
            % (width, height, width, height, "\n".join(lane_out), "".join(edges)))


def render_dag_legend():
    items = ['<span class="s-%s"><i></i>%s</span>' % (e(s), e(text)) for s, text in STATE_TEXT.items()]
    items.append('<span><i class="blocked"></i>%s</span>' % e(BLOCKED_TEXT))
    items.append('<span><i class="blocker"></i>%s</span>' % e(BLOCKER_TEXT))
    items.append('<span><i class="wait"></i>%s</span>' % e(WAIT_PATH_TEXT))
    return '<div class="legend">%s</div>' % "".join(items)


def render_dag_tab(cfg, snap, query, now):
    done = (query or {}).get("done") == "1"
    blockers = dag_blockers(snap)
    blocked = dag_blocked(snap, blockers)
    shown = dag_shown(snap, blocked, done)
    toggle = ('<a href="?tab=dag">收起已落地與已取消</a>' if done
              else '<a href="%s">顯示已落地與已取消</a>' % e("?tab=dag&done=1"))
    refresh = '<a class="refresh" href="%s">重新整理</a>' % e("?tab=dag&done=1" if done else "?tab=dag")
    out = [DAG_STYLE, '<section><h2>DAG</h2>%s<p class="quiet">一欄 = 一層相依,一條帶 = 一個整合分支;紅線是卡住的鏈。 %s</p>'
           % (refresh, toggle), render_dag_legend()]
    if not shown:
        out.append("<p class='quiet'>沒有要顯示的票</p></section>")
        return "\n".join(out)
    layers = dag_layers(snap, shown)
    out.append('<div class="scroll dagbox">%s</div></section>' % dag_svg(
        snap, shown, layers, blocked, blockers, cfg, [r for r in live_rows(cfg, snap, now) if r["state"] != "ended"], now))
    return "\n".join(out)


TOKEN_STYLE = """<style>
#tab-tokens td.n{text-align:right;font-variant-numeric:tabular-nums}
#tab-tokens .charts{display:flex;flex-wrap:wrap;gap:12px}
#tab-tokens figure{margin:0}#tab-tokens figcaption{font-size:12px;color:var(--quiet)}
#tab-tokens svg.chart{display:block;background:var(--card);border:1px solid var(--line);border-radius:4px}
#tab-tokens rect.bar{fill:var(--ink);opacity:.7}
</style>"""


def _measure_cells(rows):
    return "".join('<td class="n">%s</td>' % e(cell(rows, m)) for m, _ in TABLE_MEASURES)


def _measure_heads():
    return "".join("<th>%s</th>" % e(label) for _, label in TABLE_MEASURES)


def token_chart(measure, label, days, by_day):
    """One bar per day; data-value is the day's sum, '' when the day's cell is 未知 or '—'."""
    sums = [measure_sum(by_day[d], measure)[0] for d in days]
    top = max([v for v in sums if v] or [1])
    w, h, bw = 4 + 10 * len(days), 84, 8
    bars = []
    for i, (day, v) in enumerate(zip(days, sums)):
        value = "" if v is None else ("%.2f" % v if measure == "usd" else str(v))
        height = 0 if not v else max(1, round(80.0 * v / top))
        bars.append('<rect class="bar" data-day="%s" data-value="%s" x="%d" y="%d" width="%d" height="%d">'
                    '<title>%s %s</title></rect>' % (e(day), e(value), 2 + 10 * i, 82 - height, bw, height,
                                                     e(day), e(value or UNKNOWN)))
    return ('<figure><figcaption>%s</figcaption><svg class="chart" data-measure="%s" width="%d" height="%d" '
            'viewBox="0 0 %d %d">%s</svg></figure>' % (e(label), e(measure), w, h, w, h, "".join(bars)))


def render_split(heading, rows, key):
    groups = {}
    for row in rows:
        groups.setdefault(row.get(key) or UNKNOWN, []).append(row)
    out = ['<section><h2>%s</h2><div class="scroll"><table><tr><th>%s</th><th>次數</th>%s</tr>'
           % (e(heading), e("角色" if key == "role" else "模型"), _measure_heads())]
    for name in sorted(groups, key=str):
        out.append('<tr><td>%s</td><td class="n">%d</td>%s</tr>' % (e(name), run_count(groups[name]),
                                                                   _measure_cells(groups[name])))
    out.append("</table></div></section>")
    return "".join(out)


def render_accounts(usage, now):
    """The Token tab's per-account section: runs and tokens of each account (or command, as the cost rows
    name it) over each USAGE_WINDOWS window, and what its cooldown records wait for."""
    heads = "".join("<th>%s 次數</th><th>%s token</th>" % (e(label), e(label)) for _, label, _ in USAGE_WINDOWS)
    out = ['<section id="accounts"><h2>依帳號</h2>'
           "<p class='quiet'>帳號或指令照花費紀錄記的名字(adapter 的帳號 id,否則是程式名);"
           "token 是輸入 + 輸出 + 快取讀。冷卻中的帳號寫出重置時間與剩下多久。</p>"]
    if not usage:
        out.append("<p class='quiet'>近 7 天沒有執行,也沒有帳號在冷卻。</p></section>")
        return "".join(out)
    out.append('<div class="scroll"><table><tr><th>帳號 / 指令</th>%s<th>冷卻</th></tr>' % heads)
    for a in usage:
        cells = []
        for name, _, _ in USAGE_WINDOWS:
            w = a["windows"][name]
            cells.append('<td class="n">%d</td><td class="n">%s</td>'
                         % (w["runs"], e(UNKNOWN if w["tokens"] is None else format(w["tokens"], ","))))
        cools = ";".join(cooldown_text(c, now) for c in a["cooldown"])
        out.append('<tr data-account="%s"><td>%s</td>%s<td>%s</td></tr>'
                   % (e(a["account"] or ""), e(a["account"] or UNKNOWN), "".join(cells), e(cools)))
    out.append("</table></div></section>")
    return "".join(out)


def render_tokens_tab(cfg, snap, query, now):
    days = token_days(now)
    by_day = dict((d, []) for d in days)
    for row in cost_rows(snap):
        day = row_day(row)
        if day in by_day:
            by_day[day].append(row)
    recent = [row for d in days for row in by_day[d]]
    out = [TOKEN_STYLE, "<p class='quiet'>開題者開票與改票的執行都算在這些數字裡:開票那次分攤在它開的票上,"
           "改票記在被改的票上,沒開出票的記在它寫的決定頁上。</p>"]

    out.append('<section><h2>近 30 天</h2><div class="scroll"><table><tr><th>次數</th>%s</tr>'
               '<tr><td class="n">%d</td>%s</tr></table></div></section>'
               % (_measure_heads(), run_count(recent), _measure_cells(recent)))

    out.append('<section><h2>每天</h2><div class="charts">%s</div>'
               % "".join(token_chart(m, label, days, by_day) for m, label in TOKEN_MEASURES))
    out.append('<div class="scroll"><table><caption>每天</caption><tr><th>日期</th><th>次數</th>%s</tr>' % _measure_heads())
    for d in days:
        out.append('<tr><td>%s</td><td class="n">%d</td>%s</tr>' % (e(d), run_count(by_day[d]), _measure_cells(by_day[d])))
    out.append("</table></div></section>")

    out.append(render_split("依角色", recent, "role"))
    out.append(render_split("依模型", recent, "model"))

    landed = [t for t in snap.tickets.values() if t.get("state") == "landed"]
    tok = [v for v in (ticket_tokens(t) for t in landed) if v is not None]
    usd = [v for v in (ticket_dollars(t) for t in landed) if v is not None]
    out.append('<section><h2>每張落地票</h2><table><tr><th>token(中位)</th><th>美元(中位)</th></tr>'
               '<tr><td class="n">%s</td><td class="n">%s</td></tr></table></section>'
               % (e(median_text(tok, lambda m: format(int(m), ","))), e(median_text(usd, money))))

    priced = [t for t in snap.tickets.values() if ticket_dollars(t) is not None]
    priced.sort(key=lambda t: (-ticket_dollars(t), _num_key(t.get("id"))))
    out.append('<section><h2>最貴的十張</h2><div class="scroll"><table><tr><th>票</th><th>標題</th><th>狀態</th>'
               '<th>token</th><th>快取寫</th><th>美元</th><th>次數</th></tr>')
    for t in priced[:10]:
        tk, cw = ticket_tokens(t), cache_written(t)
        out.append('<tr><td><a href="?ticket=%s">#%s</a></td><td>%s</td><td>%s</td><td class="n">%s</td>'
                   '<td class="n">%s</td><td class="n">%s</td><td class="n">%d</td></tr>'
                   % (quote(str(t.get("id")), safe=""), e(t.get("id")), e(t.get("title")),
                      e(STATE_TEXT.get(t.get("state"), t.get("state"))),
                      e(UNKNOWN if tk is None else format(tk, ",")), e(UNKNOWN if cw is None else format(cw, ",")),
                      e(money(ticket_dollars(t))), len(t.get("cost") or [])))
    out.append("</table></div></section>")

    estimated = [t for t in landed if _number(t.get("token_estimate"), "tokens") is not None]
    estimated.sort(key=lambda t: _num_key(t.get("id")))
    out.append('<section><h2>估計與實際</h2><div class="scroll"><table><tr><th>票</th><th>估計</th><th>實際</th>'
               '<th>比</th></tr>')
    ratios = {"all": [], "simple": [], "complex": []}
    for t in estimated:
        tk, est = ticket_tokens(t), t["token_estimate"]
        ratio = tk / float(est) if tk is not None and est else None
        if ratio is not None:
            ratios["all"].append(ratio)
            ratios.setdefault(ticket_complexity(t), []).append(ratio)
        out.append('<tr><td>#%s</td><td class="n">%s</td><td class="n">%s</td><td class="n">%s</td></tr>'
                   % (e(t.get("id")), e(format(est, ",")), e(UNKNOWN if tk is None else format(tk, ",")),
                      e(UNKNOWN if ratio is None else "%.2f" % ratio)))
    out.append("</table></div>")
    ratio_fmt = lambda m: "%.2f" % m  # noqa: E731
    out.append('<table><tr><th>比的中位</th><th></th></tr>%s</table></section>' % "".join(
        '<tr><td>%s</td><td class="n">%s</td></tr>' % (e(label), e(median_text(ratios[k], ratio_fmt)))
        for k, label in (("all", "全部"), ("simple", "simple"), ("complex", "complex"))))
    out.append(render_accounts(account_usage(cost_rows(snap), now, cooldowns(now)), now))
    return "\n".join(out)


HOST_STYLE = """<style>
#tab-host section.host .charts{display:flex;flex-wrap:wrap;gap:12px}
#tab-host figure{margin:0}#tab-host figcaption{font-size:12px;color:var(--quiet)}
#tab-host svg.chart{display:block;background:var(--card);border:1px solid var(--line);border-radius:4px}
#tab-host polyline{fill:none;stroke-width:1.5}#tab-host circle{stroke:none}
#tab-host g.series[data-series=load1],#tab-host g.series[data-series=mem_available],#tab-host g.series[data-series=disk_free],#tab-host g.series[data-series=agents]{stroke:var(--ink);fill:var(--ink)}
#tab-host g.series[data-series=load5],#tab-host g.series[data-series=slots_used]{stroke:var(--quiet);fill:var(--quiet)}
#tab-host line.limit{stroke:var(--quiet);stroke-dasharray:4 3}
#tab-host dl.newest{display:flex;flex-wrap:wrap;gap:4px 18px;margin:6px 0}
#tab-host dl.newest dt{font-size:12px;color:var(--quiet)}#tab-host dl.newest dd{margin:0;font-variant-numeric:tabular-nums}
</style>"""
HOST_W, HOST_H, HOST_PAD = 300, 90, 4


def host_chart(chart, label, fields, limit_field, window, samples, newest, now, count, width):
    series = [(f, [None if v is None else round(v, 2) for v in host_buckets(samples, f, now, count, width)])
              for f in fields]
    limit = host_value(newest, limit_field) if limit_field else None
    top = max([v for _, vals in series for v in vals if v is not None] + ([limit] if limit is not None else []) + [0])
    top = top or 1.0
    x = lambda i: HOST_PAD + (HOST_W - 2 * HOST_PAD) * (i + 0.5) / count  # noqa: E731
    y = lambda v: HOST_H - HOST_PAD - (HOST_H - 2 * HOST_PAD) * v / top  # noqa: E731
    parts = []
    if limit is not None:
        parts.append('<line class="limit" data-value="%s" x1="0" x2="%d" y1="%.1f" y2="%.1f"><title>%s %s</title></line>'
                     % (e("%.2f" % limit), HOST_W, y(limit), y(limit), e(limit_field), e("%g" % limit)))
    for field, vals in series:
        shapes = []
        for first, run in host_runs(vals):
            points = " ".join("%.1f,%.1f" % (x(first + j), y(v)) for j, v in enumerate(run))
            shapes.append('<polyline points="%s"/>' % points)
            if len(run) == 1:
                shapes.append('<circle cx="%.1f" cy="%.1f" r="1.5"/>' % (x(first), y(run[0])))
        data = ",".join("" if v is None else "%.2f" % v for v in vals)
        parts.append('<g class="series" data-series="%s" data-values="%s"><title>%s</title>%s</g>'
                     % (e(field), e(data), e(field), "".join(shapes)))
    return ('<figure><figcaption>%s(%s)</figcaption><svg class="chart" data-window="%s" data-chart="%s" '
            'width="%d" height="%d" viewBox="0 0 %d %d">%s</svg></figure>'
            % (e(label), e(" / ".join(fields)), e(window), e(chart), HOST_W, HOST_H, HOST_W, HOST_H, "".join(parts)))


def host_newest(sample):
    """The newest sample's row: at, load1 / load5 / cpus, memory and disk in GiB, agents, slots."""
    # Label/value pairs, not one table row: each value sits after its own label, so adjacent
    # numbers (agents, then slots_used / slots) never run together in the page text.
    pairs = (("最新一筆", sample.get("at") or UNKNOWN),
             ("load1 / load5 / cpus", " / ".join(host_text(sample, f) for f in ("load1", "load5", "cpus"))),
             ("可用記憶體", host_text(sample, "mem_available", gib=True)),
             ("磁碟剩餘", host_text(sample, "disk_free", gib=True)),
             ("agents", host_text(sample, "agents")),
             ("slots_used / slots", "%s / %s" % (host_text(sample, "slots_used"), host_text(sample, "slots"))))
    return ('<dl class="newest">%s</dl>'
            % "".join('<div><dt>%s</dt><dd class="n">%s</dd></div>' % (e(k), e(v)) for k, v in pairs))


def render_host(name, samples, now):
    out = ['<section class="host" data-host="%s"><h2>%s</h2>' % (e(name), e(name))]
    if samples:
        out.append(host_newest(max(samples, key=lambda s: s[0])[1]))
    recent = [s for s in samples if now - 7 * 86400 <= s[0] < now]
    if not recent:
        out.append("<p class='quiet'>近 7 天沒有紀錄</p></section>")
        return "".join(out)
    newest = max(samples, key=lambda s: s[0])[1]
    for window, label, count, width in HOST_WINDOWS:
        out.append('<h3>%s</h3><div class="charts">' % e(label))
        for chart, clabel, fields, limit_field in HOST_CHARTS:
            out.append(host_chart(chart, clabel, fields, limit_field, window, recent, newest, now, count, width))
        out.append("</div>")
    out.append("</section>")
    return "".join(out)


def render_host_tab(cfg, snap, query, now):
    files = host_files(cfg)
    out = [HOST_STYLE]
    if not files:
        out.append("<section><h2>主機</h2><p class='quiet'>還沒有主機紀錄。controller 執行時每 "
                   "<code>devloop.host_sample_seconds</code> 秒寫一行到 <code>&lt;worktrees&gt;/runs/host/</code>。"
                   "</p></section>")
        return "\n".join(out)
    for name in sorted(files):
        out.append(render_host(name, host_samples(files[name]), now))
    return "\n".join(out)


def render_jobs(cfg):
    folder = jobs_dir(cfg)
    names = job_names(cfg)[:10]
    out = ["<section><h2>網頁送出的(最近 10 件)</h2>"]
    if not names:
        out.append("<p class='quiet'>還沒有。</p>")
    for name in names:
        meta, rc, tail = job_state(os.path.join(folder, name))
        status = {None: "處理中", "0": "完成", "3": "要你決定(看收件匣)",
                  JOB_DIED: "中斷(程序已不在)"}.get(rc, "失敗(rc %s)" % rc)
        who = " · %s" % e(meta["by"]) if meta.get("by") else ""
        out.append("<div class='page'><div class='ph'>%s · %s%s · %s</div><pre>%s</pre></div>" % (
            e(meta.get("at")), e(meta.get("what")), who, e(status), e(tail[:300])))
    out.append("</section>")
    return "\n".join(out)


PAGE_HEAD = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%(doc_title)s</title><style>
:root{--bg:#f5f6f7;--card:#fff;--ink:#1d2329;--quiet:#5c6670;--line:#d3d9de;--accent:#1f6f8b;--bad:#a23b2a;--warn:#8a5a12}
@media (prefers-color-scheme:dark){:root{--bg:#121619;--card:#1a2025;--ink:#e3e8eb;--quiet:#98a4ad;--line:#36424b;--accent:#6fb7d0;--bad:#e08a7a;--warn:#e0b06c}}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.6 "Noto Sans TC","PingFang TC",system-ui,sans-serif}
main{max-width:1180px;margin:0 auto;padding:24px 16px 48px;display:grid;gap:28px}
h1{font-size:22px;margin:0}h2{font-size:16px;margin:0 0 10px}.quiet{color:var(--quiet)}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
.k{color:var(--quiet);font-size:12.5px}.v{font-size:22px;font-weight:700;font-variant-numeric:tabular-nums}.n{color:var(--quiet);font-size:12px}
.scroll{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:10px}
table{border-collapse:collapse;width:100%%;font-size:13px}th,td{padding:7px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{color:var(--quiet);font-weight:500;font-size:12px}td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
tr.s-stuck td:nth-child(2){color:var(--bad);font-weight:700}tr.s-running td:nth-child(2){color:var(--accent);font-weight:700}
.page{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--warn);border-radius:8px;padding:10px 12px;margin-bottom:10px}
.page.k-landed,.page.k-created{border-left-color:var(--accent)}.ph{color:var(--quiet);font-size:12px}
pre{white-space:pre-wrap;margin:6px 0 0;font:13px/1.5 ui-monospace,Menlo,monospace}code{font-family:ui-monospace,Menlo,monospace}
form.ask{display:grid;gap:8px;margin-top:8px}textarea{width:100%%;box-sizing:border-box;font:14px/1.5 inherit;padding:8px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink)}
nav.tabs{display:flex;gap:4px;border-bottom:1px solid var(--line)}nav.tabs a{padding:6px 14px;color:var(--quiet);text-decoration:none;border-radius:8px 8px 0 0}
nav.tabs a[aria-current=page]{color:var(--ink);font-weight:700;background:var(--card);border:1px solid var(--line);border-bottom-color:var(--card);margin-bottom:-1px}
.tab{display:grid;gap:28px}
button{font:inherit;padding:6px 12px;border-radius:8px;border:1px solid var(--accent);background:var(--card);color:var(--ink);cursor:pointer}button:focus-visible,textarea:focus-visible{outline:2px solid var(--accent)}
</style></head><body><main><header><h1>%(title)s</h1><div class="quiet">%(now)s · 沒在打字時每 30 秒更新 · 只讀票庫,輸入交給開題者</div></header>"""
PAGE_SCRIPT = """<script>
(function () {
  var store = null;
  try { store = window.localStorage; } catch (e) { store = null; }
  function get(k) { try { return store ? store.getItem(k) : null; } catch (e) { return null; } }
  function set(k, v) { try { if (store) { v ? store.setItem(k, v) : store.removeItem(k); } } catch (e) {} }
  var sent = new URLSearchParams(location.search).get('sent');
  if (sent) { set('devloop-draft-' + sent, ''); }
  var boxes = document.querySelectorAll('textarea[data-draft]');
  boxes.forEach(function (box) {
    var k = 'devloop-draft-' + box.getAttribute('data-draft');
    var v = get(k); if (v && box.value === box.defaultValue) { box.value = v; }
    box.addEventListener('input', function () { set(k, box.value); });
  });
  var filters = document.querySelector('form.filters');
  var search = filters ? filters.querySelector('input[name=q]') : null;
  if (filters) {
    filters.querySelectorAll('select, input[type=checkbox]').forEach(function (c) {
      c.addEventListener('change', function () { filters.submit(); });
    });
  }
  if (search) {
    var pending = null;
    search.addEventListener('input', function () {
      if (pending) { clearTimeout(pending); }
      pending = setTimeout(function () { filters.submit(); }, 500);
    });
  }
  setInterval(function () {
    var busy = search !== null && search === document.activeElement;
    if (document.activeElement && document.activeElement.tagName === 'TEXTAREA') { busy = true; }
    boxes.forEach(function (b) { if (b === document.activeElement || b.value !== b.defaultValue) { busy = true; } });
    if (!busy) { location.reload(); }
  }, 30000);
})();
</script>"""
