"""Data-driven Word report: every table/sentence is generated from the cached
FTCScout bundle, so adding/removing events in config.json changes the report."""
import datetime as dt
import json
import os
import sys

import docx
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor

NAVY = RGBColor(0x1B, 0x36, 0x5D)
DARK = RGBColor(0x22, 0x22, 0x22)
MUTED = RGBColor(0x55, 0x5E, 0x6B)
RED = RGBColor(0xB8, 0x20, 0x20)
AMBER = RGBColor(0x9C, 0x57, 0x00)
BLUE = RGBColor(0x1E, 0x5A, 0xA8)
GREEN = RGBColor(0x1E, 0x6F, 0x3D)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)

AWARD_CN = {"Winner": "冠军联盟", "Finalist": "亚军联盟", "Inspire": "启迪奖", "Think": "思索奖", "Connect": "联结奖",
            "Innovate": "创新奖", "Control": "控制奖", "Design": "设计奖", "Motivate": "激励奖", "Reach": "拓展奖",
            "Sustain": "持续奖", "JudgesChoice": "评委选择奖"}
STATUS_CN = {"finished": "已完赛", "live": "进行中", "upcoming": "未开赛"}


# ---------------------------------------------------------------- styling
def font(run, size=9, bold=False, color=DARK):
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


def shade(cell, hexcolor):
    cell._tc.get_or_add_tcPr().append(parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hexcolor}"/>'))


def margins(cell, v=50, h=70):
    tcpr = cell._tc.get_or_add_tcPr()
    m = OxmlElement("w:tcMar")
    for side, val in (("top", v), ("bottom", v), ("left", h), ("right", h)):
        n = OxmlElement(f"w:{side}")
        n.set(qn("w:w"), str(val))
        n.set(qn("w:type"), "dxa")
        m.append(n)
    tcpr.append(m)


def borders(table, color="D0D7DE"):
    table._tbl.tblPr.append(parse_xml(
        f'<w:tblBorders {nsdecls("w")}>' + "".join(
            f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="{color}"/>'
            for s in ("top", "bottom", "left", "right", "insideH", "insideV")) + "</w:tblBorders>"))


def para(doc, text="", size=9, bold=False, color=DARK, before=0, after=4):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(before)
    p.paragraph_format.space_after = Pt(after)
    p.paragraph_format.line_spacing = 1.2
    if text:
        font(p.add_run(text), size, bold, color)
    return p


def heading(doc, text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(12)
    p.paragraph_format.space_after = Pt(5)
    p.paragraph_format.keep_with_next = True
    p._p.get_or_add_pPr().append(parse_xml(
        f'<w:pBdr {nsdecls("w")}><w:bottom w:val="single" w:sz="12" w:space="3" w:color="1B365D"/></w:pBdr>'))
    font(p.add_run(text), 12.5, True, NAVY)


def bullet(doc, lead, body):
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.5)
    p.paragraph_format.first_line_indent = Cm(-0.35)
    p.paragraph_format.space_after = Pt(2)
    font(p.add_run("• "), 9, True, NAVY)
    if lead:
        font(p.add_run(lead), 9, True)
    font(p.add_run(body), 9)


def table(doc, headers, widths, rows, aligns=None, highlight=None, colors=None):
    t = doc.add_table(rows=len(rows) + 1, cols=len(headers))
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    borders(t)
    hdr = t.rows[0]
    hdr._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for i, h in enumerate(headers):
        c = hdr.cells[i]
        c.width = Cm(widths[i])
        shade(c, "1B365D")
        margins(c)
        c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p = c.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        font(p.add_run(h), 8.2, True, WHITE)
    for r_i, row in enumerate(rows):
        tr = t.rows[r_i + 1]
        tr._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        hl = highlight and highlight(r_i)
        bg = "FFF6D6" if hl else ("FFFFFF" if r_i % 2 == 0 else "F7FAFC")
        for c_i, val in enumerate(row):
            c = tr.cells[c_i]
            c.width = Cm(widths[c_i])
            shade(c, bg)
            margins(c)
            c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            p = c.paragraphs[0]
            p.alignment = {"c": WD_ALIGN_PARAGRAPH.CENTER, "r": WD_ALIGN_PARAGRAPH.RIGHT}.get((aligns or "")[c_i:c_i + 1], WD_ALIGN_PARAGRAPH.LEFT)
            col = (colors(r_i, c_i) if colors else None) or DARK
            font(p.add_run(str(val)), 7.8, bool(hl) or c_i in (0, 1), col)
    return t


# ---------------------------------------------------------------- data helpers
def fmt(v, d=1):
    return "—" if v is None else f"{v:.{d}f}"


def team(b, n):
    return b["teams"].get(str(n)) or {}


def qv(b, n, key="tot", prev=False):
    q = team(b, n).get("qsPrev" if prev else "qs") or {}
    return (q.get(key) or {}).get("value")


def power(b, n):
    v = qv(b, n)
    if v is not None:
        return v
    p = qv(b, n, prev=True)
    return p * 0.65 if p is not None else None


