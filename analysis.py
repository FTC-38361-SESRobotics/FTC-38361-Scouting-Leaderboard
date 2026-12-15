"""Multi-source team capability analysis for BIOBUZZ.

Channels combined per team:
  A. FTCScout per-event statistics (component OPRs, per-robot averages, deviation)
     for every event the team played this season (not only tracked events)
  B. Full match-by-match score breakdowns of all those events
     (defence impact, strength of schedule, RP rates, consistency)
  C. Judged awards (Control / Design / Innovate ... = engineering recognition)
  D. Manual scouting notes entered by your own team (pit / match / video)

Everything here is derived data; no number is typed in by hand.
"""
import math
import statistics

TIP_POLLEN = 7.5   # average pollen needed for one hive tip (team measured 7-8)

DIMENSIONS = [
    # key, label, description
    ("auto", "自动阶段", "Auto OPR：自动阶段对联盟得分的贡献（离墙/停车/自动翻转）"),
    ("scoring", "手动得分", "Teleop OPR：手动阶段得分贡献，反映进球/投射火力"),
    ("intake", "Intake 循环", "按手动翻转贡献×7.5 颗 + 花园球数推算的每场处理花粉数量（吸球+供弹+发射的整体循环效率）"),
    ("endgame", "停车终局", "本车（按站位）自动停车率与终局停车率，来自逐场计分的个人字段"),
    ("reliability", "稳定可靠", "本车离墙成功率 + 联盟得分波动（变异系数）越小越稳"),
    ("discipline", "纪律", "犯规 OPR：平均每场送给对手的罚分（越少越好）"),
    ("defense", "防守压制", "DPR 法：按最小二乘拆分该队所在联盟的失分，与赛事平均失分比较（正数=让对手少得分），需 ≥4 场资格赛"),
]

JUDGED = {"Control": "控制奖（软件/自动认可）", "Design": "设计奖（机构设计认可）", "Innovate": "创新奖（机构创新认可）",
          "Think": "思索奖（工程笔记）", "Inspire": "启迪奖（综合最高荣誉）", "Motivate": "激励奖", "Connect": "联结奖",
          "Reach": "拓展奖", "Sustain": "持续奖", "JudgesChoice": "评委选择奖"}


def _v(d, *keys):
    for k in keys:
        if d is None:
            return None
        d = d.get(k)
    return d


def team_matches(bundle, num):
    """Yield (event_code, match, my_alliance_scores, opp_scores, my_station_idx, opp_team_numbers)."""
    sources = []
    for code, w in (bundle.get("events") or {}).items():
        sources.append((code, w.get("matches") or []))
    for code, w in (bundle.get("extEvents") or {}).items():
        if code not in (bundle.get("events") or {}):
            sources.append((code, w.get("matches") or []))
    for code, ms in sources:
        for m in ms:
            if not m.get("hasBeenPlayed") or not m.get("scores"):
                continue
            me = next((t for t in m.get("teams") or [] if t.get("teamNumber") == num), None)
            if not me or me.get("surrogate"):
                continue
            side = me["alliance"].lower()
            other = "blue" if side == "red" else "red"
            s, o = m["scores"].get(side), m["scores"].get(other)
            if not s or not o:
                continue
            idx = 1 if me.get("station") == "One" else 2
            opps = [t["teamNumber"] for t in m["teams"] if t["alliance"].lower() == other]
            yield code, m, s, o, idx, opps, me


def season_power(bundle, n, fallback=None):
    t = (bundle.get("teams") or {}).get(str(n)) or {}
    v = _v(t, "qs", "tot", "value")
    if v is not None:
        return v
    p = _v(t, "qsPrev", "tot", "value")
    return p * 0.65 if p is not None else fallback


def event_team_avg(bundle):
    """Average per-team share of alliance score at each event (fallback expectation for untracked opponents)."""
    out = {}
    for grp in ("events", "extEvents"):
        for code, w in (bundle.get(grp) or {}).items():
            xs = [s.get("totalPointsNp") for m in (w.get("matches") or []) if m.get("hasBeenPlayed") and m.get("scores")
                  for s in (m["scores"].get("red"), m["scores"].get("blue")) if s and s.get("totalPointsNp") is not None]
            if xs:
                out[code] = statistics.mean(xs) / 2
    return out


