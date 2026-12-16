"""Concise 1-2 page printable match playbook (.docx) for a single team at an event.

Fully data-driven from the FTCScout bundle + analysis + manual scouting notes:
- If matches are published (e.g. CNSHQ4 now, CNCHQ2 on Dec 20): generates a
  compact schedule summary, per-match 3-line execution cards (role, pre-match
  ally talk, enemy watch-outs, RP target), and a quick score sheet.
- If matches are not yet published: generates a concise pre-event cheat sheet
  (core rules + key opponents' strengths/weaknesses + blank 6-match sheet).
"""
import datetime as dt
import math

import docx
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor

NAVY = RGBColor(0x0F, 0x17, 0x2A)
BLUE = RGBColor(0x1D, 0x4E, 0xD8)
RED = RGBColor(0xBE, 0x12, 0x3C)
GREEN = RGBColor(0x04, 0x78, 0x57)
AMBER = RGBColor(0xB4, 0x53, 0x09)
DARK = RGBColor(0x1E, 0x29, 0x3B)
MUTED = RGBColor(0x64, 0x74, 0x8B)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)


def _font(run, size=8.8, bold=False, color=DARK):
    run.font.name = "微软雅黑"
    run.font.size = Pt(size)
    run.bold = bold
    run.font.color.rgb = color
    rpr = run._element.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        rpr.insert(0, rf)
    rf.set(qn("w:eastAsia"), "微软雅黑")
    rf.set(qn("w:ascii"), "Calibri")
    rf.set(qn("w:hAnsi"), "Calibri")


def _shade(cell, hx):
    cell._tc.get_or_add_tcPr().append(parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hx}"/>'))


def _pad(cell, v=42, h=65):
    m = OxmlElement("w:tcMar")
    for s, val in (("top", v), ("bottom", v), ("left", h), ("right", h)):
        n = OxmlElement(f"w:{s}")
        n.set(qn("w:w"), str(val))
        n.set(qn("w:type"), "dxa")
        m.append(n)
    cell._tc.get_or_add_tcPr().append(m)


def _borders(table, color="CBD5E1"):
    table._tbl.tblPr.append(parse_xml(
        f'<w:tblBorders {nsdecls("w")}>' + "".join(
            f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="{color}"/>'
            for s in ("top", "bottom", "left", "right", "insideH", "insideV")) + "</w:tblBorders>"))