def tier(b, n):
    a, p = qv(b, n), qv(b, n, prev=True)
    if a is not None:
        return ("T1 顶级", RED) if a >= 80 else ("T2 强队", AMBER) if a >= 50 else ("T3 中坚", BLUE)
    if p is not None:
        return ("T1 往季劲旅*", RED) if p >= 120 else ("T2 往季强队*", AMBER) if p >= 75 else ("T3 往季*", BLUE)
    return ("新队待首秀", MUTED)


def short(name):
    return (name or "").replace("China ", "").replace(" Qualifier", "")


_GENERIC_ORG = {"family/community", "home school", "unknown", "family", "community", "none", "n/a", "-"}


def org_of(info):
    s = (info.get("schoolName") or "").strip()
    if s and s.lower() not in _GENERIC_ORG and s.lower() != (info.get("name") or "").strip().lower():
        return s
    for sp in info.get("sponsors") or []:
        v = (sp or "").strip()
        if v and v.lower() not in _GENERIC_ORG:
            return v
    return ""


def loc_org(info):
    parts = [org_of(info), (info.get("city") or "").strip()]
    return "\n".join(p[:22] for p in parts if p) or "—"


# ---------------------------------------------------------------- report
def build(bundle, cfg, out_path):
    season = cfg["season"]
    codes = [c for c in cfg["events"] if c in bundle["events"]]
    my = cfg.get("myTeam")
    doc = docx.Document()
    for s in doc.sections:
        s.page_width, s.page_height = Cm(21), Cm(29.7)
        s.top_margin = s.bottom_margin = Cm(1.5)
        s.left_margin = s.right_margin = Cm(1.4)
        fp = s.footer.paragraphs[0]
        fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        font(fp.add_run(f"FTC {season}-{season + 1} · {' / '.join(codes)} · 数据源 FTCScout · 生成于 {dt.datetime.now():%Y-%m-%d %H:%M}"), 8, color=MUTED)
    st = doc.styles["Normal"]
    st.font.name = "微软雅黑"
    st._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")

    # banner
    bt = doc.add_table(rows=1, cols=1)
    bc = bt.cell(0, 0)
    bc.width = Cm(18.2)
    shade(bc, "1B365D")
    margins(bc, 130, 170)
    font(bc.paragraphs[0].add_run(f"FTC {season}–{season + 1} 赛事榜单与实力评估报告"), 15.5, True, WHITE)
    p2 = bc.add_paragraph()
    font(p2.add_run("  |  ".join(f"{short(bundle['events'][c]['event'].get('name'))} ({c} · {bundle['events'][c]['event'].get('start', '')[:10]})" for c in codes)), 9, color=RGBColor(0xD6, 0xE4, 0xF5))

    all_nums = sorted({t["teamNumber"] for c in codes for t in bundle["events"][c]["teams"]})
    para(doc, f"数据更新时间：{bundle.get('updatedAt')}。共覆盖 {len(codes)} 站赛事、去重 {len(all_nums)} 支队伍。"
              f"梯队按 {season} 赛季 OPR 划分（≥80 为 T1，≥50 为 T2）；带 * 的队伍尚无 {season} 数据，按 {season - 1} 赛季 OPR×0.65 估算。",
         8.5, color=MUTED, before=5)

    # overview
    heading(doc, "一、赛事概览")
    rows = []
    for c in codes:
        w = bundle["events"][c]
        ev, meta = w["event"], w.get("meta") or {}
        nums = [t["teamNumber"] for t in w["teams"]]
        top = sorted([n for n in nums if power(bundle, n) is not None], key=lambda n: -power(bundle, n))[:3]
        rows.append([ev.get("name", c), c, f"{ev.get('start', '')[:10]}\n{ev.get('venue') or ev.get('city') or ''}",
                     f"{STATUS_CN.get(meta.get('status'), '—')}\n{meta.get('played', 0)}/{meta.get('total', 0)} 场",
                     str(len(nums)), "、".join(f"#{n}({fmt(power(bundle, n))})" for n in top) or "—"])
    table(doc, ["赛事", "代码", "日期 / 地点", "状态", "队数", "实力前三（OPR）"], [3.8, 1.5, 4.0, 2.0, 1.1, 5.8], rows, "lccccl")

    multi = [n for n in all_nums if sum(1 for c in codes if any(t["teamNumber"] == n for t in bundle["events"][c]["teams"])) > 1]
    if multi:
        bullet(doc, "跨站参赛队伍：", "、".join(f"#{n} {(team(bundle, n).get('info') or {}).get('name', '')}" for n in multi))

    # per event
    for idx, c in enumerate(codes):
        w = bundle["events"][c]
        ev, meta = w["event"], w.get("meta") or {}
        doc.add_page_break()
        heading(doc, f"{'二三四五六七八九十'[min(idx, 8)]}、{ev.get('name', c)}（{c}）")
        para(doc, f"{ev.get('start', '')[:10]} · {ev.get('venue') or ''} {ev.get('city') or ''} · {STATUS_CN.get(meta.get('status'), '')} · "
                  f"{len(w['teams'])} 队 / {meta.get('total', 0)} 场", 8.5, color=MUTED)
        awards = {}
        for a in w.get("awards") or []:
            awards.setdefault(a["teamNumber"], []).append(f"{AWARD_CN.get(a['type'], a['type'])}{a['placement']}")
        has_stats = any(t.get("stats") for t in w["teams"])
        ranked = []
        for t in w["teams"]:
            n, s = t["teamNumber"], t.get("stats") or {}
            info = team(bundle, n).get("info") or {}
            ranked.append((s.get("rank") or 999, -(power(bundle, n) or -1), n, info, s))
        ranked.sort()
        if has_stats:
            rows = [[str(r if r < 999 else "—"), str(n), info.get("name", ""), loc_org(info),
                     f"{s.get('wins', 0)}-{s.get('losses', 0)}-{s.get('ties', 0)}" if s else "—", fmt(s.get("rp"), 2),
                     fmt((s.get("opr") or {}).get("totalPointsNp")), fmt(qv(bundle, n)), fmt(qv(bundle, n, prev=True)),
                     "、".join(awards.get(n, [])) or "—"] for r, _, n, info, s in ranked]
            table(doc, ["排名", "队号", "队名", "学校机构 / 城市", "战绩", "RP", "本站OPR", f"{season} OPR", f"{season - 1} OPR", "奖项"],
                  [0.9, 1.1, 2.7, 2.9, 1.2, 1.0, 1.3, 1.3, 1.3, 4.5], rows, "cclllcrrrl",
                  highlight=lambda i: ranked[i][2] == my,
                  colors=lambda i, ci: GREEN if ci == 9 and rows[i][9] != "—" else NAVY if ci in (0, 1) else None)
        else:
            rows = []
            for i, (_, _, n, info, s) in enumerate(ranked):
                tl, _ = tier(bundle, n)
                prior = [e["eventCode"] for e in (team(bundle, n).get("seasonEvents") or []) if e.get("eventCode") != c]
                rows.append([str(i + 1), str(n), info.get("name", ""), loc_org(info), str(info.get("rookieYear", "")), tl,
                             fmt(qv(bundle, n)), f"{fmt(qv(bundle, n, 'auto'))}/{fmt(qv(bundle, n, 'dc'))}",
                             fmt(qv(bundle, n, prev=True)), "、".join(prior) or "首秀"])
            table(doc, ["实力序", "队号", "队名", "学校机构 / 城市", "首秀", "梯队", f"{season} OPR", "Auto/Teleop", f"{season - 1} OPR", "本季其他站"],
                  [1.0, 1.1, 2.6, 3.0, 0.9, 2.0, 1.4, 1.9, 1.4, 2.9], rows, "cclllcrrrl",
                  highlight=lambda i: ranked[i][2] == my,
                  colors=lambda i, ci: tier(bundle, ranked[i][2])[1] if ci == 5 else NAVY if ci in (0, 1) else None)

        # auto summary
        strong = [n for _, _, n, _, _ in ranked if tier(bundle, n)[0].startswith("T1")]
        bullet(doc, "T1 强队：", f"共 {len(strong)} 支 —— " + ("、".join(f"#{n}" for n in strong) if strong else "无"))
        if w.get("awards"):
            win = [a["teamNumber"] for a in w["awards"] if a["type"] == "Winner"]
            fin = [a["teamNumber"] for a in w["awards"] if a["type"] == "Finalist"]
            insp = sorted([a for a in w["awards"] if a["type"] == "Inspire"], key=lambda a: a["placement"])
            if win:
                bullet(doc, "冠军联盟：", " + ".join(f"#{n}" for n in win))
            if fin:
                bullet(doc, "亚军联盟：", " + ".join(f"#{n}" for n in fin))
            if insp:
                bullet(doc, "启迪奖：", "、".join(f"第{a['placement']}名 #{a['teamNumber']}" for a in insp))
        if my and any(t["teamNumber"] == my for t in w["teams"]):
            pos = [n for _, _, n, _, _ in ranked].index(my) + 1
            s = next(t.get("stats") for t in w["teams"] if t["teamNumber"] == my) or {}
            txt = (f"资格赛第 {s.get('rank')} 名（{s.get('wins')}-{s.get('losses')}-{s.get('ties')}，RP {fmt(s.get('rp'), 2)}）"
                   if s else f"按实力排第 {pos}/{len(ranked)}，{season} OPR {fmt(qv(bundle, my))}")
            if awards.get(my):
                txt += "，获得 " + "、".join(awards[my])
            bullet(doc, f"我的队伍 #{my}：", txt)

    doc.save(out_path)
    return out_path


if __name__ == "__main__":
    base = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(base, "data", "ftc_data.json"), encoding="utf-8") as f:
        b = json.load(f)
    with open(os.path.join(base, "config.json"), encoding="utf-8") as f:
        c = json.load(f)
    sys.path.insert(0, base)
    from server import migrate_bundle  # noqa: E402
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(base, "report.docx")
    print("saved", build(migrate_bundle(b), c, out))