def event_dpr(bundle):
    """Classic DPR per event: least-squares share of the points each team's alliance *allowed*.
    Returns {code: ({team: dpr}, baseline_per_team, {team: n_quals})}."""
    import numpy as np
    out = {}
    for grp in ("events", "extEvents"):
        for code, w in (bundle.get(grp) or {}).items():
            if code in out:
                continue
            rows, ys, teams = [], [], {}
            for m in w.get("matches") or []:
                if m.get("tournamentLevel") != "Quals" or not m.get("hasBeenPlayed") or not m.get("scores"):
                    continue
                for side, other in (("Red", "blue"), ("Blue", "red")):
                    o = m["scores"].get(other)
                    al = [t["teamNumber"] for t in m.get("teams") or [] if t["alliance"] == side and not t.get("surrogate")]
                    if not o or o.get("totalPointsNp") is None or not al:
                        continue
                    for t in al:
                        teams.setdefault(t, len(teams))
                    rows.append(al)
                    ys.append(o["totalPointsNp"])
            if len(rows) < len(teams) or not teams:
                continue
            A = np.zeros((len(rows), len(teams)))
            for i, al in enumerate(rows):
                for t in al:
                    A[i, teams[t]] = 1
            x, *_ = np.linalg.lstsq(A, np.array(ys, dtype=float), rcond=None)
            cnt = {t: int(A[:, j].sum()) for t, j in teams.items()}
            out[code] = ({t: float(x[j]) for t, j in teams.items()}, float(np.mean(ys)) / 2, cnt)
    return out


def analyse_team(bundle, num, ev_avg=None, dpr=None):
    t = (bundle.get("teams") or {}).get(str(num)) or {}
    out = {"n": 0, "events": [], "raw": {}, "sources": []}

    # ---- channel A: FTCScout per-event stats, weighted by matches played
    acc, wsum = {}, 0
    for e in t.get("seasonEvents") or []:
        st = e.get("stats")
        if not st or not st.get("qualMatchesPlayed"):
            continue
        w = st["qualMatchesPlayed"]
        wsum += w
        out["events"].append({"code": e["eventCode"], "n": w, "rank": st.get("rank"),
                              "opr": _v(st, "opr", "totalPointsNp")})
        opr, avg, dev = st.get("opr") or {}, st.get("avg") or {}, st.get("dev") or {}
        vals = {
            "autoOpr": opr.get("autoPoints"),
            "autoHiveOpr": opr.get("autoHivePoints"),
            "dcOpr": opr.get("dcPoints"),
            "dcHiveOpr": opr.get("dcHivePoints"),
            "gardenOpr": opr.get("dcGardenPoints"),
            "flowerOpr": opr.get("dcFlowerPoints"),
            "penaltyOpr": opr.get("penaltyPointsCommitted"),
            "totOpr": opr.get("totalPointsNp"),
            "leaveRate": (avg.get("autoLeavePointsIndividual") or 0) / 3 if avg.get("autoLeavePointsIndividual") is not None else None,
            "autoParkRate": (avg.get("autoParkPointsIndividual") or 0) / 5 if avg.get("autoParkPointsIndividual") is not None else None,
            "endParkRate": (avg.get("dcParkPointsIndividual") or 0) / 5 if avg.get("dcParkPointsIndividual") is not None else None,
            "swarmRate": avg.get("swarmRp"),
            "p1Rate": avg.get("pollinator1Rp"),
            "p2Rate": avg.get("pollinator2Rp"),
            "tipsAvg": avg.get("tips"),
            "allianceAvg": avg.get("totalPointsNp"),
            "allianceDev": dev.get("totalPointsNp"),
        }
        for k, v in vals.items():
            if v is not None:
                a = acc.setdefault(k, [0.0, 0])
                a[0] += v * w
                a[1] += w
    raw = {k: s / c for k, (s, c) in acc.items() if c}
    out["n"] = wsum
    if wsum:
        out["sources"].append("ftcscout_stats")

    # ---- channel B: match-by-match
    deltas, opp_strength, n_m, wins, noshow = [], [], 0, 0, 0
    leave_hits = park_hits = endpark_hits = 0
    playoff = [0, 0]
    for code, m, s, o, idx, opps, me in team_matches(bundle, num):
        n_m += 1
        if me.get("noShow"):
            noshow += 1
        leave_hits += 1 if (s.get(f"autoLeave{idx}") or 0) > 0 else 0
        park_hits += 1 if (s.get(f"autoParkPoints{idx}") or 0) > 0 else 0
        endpark_hits += 1 if (s.get(f"dcParkPoints{idx}") or 0) > 0 else 0
        won = (s.get("totalPoints") or 0) > (o.get("totalPoints") or 0)
        wins += won
        if m.get("tournamentLevel") != "Quals":
            playoff[0 if won else 1] += 1
        exp = [season_power(bundle, x, (ev_avg or {}).get(code)) for x in opps]
        if all(v is not None for v in exp) and o.get("totalPointsNp") is not None:
            deltas.append(o["totalPointsNp"] - sum(exp))
            opp_strength.append(sum(exp))
    if n_m:
        out["sources"].append("matches")
        raw["matchesSeen"] = n_m
        raw["leaveRateM"] = leave_hits / n_m
        raw["autoParkRateM"] = park_hits / n_m
        raw["endParkRateM"] = endpark_hits / n_m
        raw["winRateM"] = wins / n_m
        raw["noShows"] = noshow
        raw["playoffW"], raw["playoffL"] = playoff
        # prefer direct per-match robot rates when we have them
        for a, b in (("leaveRate", "leaveRateM"), ("autoParkRate", "autoParkRateM"), ("endParkRate", "endParkRateM")):
            if raw.get(a) is None or n_m >= out["n"]:
                raw[a] = raw[b]
    if opp_strength:
        raw["sos"] = statistics.mean(opp_strength)
    # defence: baseline (avg points allowed per team) - DPR, weighted by quals played at each event
    num_, den = 0.0, 0
    for code, (d, base, cnt) in (dpr or {}).items():
        if num in d and cnt.get(num, 0) >= 3:
            num_ += (base - d[num]) * cnt[num]
            den += cnt[num]
    if den >= 4:
        raw["defense"] = num_ / den
        raw["defenseN"] = den

    # derived
    if raw.get("dcHiveOpr") is not None:
        raw["teleTips"] = raw["dcHiveOpr"] / 20
        raw["piecesPerMatch"] = raw["teleTips"] * TIP_POLLEN + max(0, raw.get("gardenOpr") or 0)
    if raw.get("allianceAvg"):
        raw["cv"] = (raw.get("allianceDev") or 0) / raw["allianceAvg"]

    # ---- channel C: judged awards
    out["judged"] = [{"code": a.get("eventCode"), "type": a.get("type"), "placement": a.get("placement"),
                      "label": JUDGED.get(a.get("type"))}
                     for a in (t.get("seasonAwards") or []) if a.get("type") in JUDGED]
    if out["judged"]:
        out["sources"].append("awards")

    out["raw"] = raw
    return out