def _heading(doc, text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(8)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.keep_with_next = True
    p._p.get_or_add_pPr().append(parse_xml(
        f'<w:pBdr {nsdecls("w")}><w:bottom w:val="single" w:sz="10" w:space="2" w:color="0F172A"/></w:pBdr>'))
    _font(p.add_run(text), 11, True, NAVY)


def _table(doc, headers, widths, rows, aligns="", row_bg=None, cell_color=None, min_h=None):
    t = doc.add_table(rows=len(rows) + 1, cols=len(headers))
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    _borders(t)
    hdr = t.rows[0]
    hdr._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for i, h in enumerate(headers):
        c = hdr.cells[i]
        c.width = Cm(widths[i])
        _shade(c, "0F172A")
        _pad(c, 55, 65)
        c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p = c.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _font(p.add_run(h), 8.2, True, WHITE)
    for r_i, row in enumerate(rows):
        tr = t.rows[r_i + 1]
        tr._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        if min_h:
            th = OxmlElement("w:trHeight")
            th.set(qn("w:val"), str(min_h))
            th.set(qn("w:hRule"), "atLeast")
            tr._tr.get_or_add_trPr().append(th)
        bg = (row_bg(r_i) if row_bg else None) or ("FFFFFF" if r_i % 2 == 0 else "F8FAFC")
        for c_i, val in enumerate(row):
            c = tr.cells[c_i]
            c.width = Cm(widths[c_i])
            _shade(c, bg)
            _pad(c, 42, 60)
            c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            p = c.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.12
            al = aligns[c_i:c_i + 1]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER if al == "c" else WD_ALIGN_PARAGRAPH.RIGHT if al == "r" else WD_ALIGN_PARAGRAPH.LEFT
            col = (cell_color(r_i, c_i) if cell_color else None) or DARK
            _font(p.add_run(str(val)), 7.9, c_i == 0, col)
    return t


def _fmt(v, d=1):
    return "—" if v is None else f"{v:.{d}f}"


def _power(bundle, n):
    t = (bundle.get("teams") or {}).get(str(n)) or {}
    v = ((t.get("qs") or {}).get("tot") or {}).get("value")
    if v is not None:
        return v
    p = ((t.get("qsPrev") or {}).get("tot") or {}).get("value")
    return p * 0.65 if p is not None else None


def _name(bundle, n):
    return (((bundle.get("teams") or {}).get(str(n)) or {}).get("info") or {}).get("name") or f"Team {n}"


_GENERIC_ORG = {"family/community", "home school", "unknown", "family", "community", "none", "n/a", "-"}


def _org(bundle, n):
    inf = ((bundle.get("teams") or {}).get(str(n)) or {}).get("info") or {}
    s = (inf.get("schoolName") or "").strip()
    if s and s.lower() not in _GENERIC_ORG and s.lower() != (inf.get("name") or "").strip().lower():
        return s
    for sp in inf.get("sponsors") or []:
        v = (sp or "").strip()
        if v and v.lower() not in _GENERIC_ORG:
            return v
    return ""


def _an(bundle, n):
    return (bundle.get("analysis") or {}).get(str(n)) or {}


def _scout_hint(scouting, n):
    es = (scouting or {}).get(str(n)) or []
    if not es:
        return ""
    last = es[-1]
    parts = [last.get(k) for k in ("intakeType", "role", "autoDesc", "notes") if last.get(k)]
    return ("笔记：" + " / ".join(str(x)[:28] for x in parts[:2])) if parts else ""


def _dossier_of(dossier, n):
    if not dossier or n is None:
        return None
    return (dossier.get("teams") or {}).get(str(n))


def _dossier_tags(dossier, n):
    d = _dossier_of(dossier, n)
    if not d:
        return [], ""
    pc = d.get("pitCheck") or {}
    tags = []
    for k in ("drivers", "turret", "autoAim", "flower", "autoBalls"):
        if pc.get(k):
            tags.append(pc[k])
    if not tags:
        for s in (d.get("specialties") or [])[:2]:
            tags.append(str(s)[:22])
    weak = (d.get("weaknesses") or "").strip()
    if pc.get("note"):
        weak = (pc["note"] + ("；" + weak if weak else ""))
    return tags[:4], weak[:60]


def _match_advice(bundle, scouting, my_num, partner, opps, win_prob, dossier=None):
    my_p = _power(bundle, my_num) or 35.0
    pt_p = _power(bundle, partner)
    pt_a = _an(bundle, partner)
    pt_r = pt_a.get("raw") or {}
    pt_d = pt_a.get("dims") or {}

    # 1. Role & RP target
    if pt_p is not None and (pt_p >= 75 or pt_p - my_p >= 30):
        role = "抱大腿辅助"
        role_color = BLUE
        rp_goal = "争胜 + Swarm + 冲7Tips"
        exec_line = f"把最佳自动起点和主射区让给 #{partner}；我方优先保守自动（稳离墙+停车），手动帮递球/补空档，绝不挡道。"
    elif win_prob >= 0.48:
        role = "关键抢分局"
        role_color = GREEN
        rp_goal = "必争3胜分 + Swarm + 4Tips"
        exec_line = "本场有明显胜机！启用已跑稳的自动拿分，手动稳打近端 Hive Tip，最后 15 秒切忌贪球、必回区锁 Swarm RP。"
    elif win_prob < 0.32:
        role = "抗压保RP局"
        role_color = RED
        rp_goal = "保底 Swarm + 凑4Tips (1-2RP)"
        exec_line = "硬实力偏劣势，不跟对面强车硬挤吃 20 分犯规；专注零失误走完自己的循环，把能拿的任务 RP 带走。"
    else:
        role = "胶着拼细节"
        role_color = AMBER
        rp_goal = "拼胜负 + 稳拿 Swarm + 4Tips"
        exec_line = "胜负在伯仲之间，少掉球、零犯规是胜负手；手动保持己方通道畅通，终局提前 15 秒回装载区。"

    # 2. Pre-match talk with partner
    talks = []
    if (pt_d.get("auto") or 0) >= 75 or (pt_r.get("autoOpr") or 0) >= 24:
        talks.append(f"#{partner} 自动很强（Auto {_fmt(pt_r.get('autoOpr'))}），开局路线完全让给对方")
    if pt_r.get("endParkRate") is not None and pt_r["endParkRate"] < 0.7:
        talks.append(f"#{partner} 终局停车率仅 {pt_r['endParkRate']*100:.0f}%，赛前务必约定最后 15 秒一起回区保 Swarm")
    if (pt_r.get("penaltyOpr") or 0) >= 6:
        talks.append(f"#{partner} 场均罚分偏高（{_fmt(pt_r.get('penaltyOpr'))}），互相提醒避免碰撞")
    if pt_r.get("leaveRate") is not None and pt_r["leaveRate"] < 0.7:
        talks.append(f"#{partner} 自动离墙率 {pt_r['leaveRate']*100:.0f}%，确认其是否稳定 Leave")
    if not talks:
        talks.append(f"与 #{partner} 对齐自动起手位与补球侧，确认终局 15 秒双车回区")
    pt_tags, pt_weak = _dossier_tags(dossier, partner)
    if pt_tags:
        talks.append(f"#{partner} 特征：{' / '.join(pt_tags[:3])}")
    if pt_weak and "暂" not in pt_weak[:4]:
        talks.append(f"留意：{pt_weak[:42]}")
    sh = _scout_hint(scouting, partner)
    if sh:
        talks.append(sh)

    # 3. Opponent watch-outs
    watch = []
    for o in opps:
        oa = _an(bundle, o)
        oraw, odim = oa.get("raw") or {}, oa.get("dims") or {}
        op = _power(bundle, o)
        otags, oweak = _dossier_tags(dossier, o)
        if op is not None and op >= 85:
            watch.append(f"#{o} 顶级火力(OPR {_fmt(op)})" + (f" [{'/'.join(otags[:2])}]" if otags else ""))
        elif otags:
            watch.append(f"#{o} [{'/'.join(otags[:2])}]")
        if (oraw.get("penaltyOpr") or 0) >= 6:
            watch.append(f"#{o} 易犯规(均{_fmt(oraw.get('penaltyOpr'))}分)")
        if (odim.get("defense") or 0) >= 75 and oraw.get("defenseN"):
            watch.append(f"#{o} 防守压制强，留绕行通道")
        if oraw.get("endParkRate") is not None and oraw["endParkRate"] < 0.5:
            watch.append(f"#{o} 常丢终局停车")
        elif oweak and "暂" not in oweak[:4]:
            watch.append(f"#{o} 短板：{oweak[:32]}")
        osh = _scout_hint(scouting, o)
        if osh:
            watch.append(f"#{o} {osh}")
    if not watch:
        watch.append("常规对抗，重点防止中场拥堵与无谓接触")

    return role, role_color, rp_goal, exec_line, "；".join(talks[:4]), "；".join(watch[:4])


def build(bundle, cfg, scouting, event_code, team_num, out_path, dossier=None):
    season = cfg.get("season", 2026)
    ev_wrap = (bundle.get("events") or {}).get(event_code) or {}
    ev_info = ev_wrap.get("event") or {}
    ev_name = ev_info.get("name") or event_code
    team_name = _name(bundle, team_num)
    my_p = _power(bundle, team_num)

    doc = docx.Document()
    for s in doc.sections:
        s.page_width, s.page_height = Cm(21.0), Cm(29.7)
        s.top_margin = s.bottom_margin = Cm(1.1)
        s.left_margin = s.right_margin = Cm(1.2)
        fp = s.footer.paragraphs[0]
        fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _font(fp.add_run(f"FTC {season}-{season+1} · #{team_num} {team_name} 简洁作战清单 · {event_code} · 生成于 {dt.datetime.now():%Y-%m-%d %H:%M}"), 7.5, color=MUTED)
    st = doc.styles["Normal"]
    st.font.name = "微软雅黑"
    st._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")

    # Compact header banner
    bt = doc.add_table(rows=1, cols=1)
    bt.alignment = WD_TABLE_ALIGNMENT.CENTER
    bc = bt.cell(0, 0)
    bc.width = Cm(18.6)
    _shade(bc, "0F172A")
    _pad(bc, 90, 140)
    p1 = bc.paragraphs[0]
    p1.paragraph_format.space_after = Pt(2)
    _font(p1.add_run(f"#{team_num} {team_name} · 简洁版现场作战清单（{event_code}）"), 13.5, True, WHITE)
    p2 = bc.add_paragraph()
    p2.paragraph_format.space_after = Pt(0)
    _font(p2.add_run(f"{ev_name}  |  {ev_info.get('start', '')[:10]}  |  {ev_info.get('venue') or ev_info.get('city') or ''}  |  己方 OPR {_fmt(my_p)}"), 8.5, color=RGBColor(0xCB, 0xD5, 0xE1))

    # 3 golden rules strip
    rt = doc.add_table(rows=1, cols=3)
    rt.alignment = WD_TABLE_ALIGNMENT.CENTER
    _borders(rt, "CBD5E1")
    rules = [
        ("1. 自动保底（+8分）", "车角入装载区且车身离墙留可见缝隙（Leave 3 + Park 5），有强队友时优先让路。"),
        ("2. 手动零犯规", "只打顺手球和已练熟的射位，绝不和对手强车硬挤吃 20 分 Major 大犯规。"),
        ("3. 终局 15 秒回区", "倒计时 15 秒无条件停吸球回 Loading Zone（+5），帮联盟锁死 16 分 Swarm RP。"),
    ]
    for i, (t_, b_) in enumerate(rules):
        c = rt.cell(0, i)
        c.width = Cm(6.2)
        _shade(c, "F8FAFC")
        _pad(c, 55, 75)
        p = c.paragraphs[0]
        p.paragraph_format.space_after = Pt(1)
        _font(p.add_run(t_), 8.3, True, BLUE)
        p2 = c.add_paragraph()
        p2.paragraph_format.space_after = Pt(0)
        p2.paragraph_format.line_spacing = 1.1
        _font(p2.add_run(b_), 7.7, False, DARK)

    # Filter matches for this team (Quals first, then Playoffs)
    all_ms = ev_wrap.get("matches") or []
    my_ms = [m for m in all_ms if any(t.get("teamNumber") == team_num for t in (m.get("teams") or []))]
    my_ms.sort(key=lambda m: (0 if m.get("tournamentLevel") == "Quals" else 1, m.get("id", 0)))

    if my_ms:
        _heading(doc, f"一、#{team_num} 本站赛程总览（共 {len(my_ms)} 场）")
        ov_rows, role_colors = [], []
        cards_data = []
        for m in my_ms:
            me = next(t for t in m["teams"] if t["teamNumber"] == team_num)
            side = me["alliance"]
            stn = "1" if me.get("station") == "One" else "2"
            pos = ("红" if side == "Red" else "蓝") + stn
            partner = next((t["teamNumber"] for t in m["teams"] if t["alliance"] == side and t["teamNumber"] != team_num), None)
            opps = [t["teamNumber"] for t in m["teams"] if t["alliance"] != side]
            my_sum = (_power(bundle, team_num) or 20) + (_power(bundle, partner) or 20 if partner else 0)
            op_sum = sum(_power(bundle, o) or 20 for o in opps)
            wp = 1 / (1 + math.exp(-(my_sum - op_sum) / 22))
            role, rcol, rp_goal, exec_line, talk, watch = _match_advice(bundle, scouting, team_num, partner, opps, wp, dossier=dossier)
            mlbl = f"Q{m['id']}" if m.get("tournamentLevel") == "Quals" else f"淘汰{m.get('series') or m['id']//1000}"
            tm_str = ""
            if m.get("scheduledStartTime"):
                try:
                    t_dt = dt.datetime.fromisoformat(m["scheduledStartTime"].replace("Z", "+00:00")).astimezone()
                    tm_str = t_dt.strftime("%H:%M")
                except Exception:
                    pass
            score_str = f"{wp*100:.0f}%"
            if m.get("hasBeenPlayed") and m.get("scores"):
                rs, bs = m["scores"]["red"]["totalPoints"], m["scores"]["blue"]["totalPoints"]
                my_s, op_s = (rs, bs) if side == "Red" else (bs, rs)
                score_str = f"{my_s}:{op_s} ({'胜' if my_s > op_s else '负' if my_s < op_s else '平'})"
            pt_str = f"#{partner} ({_fmt(_power(bundle, partner), 0)})" if partner else "—"
            op_str = " + ".join(f"#{o}({_fmt(_power(bundle, o), 0)})" for o in opps)
            ov_rows.append([mlbl, tm_str or "—", pos, pt_str, op_str, score_str, role, rp_goal])
            role_colors.append((RED if side == "Red" else BLUE, rcol))
            cards_data.append((mlbl, tm_str, pos, side, partner, opps, wp, role, rcol, rp_goal, exec_line, talk, watch))

        _table(
            doc,
            ["场次", "时间", "站位", "队友 (OPR)", "对手 (OPR)", "胜率/比分", "本场定调", "RP 目标"],
            [1.3, 1.2, 1.1, 2.7, 3.8, 2.1, 2.3, 4.1],
            ov_rows,
            aligns="cccllccl",
            cell_color=lambda r, c: role_colors[r][0] if c == 2 else (role_colors[r][1] if c == 6 else None),
        )

        _heading(doc, "二、逐场极简执行卡（赛前 3 分钟必看）")
        for mlbl, tm_str, pos, side, partner, opps, wp, role, rcol, rp_goal, exec_line, talk, watch in cards_data:
            ct = doc.add_table(rows=2, cols=1)
            ct.alignment = WD_TABLE_ALIGNMENT.CENTER
            _borders(ct, "CBD5E1")
            ct.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
            ct.rows[1]._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
            hcell = ct.cell(0, 0)
            hcell.width = Cm(18.6)
            _shade(hcell, "FFF1F2" if side == "Red" else "EFF6FF")
            _pad(hcell, 45, 80)
            hp = hcell.paragraphs[0]
            hp.paragraph_format.space_after = Pt(0)
            _font(hp.add_run(f"{mlbl} {tm_str}  |  {pos}  |  "), 8.6, True, RED if side == "Red" else BLUE)
            pt_org = _org(bundle, partner)
            pt_lbl = f"#{partner} {_name(bundle, partner)[:14]}" + (f" / {pt_org[:16]}" if pt_org else "")
            _font(hp.add_run(f"搭档 {pt_lbl}  vs  {' + '.join('#'+str(o) for o in opps)}  "), 8.3, True, NAVY)
            _font(hp.add_run(f"  [{role} · 目标：{rp_goal}]"), 8.2, True, rcol)

            bcell = ct.cell(1, 0)
            bcell.width = Cm(18.6)
            _shade(bcell, "FFFFFF")
            _pad(bcell, 50, 80)
            for idx_l, (k_, v_) in enumerate([("赛前沟通：", talk), ("场上执行：", exec_line), ("对手提醒：", watch)]):
                lp = bcell.paragraphs[0] if idx_l == 0 else bcell.add_paragraph()
                lp.paragraph_format.space_before = Pt(0)
                lp.paragraph_format.space_after = Pt(1.5 if idx_l < 2 else 0)
                lp.paragraph_format.line_spacing = 1.12
                _font(lp.add_run(k_), 8.0, True, NAVY)
                _font(lp.add_run(v_), 8.0, False, DARK)
            sp = doc.add_paragraph()
            sp.paragraph_format.space_before = Pt(0)
            sp.paragraph_format.space_after = Pt(3)

        _heading(doc, "三、现场速记表（可打印手写）")
        track_rows = [[c[0], c[2], f"#{c[4]}" if c[4] else "—", "", "", "", "", ""] for c in cards_data]
        _table(doc, ["场次", "站位", "队友", "我方得分", "对方得分", "Swarm", "Tips数", "问题/车况备忘"],
               [1.3, 1.2, 1.6, 1.8, 1.8, 1.5, 1.5, 7.9], track_rows, aligns="cccccccc", min_h=340)

    else:
        # Pre-event mode (e.g. CNCHQ2 before Dec 20 schedule is published)
        p_note = doc.add_paragraph()
        p_note.paragraph_format.space_before = Pt(6)
        p_note.paragraph_format.space_after = Pt(4)
        _font(p_note.add_run(f"提示：{event_code} 赛程尚未公布。12/20 赛程上线 FTCScout 后，点击网页右上角「作战清单」即可自动生成完整逐场打法。以下为赛前重点对手速查表与空白对阵速记卡："), 8.4, True, AMBER)

        _heading(doc, f"一、{event_code} 重点强队与短板速查（按实力前 12 名）")
        nums = [t["teamNumber"] for t in (ev_wrap.get("teams") or []) if t["teamNumber"] != team_num]
        nums.sort(key=lambda n: -(_power(bundle, n) or -1))
        top_rows = []
        for idx_n, n in enumerate(nums[:14]):
            a = _an(bundle, n)
            raw, sm = a.get("raw") or {}, a.get("summary") or {}
            p = _power(bundle, n)
            park_s = f"{raw['endParkRate']*100:.0f}%" if raw.get("endParkRate") is not None else "—"
            pen_s = _fmt(raw.get("penaltyOpr"))
            dtags, dweak = _dossier_tags(dossier, n)
            bits = []
            if dtags:
                bits.append("[" + "/".join(dtags[:3]) + "]")
            if dweak and "暂" not in dweak[:4]:
                bits.append("短板：" + dweak[:36])
            elif sm.get("tips"):
                bits.append("；".join(sm.get("tips") or [])[:42])
            tips_s = " ".join(bits) or ("暂无本季数据，12/20 早上先逛 Pit 侦察" if not a.get("n") else "发挥均衡，注意避让")
            org = _org(bundle, n)
            nm_cell = _name(bundle, n)[:16] + (f"\n{org[:20]}" if org else "")
            top_rows.append([str(idx_n + 1), f"#{n}", nm_cell, _fmt(p), _fmt(raw.get("autoOpr")), park_s, pen_s, tips_s])
        _table(doc, ["序", "队号", "队名 / 学校机构", "OPR", "Auto", "终局停车", "场均罚分", "深度侦察特征 / 关键短板"],
               [0.8, 1.3, 3.5, 1.2, 1.1, 1.4, 1.3, 8.0], top_rows, aligns="cclrrrcl")

        _heading(doc, "二、现场 6 场空白作战速记表（纸质赛程到手直接填）")
        blank = [[f"第 {i} 场", "", "", "", "", "", ""] for i in range(1, 7)]
        _table(doc, ["场次", "时间/站位", "队友", "对手", "定调(辅/抢/保)", "比分/RP", "赛前沟通 / 复盘备忘"],
               [1.5, 2.0, 1.8, 3.0, 2.4, 2.0, 5.9], blank, aligns="ccccccc", min_h=430)

    doc.save(out_path)
    return out_path