def _dim_value(raw, key):
    if key == "auto":
        return raw.get("autoOpr")
    if key == "scoring":
        return raw.get("dcOpr")
    if key == "intake":
        return raw.get("piecesPerMatch")
    if key == "endgame":
        if raw.get("endParkRate") is None:
            return None
        return 0.7 * raw["endParkRate"] + 0.3 * (raw.get("autoParkRate") or 0)
    if key == "reliability":
        if raw.get("leaveRate") is None:
            return None
        cv = raw.get("cv")
        return 0.45 * raw["leaveRate"] + 0.55 * (1 - min(1, cv if cv is not None else 0.5))
    if key == "discipline":
        p = raw.get("penaltyOpr")
        return None if p is None else -p
    if key == "defense":
        return raw.get("defense")
    return None


def compute_all(bundle, scouting=None):
    nums = set()
    for w in (bundle.get("events") or {}).values():
        for t in w.get("teams") or []:
            nums.add(t["teamNumber"])
    ev_avg = event_team_avg(bundle)
    dpr = event_dpr(bundle)
    res = {str(n): analyse_team(bundle, n, ev_avg, dpr) for n in nums}

    # percentile scores per dimension across analysed teams
    for key, _, _ in DIMENSIONS:
        vals = sorted(v for v in (_dim_value(a["raw"], key) for a in res.values()) if v is not None)
        for a in res.values():
            v = _dim_value(a["raw"], key)
            a.setdefault("dims", {})
            if v is None or not vals:
                a["dims"][key] = None
                continue
            below = sum(1 for x in vals if x < v)
            equal = sum(1 for x in vals if x == v)
            a["dims"][key] = round(100 * (below + 0.5 * equal) / len(vals))

    # manual scouting aggregation
    for n, a in res.items():
        entries = (scouting or {}).get(n) or []
        if entries:
            a["sources"].append("scouting")
        agg = {}
        for k in ("intakeSpeed", "accuracy", "autoRating", "defenseRating", "antiDefense", "reliabilityRating", "driverSkill"):
            xs = [e.get(k) for e in entries if isinstance(e.get(k), (int, float)) and e.get(k) > 0]
            if xs:
                agg[k] = sum(xs) / len(xs)
        a["scout"] = {"count": len(entries), "avg": agg}

        a["summary"] = summarize(a)
        a["confidence"] = "高" if a["n"] >= 10 else "中" if a["n"] >= 5 else "低" if a["n"] > 0 else "无数据"
    return res


def summarize(a):
    d, r = a.get("dims") or {}, a.get("raw") or {}
    labels = {k: l for k, l, _ in DIMENSIONS}
    strengths = [labels[k] for k, v in sorted(d.items(), key=lambda x: -(x[1] or -1)) if v is not None and v >= 75][:3]
    weak = [labels[k] for k, v in sorted(d.items(), key=lambda x: (x[1] if x[1] is not None else 999)) if v is not None and v <= 25][:3]
    tips = []
    if (d.get("auto") or 0) >= 75:
        tips.append("自动阶段很强：交锋时开局注意避让其自动路线；同盟时把最佳起点让给它")
    if r.get("endParkRate") is not None and r["endParkRate"] < 0.6:
        tips.append(f"终局停车率仅 {r['endParkRate'] * 100:.0f}%：同盟时赛前务必约定最后 15 秒回区，保住 Swarm RP")
    if r.get("leaveRate") is not None and r["leaveRate"] < 0.7:
        tips.append(f"自动离墙率 {r['leaveRate'] * 100:.0f}%：自动程序可能不稳定")
    if (r.get("penaltyOpr") or 0) >= 6:
        tips.append(f"场均送出约 {r['penaltyOpr']:.0f} 罚分：同盟时提醒控制犯规；交锋时我方保持零犯规即可拉开差距")
    if (d.get("defense") or 0) >= 75 and r.get("defenseN"):
        tips.append("对手得分常低于预期，可能具备防守/干扰能力：交锋时预留绕行通道，避免被卡位")
    if (d.get("intake") or 0) >= 75:
        tips.append(f"循环效率高（约 {r.get('piecesPerMatch', 0):.0f} 颗/场）：是潜在的主力输出点，选盟优先考虑")
    if (d.get("reliability") or 0) <= 25 and r.get("leaveRate") is not None:
        tips.append("得分波动大：发挥不稳定，可能存在车况问题")
    if r.get("noShows"):
        tips.append(f"有 {r['noShows']} 场未上场记录")
    return {"strengths": strengths, "weaknesses": weak, "tips": tips}


def strip_match(m):
    keep_score = ("totalPoints", "totalPointsNp", "autoPoints", "dcPoints", "autoHivePoints", "autoHiveTips", "dcHivePoints",
                  "dcHiveTips", "dcHivePollenNectar", "dcGardenPoints", "dcFlowerPoints", "autoLeave1", "autoLeave2",
                  "autoParkPoints1", "autoParkPoints2", "dcParkPoints1", "dcParkPoints2", "tips", "swarmRp",
                  "pollinator1Rp", "pollinator2Rp", "penaltyPointsCommitted", "majorsCommitted", "minorsCommitted")
    sc = m.get("scores") or {}
    return {
        "id": m.get("id"), "tournamentLevel": m.get("tournamentLevel"), "series": m.get("series"),
        "hasBeenPlayed": m.get("hasBeenPlayed"), "scheduledStartTime": m.get("scheduledStartTime"),
        "actualStartTime": m.get("actualStartTime"),
        "teams": [{k: t.get(k) for k in ("teamNumber", "alliance", "station", "noShow", "dq", "surrogate")} for t in m.get("teams") or []],
        "scores": {side: ({k: (sc.get(side) or {}).get(k) for k in keep_score} if sc.get(side) else None) for side in ("red", "blue")} if sc else None,
    }
