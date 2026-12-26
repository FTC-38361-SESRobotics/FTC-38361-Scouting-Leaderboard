"""FTC live leaderboard server.

Nothing about events or teams is hard-coded: the tracked events live in
config.json and every piece of data is pulled from the FTCScout REST API
(https://api.ftcscout.org/rest/v1). The server keeps a local cache so the page
loads instantly, polls FTCScout in the background (fast while an event is
live), and proxies FTCScout search so the UI can add any event / open any team.
"""
import argparse
import datetime as dt
import glob
import gzip
import json
import os
import ssl
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

import analysis
import archive_replays
import first_api

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(BASE_DIR, "data", "ftc_data.json")
SCOUT_PATH = os.path.join(BASE_DIR, "data", "scouting.json")
DOSSIER_PATH = os.path.join(BASE_DIR, "data", "dossier.json")
PICKLIST_PATH = os.path.join(BASE_DIR, "data", "picklist.json")
ADV_PATH = os.path.join(BASE_DIR, "data", "advancement.json")
CERTS_DIR = os.path.join(BASE_DIR, "certs")
ROBOT_PUBLIC_DIR = os.path.join(BASE_DIR, "public", "robots")
ROBOT_UPLOAD_DIR = os.path.join(BASE_DIR, "data", "robots")
REPLAY_DIR = os.path.join(BASE_DIR, "data", "replays")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
PUBLIC_DIR = os.path.join(BASE_DIR, "public")
API = "https://api.ftcscout.org/rest/v1"

DEFAULT_CONFIG = {"season": 2026, "events": ["CNCHQ2", "CNSHQ4"], "myTeam": 38361}

# polling intervals (seconds)
LIVE_EVENT_EVERY = 25
IDLE_EVENT_EVERY = 15 * 60
LIVE_TEAM_EVERY = 10 * 60
IDLE_TEAM_EVERY = 60 * 60
INFO_EVERY = 24 * 3600
ADV_EVERY = 10 * 60
ARCHIVE_EVERY = 60

state_lock = threading.RLock()
refresh_lock = threading.Lock()
http_local = threading.local()
search_cache = {}

state = {
    "config": None,
    "bundle": None,
    "refreshing": False,
    "refreshNote": "",
    "lastError": None,
    "lastEventFetch": {},   # code -> ts
    "lastTeamFetch": 0,
    "scouting": {},
    "dossier": {},
    "picklist": {},
    "advancement": None,
    "lastAdvFetch": 0,
    "lastArchiveCheck": 0,
}


# ----------------------------------------------------------------- helpers
def now_iso():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def session():
    s = getattr(http_local, "s", None)
    if s is None:
        s = requests.Session()
        s.headers["User-Agent"] = "FTC-Leaderboard/2.0 (+local)"
        http_local.s = s
    return s


rate_lock = threading.Lock()
rate_state = {"next": 0.0}
MIN_INTERVAL = 0.15          # <= ~6-7 requests / second to FTCScout
api_sem = threading.Semaphore(4)


def _throttle():
    with rate_lock:
        t = time.time()
        wait = rate_state["next"] - t
        rate_state["next"] = max(t, rate_state["next"]) + MIN_INTERVAL
    if wait > 0:
        time.sleep(wait)


def get_json(path, timeout=15, retries=4):
    last = None
    for i in range(retries + 1):
        try:
            with api_sem:
                _throttle()
                r = session().get(API + path, timeout=timeout)
            if r.status_code == 404:
                return None
            if r.status_code == 429:  # rate limited: back off globally
                delay = float(r.headers.get("Retry-After") or 2 * (i + 1))
                with rate_lock:
                    rate_state["next"] = max(rate_state["next"], time.time() + delay)
                last = Exception("429 Too Many Requests")
                continue
            r.raise_for_status()
            return r.json()
        except Exception as exc:  # network hiccup -> retry
            last = exc
            time.sleep(0.6 * (i + 1))
    raise last


def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def migrate_bundle(b):
    """Upgrade cache written by the first version (quickStats2026 keys etc.)."""
    b.setdefault("events", {})
    b.setdefault("teams", {})
    for t in b["teams"].values():
        if "qs" not in t and "quickStats2026" in t:
            t["qs"] = t.pop("quickStats2026")
            t["qsPrev"] = t.pop("quickStats2025", None)
            t["seasonEvents"] = t.pop("events2026", [])
        t.setdefault("_fetched", {})
    return b


def event_status(wrap):
    ev = wrap.get("event") or {}
    matches = wrap.get("matches") or []
    played = sum(1 for m in matches if m.get("hasBeenPlayed"))
    today = dt.date.today()
    try:
        start = dt.date.fromisoformat(ev.get("start", "")[:10])
        end = dt.date.fromisoformat((ev.get("end") or ev.get("start", ""))[:10])
    except ValueError:
        start = end = None
    all_played = bool(matches) and played == len(matches)
    if (wrap.get("awards") and all_played) or (end and end < today):
        status = "finished"
    elif ev.get("finished") and (all_played or (end and end < today)):
        status = "finished"
    elif played > 0 or ev.get("started") or (start and start <= today <= end):
        status = "live"
    else:
        status = "upcoming"
    return {
        "status": status,
        "played": played,
        "total": len(matches),
        "daysUntil": (start - today).days if start else None,
    }


# ----------------------------------------------------------------- fetchers
def _merge_official_playoffs(wrap):
    """Merge FIRST official FMS playoff schedule/scores straight into wrap['matches']
    so live playoff matches & scores appear immediately without waiting for FTCScout."""
    sched = (wrap.get("official") or {}).get("playoffSchedule") or []
    if not sched:
        return
    matches = list(wrap.get("matches") or [])
    quals = [m for m in matches if m.get("tournamentLevel") == "Quals"]
    playoffs = [m for m in matches if m.get("tournamentLevel") != "Quals"]
    by_key = {}
    by_series = {}
    for m in playoffs:
        s = int(m.get("series") or 0)
        mn = int(m.get("matchNum") or 1)
        by_key[(s, mn)] = m
        by_series.setdefault(s, m)

    st_map = {
        "Red1": ("Red", "One"), "Red2": ("Red", "Two"),
        "Blue1": ("Blue", "One"), "Blue2": ("Blue", "Two"),
    }
    for om in sched:
        series = int(om.get("series") or 0)
        mn = int(om.get("matchNumber") or 1)
        if series <= 0:
            continue
        teams = []
        for t in om.get("teams") or []:
            tn = t.get("teamNumber")
            if tn is None:
                continue
            al, st = st_map.get(t.get("station") or "", ("Red", "One"))
            teams.append({
                "teamNumber": int(tn),
                "alliance": al,
                "station": st,
                "surrogate": bool(t.get("surrogate")),
                "noShow": bool(t.get("noShow")),
                "dq": bool(t.get("dq")),
                "onField": True if t.get("onField") is None else bool(t.get("onField")),
            })
        rf, bf = om.get("scoreRedFinal"), om.get("scoreBlueFinal")
        played = rf is not None and bf is not None
        scores = None
        if played:
            r_foul = int(om.get("scoreRedFoul") or 0)
            b_foul = int(om.get("scoreBlueFoul") or 0)
            scores = {
                "red": {
                    "totalPoints": int(rf),
                    "totalPointsNp": int(rf) - r_foul,
                    "autoPoints": int(om.get("scoreRedAuto") or 0),
                    "dcPoints": int(om.get("scoreRedDriveControlled") or 0),
                    "foulPoints": r_foul,
                },
                "blue": {
                    "totalPoints": int(bf),
                    "totalPointsNp": int(bf) - b_foul,
                    "autoPoints": int(om.get("scoreBlueAuto") or 0),
                    "dcPoints": int(om.get("scoreBlueDriveControlled") or 0),
                    "foulPoints": b_foul,
                },
            }
        ex = by_key.get((series, mn)) or (by_series.get(series) if mn == 1 else None)
        if ex is not None:
            if not ex.get("teams") and teams:
                ex["teams"] = teams
            if not ex.get("scheduledStartTime") and om.get("startTime"):
                ex["scheduledStartTime"] = om.get("startTime")
            if not ex.get("description") and om.get("description"):
                ex["description"] = om.get("description")
            if ex.get("matchNum") is None:
                ex["matchNum"] = mn
            if not ex.get("hasBeenPlayed") and played:
                ex["hasBeenPlayed"] = True
                ex["actualStartTime"] = om.get("actualStartTime") or ex.get("actualStartTime")
                ex["scores"] = scores
        else:
            item = {
                "id": 20000 + series * 1000 + mn,
                "tournamentLevel": "DoubleElim",
                "series": series,
                "matchNum": mn,
                "description": om.get("description"),
                "hasBeenPlayed": played,
                "scheduledStartTime": om.get("startTime"),
                "actualStartTime": om.get("actualStartTime"),
                "teams": teams,
                "scores": scores,
                "source": "first_api",
            }
            playoffs.append(item)
            by_key[(series, mn)] = item
            by_series.setdefault(series, item)

    playoffs.sort(key=lambda m: (int(m.get("series") or 0), int(m.get("matchNum") or 1)))
    wrap["matches"] = quals + playoffs


def fetch_event(code, season):
    ev = get_json(f"/events/{season}/{code}")
    if ev is None:
        raise ValueError(f"FTCScout 上找不到赛事 {season}/{code}")
    with ThreadPoolExecutor(3) as ex:
        f_t = ex.submit(get_json, f"/events/{season}/{code}/teams")
        f_m = ex.submit(get_json, f"/events/{season}/{code}/matches")
        f_a = ex.submit(get_json, f"/events/{season}/{code}/awards")
        wrap = {"event": ev, "teams": f_t.result() or [], "matches": f_m.result() or [], "awards": f_a.result() or []}
    if first_api.is_enabled():
        try:
            off = first_api.fetch_event_official(code, season)
            if off:
                wrap["official"] = off
        except Exception:
            pass
    _merge_official_playoffs(wrap)
    wrap["fetchedAt"] = now_iso()
    wrap["meta"] = event_status(wrap)
    return wrap


def refresh_advancement(season=None, force=False):
    if not first_api.is_enabled():
        return state["advancement"]
    if not force and state["advancement"] and time.time() - state["lastAdvFetch"] < ADV_EVERY:
        return state["advancement"]
    try:
        ov = first_api.fetch_championship_overview(season or state["config"]["season"])
        if ov:
            save_json(ADV_PATH, ov)
            with state_lock:
                state["advancement"] = ov
                state["lastAdvFetch"] = time.time()
    except Exception as exc:
        state["lastError"] = f"first_api: {exc}"
    return state["advancement"]


def fetch_team(num, season, existing=None, force_info=False):
    existing = existing or {}
    fetched = dict(existing.get("_fetched") or {})
    out = dict(existing)
    nowt = time.time()
    if force_info or not existing.get("info") or nowt - fetched.get("info", 0) > INFO_EVERY:
        out["info"] = get_json(f"/teams/{num}") or existing.get("info") or {}
        fetched["info"] = nowt
    if "qsPrev" not in existing or existing.get("qsPrev") is None and nowt - fetched.get("qsPrev", 0) > INFO_EVERY:
        out["qsPrev"] = get_json(f"/teams/{num}/quick-stats?season={season - 1}")
        fetched["qsPrev"] = nowt
    out["qs"] = get_json(f"/teams/{num}/quick-stats?season={season}")
    out["seasonEvents"] = get_json(f"/teams/{num}/events/{season}") or []
    out["seasonAwards"] = get_json(f"/teams/{num}/awards?season={season}") or []
    fetched["qs"] = nowt
    out["_fetched"] = fetched
    return out


# ----------------------------------------------------------------- refresh
def fetch_ext_events(bundle, season):
    """Match data of every *other* event the tracked teams played this season
    (feeds the capability analysis and the relation tree)."""
    tracked = set(bundle["events"].keys())
    codes = set()
    for c in tracked:
        for t in bundle["events"][c].get("teams", []):
            for e in (bundle["teams"].get(str(t["teamNumber"])) or {}).get("seasonEvents") or []:
                if e.get("stats"):
                    codes.add(e["eventCode"])
    codes -= tracked
    ext = bundle.setdefault("extEvents", {})
    todo = []
    for c in codes:
        w = ext.get(c)
        if w and (w.get("final") or time.time() - w.get("_ts", 0) < 1800):
            continue
        todo.append(c)

    def one(c):
        ev = get_json(f"/events/{season}/{c}") or {}
        ms = get_json(f"/events/{season}/{c}/matches") or []
        played = sum(1 for m in ms if m.get("hasBeenPlayed"))
        try:
            ended = dt.date.fromisoformat((ev.get("end") or ev.get("start") or "9999-12-31")[:10]) < dt.date.today()
        except ValueError:
            ended = False
        return c, {"event": {k: ev.get(k) for k in ("code", "name", "start", "end", "city", "venue", "type", "liveStreamURL", "webcasts")},
                   "matches": [analysis.strip_match(m) for m in ms],
                   "final": bool(ms) and played == len(ms) and ended, "_ts": time.time()}

    errors = []
    with ThreadPoolExecutor(3) as ex:
        for f in [ex.submit(one, c) for c in todo]:
            try:
                c, w = f.result()
                ext[c] = w
            except Exception as exc:
                errors.append(f"ext: {exc}")
    for c in list(ext.keys()):
        if c not in codes:
            ext.pop(c)
    return errors


def recompute_analysis(bundle):
    try:
        bundle["analysis"] = analysis.compute_all(bundle, state["scouting"])
        bundle["dimensions"] = [{"key": k, "label": l, "desc": d} for k, l, d in analysis.DIMENSIONS]
    except Exception as exc:  # analysis must never break data sync
        state["lastError"] = f"analysis: {exc}"

def bundle_team_numbers(bundle, codes):
    nums = set()
    for c in codes:
        for t in (bundle["events"].get(c) or {}).get("teams", []):
            nums.add(t["teamNumber"])
    return nums


def refresh(codes=None, teams="auto", note="手动刷新"):
    """codes: events to refresh (None = all configured).
    teams: 'auto' (teams of refreshed events), 'none', 'all', or an iterable of numbers."""
    if not refresh_lock.acquire(blocking=False):
        return False, "已有刷新任务在进行中"
    state["refreshing"] = True
    state["refreshNote"] = note
    state["lastError"] = None
    try:
        with state_lock:
            cfg = dict(state["config"])
            bundle = json.loads(json.dumps(state["bundle"]))  # deep copy
        season = cfg["season"]
        codes = list(codes) if codes else list(cfg["events"])

        errors = []
        with ThreadPoolExecutor(4) as ex:
            futs = {c: ex.submit(fetch_event, c, season) for c in codes}
            for c, f in futs.items():
                try:
                    bundle["events"][c] = f.result()
                    state["lastEventFetch"][c] = time.time()
                except Exception as exc:
                    errors.append(f"{c}: {exc}")

        if teams == "auto":
            nums = bundle_team_numbers(bundle, codes)
        elif teams == "all":
            nums = bundle_team_numbers(bundle, cfg["events"])
        elif teams == "none":
            nums = set()
        else:
            nums = set(teams)

        if nums:
            state["refreshNote"] = f"{note} · 同步 {len(nums)} 支队伍"
            with ThreadPoolExecutor(10) as ex:
                futs = {n: ex.submit(fetch_team, n, season, bundle["teams"].get(str(n))) for n in nums}
                for n, f in futs.items():
                    try:
                        bundle["teams"][str(n)] = f.result()
                    except Exception as exc:
                        errors.append(f"team {n}: {exc}")
            if teams in ("auto", "all"):
                state["lastTeamFetch"] = time.time()

        # drop events no longer configured
        for c in list(bundle["events"].keys()):
            if c not in cfg["events"]:
                bundle["events"].pop(c)
        if nums or not bundle.get("extEvents"):
            state["refreshNote"] = f"{note} · 拉取对手其他赛事"
            errors += fetch_ext_events(bundle, season)
        for w in bundle["events"].values():
            w["meta"] = event_status(w)
        recompute_analysis(bundle)
        if first_api.is_enabled():
            refresh_advancement(season, force=True)
        bundle["season"] = season
        bundle["updatedAt"] = now_iso()
        save_json(DATA_PATH, bundle)
        with state_lock:
            state["bundle"] = bundle
        if errors:
            state["lastError"] = "; ".join(errors[:5])
        return True, bundle["updatedAt"]
    except Exception as exc:
        state["lastError"] = str(exc)
        return False, str(exc)
    finally:
        state["refreshing"] = False
        state["refreshNote"] = ""
        refresh_lock.release()


def refresh_async(**kw):
    threading.Thread(target=refresh, kwargs=kw, daemon=True).start()


def poller():
    with state_lock:
        has_cache = bool(state["bundle"].get("events"))
    if has_cache:
        time.sleep(5)
    else:
        print("First launch detected: syncing initial event data from FTCScout...", flush=True)
    if first_api.is_enabled() and (not state["advancement"] or time.time() - state["lastAdvFetch"] > ADV_EVERY):
        refresh_advancement(force=True)
    while True:
        try:
            with state_lock:
                cfg = state["config"]
                bundle = state["bundle"]
            nowt = time.time()
            due, any_live = [], False
            for c in cfg["events"]:
                w = bundle["events"].get(c)
                live = bool(w) and event_status(w)["status"] == "live"
                any_live |= live
                every = LIVE_EVENT_EVERY if live else IDLE_EVENT_EVERY
                if not w or nowt - state["lastEventFetch"].get(c, 0) > every:
                    due.append(c)
            team_every = LIVE_TEAM_EVERY if any_live else IDLE_TEAM_EVERY
            teams_due = nowt - state["lastTeamFetch"] > team_every
            if due or teams_due:
                refresh(codes=due or cfg["events"], teams="all" if teams_due else "none", note="自动同步")
            elif first_api.is_enabled() and nowt - state["lastAdvFetch"] > ADV_EVERY:
                refresh_advancement(force=True)
            if nowt - state["lastArchiveCheck"] > ARCHIVE_EVERY:
                state["lastArchiveCheck"] = nowt
                if archive_replays.get_backup_dir():
                    threading.Thread(target=archive_replays.sync_once, daemon=True).start()
        except Exception as exc:
            state["lastError"] = f"poller: {exc}"
        time.sleep(20)


# ----------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        gz = "gzip" in (self.headers.get("Accept-Encoding") or "") and len(body) > 2048
        if gz:
            body = gzip.compress(body, 5)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, data, ctype, filename=None):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if filename:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(filename))
        self.end_headers()
        self.wfile.write(data)

    def status_payload(self):
        return {
            "refreshing": state["refreshing"],
            "refreshNote": state["refreshNote"],
            "lastError": state["lastError"],
            "firstApiEnabled": first_api.is_enabled(),
            "serverTime": now_iso(),
        }

    def route(self, method):
        p = urllib.parse.urlparse(self.path)
        path, qs = p.path, {k: v[0] for k, v in urllib.parse.parse_qs(p.query).items()}

        if method == "GET" and path in ("/", "/index.html"):
            with open(os.path.join(PUBLIC_DIR, "index.html"), "rb") as f:
                return self.send_bytes(f.read(), "text/html; charset=utf-8")

        if method in ("GET", "HEAD") and path.startswith("/replays/"):
            import re as _re
            fname = os.path.basename(urllib.parse.unquote(path[len("/replays/"):]))
            if not _re.fullmatch(r"[A-Za-z0-9_.-]+\.(mp4|webm)", fname):
                return self.send_json({"error": "invalid"}, 400)
            fp = os.path.join(REPLAY_DIR, fname)
            if not os.path.isfile(fp):
                return self.send_json({"error": "replay not found"}, 404)
            total = os.path.getsize(fp)
            ctype = "video/mp4" if fname.lower().endswith(".mp4") else "video/webm"
            rng = self.headers.get("Range")
            start, end, status = 0, total - 1, 200
            if rng and rng.startswith("bytes="):
                m = _re.match(r"bytes=(\d*)-(\d*)", rng.strip())
                if m:
                    s_str, e_str = m.group(1), m.group(2)
                    if s_str and e_str:
                        start, end = int(s_str), min(int(e_str), total - 1)
                    elif s_str:
                        start = int(s_str)
                    elif e_str:
                        start = max(0, total - int(e_str))
                    if start > end or start >= total:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{total}")
                        self.end_headers()
                        return
                    status = 206
            length = max(0, end - start + 1)
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "public, max-age=3600")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.end_headers()
            if method == "HEAD":
                return
            try:
                with open(fp, "rb") as f:
                    f.seek(start)
                    rem = length
                    while rem > 0:
                        chunk = f.read(min(65536, rem))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        rem -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            return

        if method == "GET" and path == "/api/replays":
            import re as _re
            out = {}
            if os.path.isdir(REPLAY_DIR):
                for fn in sorted(os.listdir(REPLAY_DIR)):
                    m = _re.fullmatch(r"([A-Za-z0-9]+)_(P|Q)(\d+)\.(mp4|webm)", fn)
                    if not m:
                        continue
                    ev_code, kind, num = m.group(1).upper(), m.group(2).upper(), m.group(3)
                    key = num if kind == "Q" else f"P{num}"
                    fp = os.path.join(REPLAY_DIR, fn)
                    out.setdefault(ev_code, {})[key] = {
                        "url": f"/replays/{fn}",
                        "name": fn,
                        "bytes": os.path.getsize(fp),
                        "kind": kind,
                        "num": int(num),
                        "label": f"{kind}{num}",
                    }
            return self.send_json({"ok": True, "replays": out})

        if method == "GET" and path == "/api/replays/archive":
            if qs.get("run") == "1" and archive_replays.get_backup_dir():
                threading.Thread(target=archive_replays.sync_once, daemon=True).start()
                return self.send_json({"ok": True, "triggered": True, "status": archive_replays.get_last_status()})
            return self.send_json({"ok": True, "status": archive_replays.get_last_status()})

        if method == "GET" and path.startswith("/robots/"):
            fname = os.path.basename(urllib.parse.unquote(path[len("/robots/"):]))
            if not fname or fname.startswith("."):
                return self.send_json({"error": "invalid"}, 400)
            for folder in (ROBOT_UPLOAD_DIR, ROBOT_PUBLIC_DIR):
                fp = os.path.join(folder, fname)
                if os.path.isfile(fp):
                    ext = os.path.splitext(fname)[1].lower()
                    ctype = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(ext, "application/octet-stream")
                    with open(fp, "rb") as f:
                        return self.send_bytes(f.read(), ctype)
            return self.send_json({"error": "image not found"}, 404)

        if path == "/api/data":
            with state_lock:
                b, cfg = state["bundle"], state["config"]
                adv = state["advancement"]
            payload = {"config": cfg, "scouting": state["scouting"], "dossier": state["dossier"], "picklist": state["picklist"], "advancement": adv, **self.status_payload()}
            if qs.get("since") and qs["since"].replace(" ", "+") == b.get("updatedAt"):
                payload["changed"] = False
            else:
                payload["changed"] = True
                payload["bundle"] = b
            return self.send_json(payload)

        if path == "/api/advancement":
            if qs.get("refresh") == "1" and first_api.is_enabled():
                with state_lock:
                    season = state["config"]["season"]
                    codes = list(state["bundle"].get("events", {}).keys())
                refresh_advancement(season, force=True)
                updated_any = False
                for c in codes:
                    try:
                        off = first_api.fetch_event_official(c, season)
                    except Exception:
                        off = None
                    if off:
                        with state_lock:
                            if c in state["bundle"].get("events", {}):
                                state["bundle"]["events"][c]["official"] = off
                                updated_any = True
                if updated_any:
                    with state_lock:
                        state["bundle"]["updatedAt"] = now_iso()
                        save_json(DATA_PATH, state["bundle"])
            with state_lock:
                adv = state["advancement"]
            return self.send_json({"ok": True, "firstApiEnabled": first_api.is_enabled(), "advancement": adv})

        if path == "/api/status":
            with state_lock:
                payload = {"updatedAt": state["bundle"].get("updatedAt"), **self.status_payload()}
            return self.send_json(payload)

        if path == "/api/refresh":
            full = qs.get("full", "1") == "1"
            ok, msg = refresh(teams="all" if full else "none", note="手动刷新")
            return self.send_json({"ok": ok, "message": msg, **self.status_payload()}, 200 if ok else 409)

        if path == "/api/events/add":
            code = (qs.get("code") or "").strip().upper()
            if not code:
                return self.send_json({"ok": False, "message": "缺少赛事代码"}, 400)
            with state_lock:
                cfg = state["config"]
                season = cfg["season"]
            try:
                ev = get_json(f"/events/{season}/{code}")
            except Exception as exc:
                return self.send_json({"ok": False, "message": f"FTCScout 请求失败：{exc}"}, 502)
            if not ev:
                return self.send_json({"ok": False, "message": f"FTCScout 上没有 {season} 赛季的 {code}"}, 404)
            with state_lock:
                if code not in cfg["events"]:
                    cfg["events"].append(code)
                    save_json(CONFIG_PATH, cfg)
            refresh_async(codes=[code], teams="auto", note=f"添加赛事 {code}")
            return self.send_json({"ok": True, "message": f"已添加 {ev.get('name')}，正在拉取数据…", "event": ev})

        if path == "/api/events/remove":
            code = (qs.get("code") or "").strip().upper()
            with state_lock:
                cfg = state["config"]
                if code in cfg["events"]:
                    cfg["events"].remove(code)
                    save_json(CONFIG_PATH, cfg)
                    state["bundle"]["events"].pop(code, None)
                    state["bundle"]["updatedAt"] = now_iso()
                    save_json(DATA_PATH, state["bundle"])
            return self.send_json({"ok": True})

        if path == "/api/config/myteam":
            n = qs.get("team", "")
            if n.isdigit():
                with state_lock:
                    state["config"]["myTeam"] = int(n)
                    save_json(CONFIG_PATH, state["config"])
            return self.send_json({"ok": True, "config": state["config"]})

        if path == "/api/events/replay" and method == "POST":
            code = (qs.get("code") or "").strip().upper()
            if not code:
                return self.send_json({"ok": False, "message": "缺少赛事代码"}, 400)
            token = state["config"].get("scoutToken")
            if token and self.headers.get("X-Scout-Token") != token:
                return self.send_json({"ok": False, "message": "需要侦察口令"}, 403)
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(length, 10000)).decode("utf-8") or "{}")
            except Exception:
                return self.send_json({"ok": False, "message": "请求格式错误"}, 400)
            with state_lock:
                replays = state["config"].setdefault("eventReplays", {})
                lst = replays.setdefault(code, [])
                if qs.get("delete") == "1":
                    target_url = (body.get("url") or "").strip()
                    replays[code] = [x for x in lst if x.get("url") != target_url]
                else:
                    url = (body.get("url") or "").strip()
                    label = (body.get("label") or "斗鱼直播回放").strip()[:40]
                    if not (url.startswith("http://") or url.startswith("https://")):
                        return self.send_json({"ok": False, "message": "链接必须以 http:// 或 https:// 开头"}, 400)
                    if not any(x.get("url") == url for x in lst):
                        lst.append({"label": label, "url": url})
                save_json(CONFIG_PATH, state["config"])
            return self.send_json({"ok": True, "config": state["config"]})

        if path in ("/api/search/events", "/api/search/teams"):
            q = (qs.get("q") or "").strip()
            if len(q) < 2:
                return self.send_json({"results": []})
            season = state["config"]["season"]
            key = (path, q.lower())
            hit = search_cache.get(key)
            if hit and time.time() - hit[0] < 600:
                return self.send_json({"results": hit[1]})
            try:
                if path.endswith("events"):
                    res = get_json(f"/events/search/{season}?searchText={urllib.parse.quote(q)}&limit=40") or []
                    res.sort(key=lambda e: e.get("start") or "")
                else:
                    res = []
                    if q.isdigit():
                        t = get_json(f"/teams/{q}")
                        if t:
                            res.append(t)
                    res += [t for t in (get_json(f"/teams/search?searchText={urllib.parse.quote(q)}&limit=20") or []) if not res or t.get("number") != res[0].get("number")]
                search_cache[key] = (time.time(), res)
                return self.send_json({"results": res})
            except Exception as exc:
                return self.send_json({"results": [], "error": str(exc)}, 502)

        if path.startswith("/api/picklist/") and method == "POST":
            parts = path.strip("/").split("/")
            code = parts[2].upper() if len(parts) > 2 else ""
            num = parts[3] if len(parts) > 3 else ""
            if not code or not num.isdigit():
                return self.send_json({"ok": False, "message": "invalid picklist target"}, 400)
            token = state["config"].get("scoutToken")
            if token and self.headers.get("X-Scout-Token") != token:
                return self.send_json({"ok": False, "message": "需要侦察口令"}, 403)
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(length, 10000)).decode("utf-8") or "{}")
            except Exception:
                return self.send_json({"ok": False, "message": "请求格式错误"}, 400)
            with state_lock:
                ev_map = state["picklist"].setdefault(code, {})
                cur = ev_map.setdefault(num, {"tag": "", "picked": False, "note": ""})
                if "tag" in body and body["tag"] in ("", "first", "backup", "avoid"):
                    cur["tag"] = body["tag"]
                if "picked" in body:
                    cur["picked"] = bool(body["picked"])
                if "note" in body and isinstance(body["note"], str):
                    cur["note"] = body["note"].strip()[:200]
                cur["ts"] = now_iso()
                save_json(PICKLIST_PATH, state["picklist"])
                state["bundle"]["updatedAt"] = now_iso()
            return self.send_json({"ok": True, "picklist": state["picklist"]})

        if path.startswith("/api/pitcheck/") and method == "POST":
            parts = path.strip("/").split("/")
            num = parts[2] if len(parts) > 2 else ""
            if not num.isdigit():
                return self.send_json({"ok": False, "message": "invalid team"}, 400)
            token = state["config"].get("scoutToken")
            if token and self.headers.get("X-Scout-Token") != token:
                return self.send_json({"ok": False, "message": "需要侦察口令"}, 403)
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(length, 10000)).decode("utf-8") or "{}")
            except Exception:
                return self.send_json({"ok": False, "message": "请求格式错误"}, 400)
            allowed = {"drivers", "turret", "autoAim", "flower", "autoBalls", "note", "done"}
            with state_lock:
                teams_map = state["dossier"].setdefault("teams", {})
                td = teams_map.setdefault(num, {"photos": []})
                pc = td.setdefault("pitCheck", {})
                for k, v in body.items():
                    if k not in allowed:
                        continue
                    if k == "done":
                        pc["done"] = bool(v)
                    elif isinstance(v, str):
                        pc[k] = v.strip()[:200]
                pc["updatedAt"] = now_iso()
                save_json(DOSSIER_PATH, state["dossier"])
                state["bundle"]["updatedAt"] = now_iso()
            return self.send_json({"ok": True, "dossier": state["dossier"]})

        if path.startswith("/api/robot-photo/") and method == "POST":
            import base64
            parts = path.strip("/").split("/")
            num = parts[2] if len(parts) > 2 else ""
            if not num.isdigit():
                return self.send_json({"ok": False, "message": "invalid team"}, 400)
            token = state["config"].get("scoutToken")
            if token and self.headers.get("X-Scout-Token") != token:
                return self.send_json({"ok": False, "message": "需要侦察口令"}, 403)
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length > 6_000_000:
                    return self.send_json({"ok": False, "message": "图片过大（请小于 4MB）"}, 413)
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except Exception:
                return self.send_json({"ok": False, "message": "请求格式错误"}, 400)
            with state_lock:
                teams_map = state["dossier"].setdefault("teams", {})
                td = teams_map.setdefault(num, {"photos": []})
                photos = td.setdefault("photos", [])
                if len(parts) > 3 and parts[3] == "delete":
                    target = (body.get("url") or "").strip()
                    td["photos"] = [x for x in photos if x.get("url") != target]
                else:
                    data_url = body.get("dataUrl") or ""
                    caption = (body.get("caption") or f"#{num} 赛场实拍").strip()[:80]
                    if ";base64," not in data_url or not data_url.startswith("data:image/"):
                        return self.send_json({"ok": False, "message": "无效的图片数据"}, 400)
                    hdr, b64 = data_url.split(";base64,", 1)
                    ext = ".png" if "png" in hdr else ".webp" if "webp" in hdr else ".jpg"
                    raw = base64.b64decode(b64)
                    os.makedirs(ROBOT_UPLOAD_DIR, exist_ok=True)
                    fname = f"{num}_{int(time.time())}{ext}"
                    with open(os.path.join(ROBOT_UPLOAD_DIR, fname), "wb") as f:
                        f.write(raw)
                    photos.insert(0, {"url": f"/robots/{fname}", "caption": caption, "season": f"{state['config']['season']}-{str(state['config']['season']+1)[-2:]}", "uploaded": True})
                save_json(DOSSIER_PATH, state["dossier"])
                state["bundle"]["updatedAt"] = now_iso()
            return self.send_json({"ok": True, "dossier": state["dossier"]})

        if path.startswith("/api/scout/") and method == "POST":
            parts = path.strip("/").split("/")
            num = parts[2] if len(parts) > 2 else ""
            if not num.isdigit():
                return self.send_json({"ok": False, "message": "invalid team"}, 400)
            token = state["config"].get("scoutToken")
            if token and self.headers.get("X-Scout-Token") != token:
                return self.send_json({"ok": False, "message": "侦察口令错误（config.json 中的 scoutToken）"}, 403)
            with state_lock:
                lst = state["scouting"].setdefault(num, [])
                if len(parts) > 3 and parts[3] == "delete":
                    state["scouting"][num] = [e for e in lst if e.get("id") != qs.get("id")]
                else:
                    try:
                        length = int(self.headers.get("Content-Length") or 0)
                        entry = json.loads(self.rfile.read(min(length, 20000)).decode("utf-8") or "{}")
                    except Exception:
                        return self.send_json({"ok": False, "message": "bad json"}, 400)
                    allowed = {"intakeType", "intakeSpeed", "shooterType", "accuracy", "drivetrain", "autoRating", "autoDesc",
                               "defenseRating", "antiDefense", "reliabilityRating", "driverSkill", "role", "source", "author", "notes"}
                    entry = {k: v for k, v in entry.items() if k in allowed}
                    for k, v in list(entry.items()):
                        if isinstance(v, str):
                            entry[k] = v[:1000]
                    entry["id"] = f"{int(time.time() * 1000)}"
                    entry["ts"] = now_iso()
                    lst.append(entry)
                save_json(SCOUT_PATH, state["scouting"])
                recompute_analysis(state["bundle"])
                state["bundle"]["updatedAt"] = now_iso()
            return self.send_json({"ok": True, "scouting": state["scouting"].get(num, [])})

        if path.startswith("/api/team/"):
            num = path.rsplit("/", 1)[-1]
            if not num.isdigit():
                return self.send_json({"error": "invalid team"}, 400)
            with state_lock:
                existing = state["bundle"]["teams"].get(num)
                season = state["config"]["season"]
            if existing and qs.get("live") != "1":
                return self.send_json({"team": existing, "live": False})
            try:
                prof = fetch_team(int(num), season, existing, force_info=True)
            except Exception as exc:
                return self.send_json({"error": str(exc)}, 502)
            if not prof.get("info"):
                return self.send_json({"error": f"FTCScout 上找不到队伍 {num}"}, 404)
            with state_lock:
                if existing is not None:   # only persist teams that belong to tracked events
                    state["bundle"]["teams"][num] = prof
            return self.send_json({"team": prof, "live": True})

        if path == "/api/download/playbook":
            try:
                import generate_playbook
                with state_lock:
                    b, cfg, sc, dos = state["bundle"], dict(state["config"]), dict(state["scouting"]), dict(state["dossier"])
                code = (qs.get("event") or "").strip().upper()
                if not code or code == "ALL" or code not in b["events"]:
                    code = next((c for c in cfg["events"] if c in b["events"]), None)
                if not code:
                    return self.send_json({"error": "没有可用赛事"}, 404)
                team_str = qs.get("team") or str(cfg.get("myTeam") or 38361)
                team_num = int(team_str) if team_str.isdigit() else int(cfg.get("myTeam") or 38361)
                fd, tmp = tempfile.mkstemp(suffix=".docx")
                os.close(fd)
                generate_playbook.build(b, cfg, sc, code, team_num, tmp, dossier=dos)
                with open(tmp, "rb") as f:
                    data = f.read()
                os.remove(tmp)
                name = f"FTC_{team_num}_{code}_简洁作战清单_{dt.date.today():%m%d}.docx"
                return self.send_bytes(data, "application/vnd.openxmlformats-officedocument.wordprocessingml.document", name)
            except Exception as exc:
                return self.send_json({"error": f"生成作战清单失败：{exc}"}, 500)

        if path == "/api/download/word":
            try:
                import generate_word
                with state_lock:
                    b, cfg = state["bundle"], dict(state["config"])
                fd, tmp = tempfile.mkstemp(suffix=".docx")
                os.close(fd)
                generate_word.build(b, cfg, tmp)
                with open(tmp, "rb") as f:
                    data = f.read()
                os.remove(tmp)
                name = f"FTC_{cfg['season']}_{'_'.join(cfg['events'])}_榜单报告_{dt.date.today():%m%d}.docx"
                return self.send_bytes(data, "application/vnd.openxmlformats-officedocument.wordprocessingml.document", name)
            except Exception as exc:
                return self.send_json({"error": f"生成 Word 失败：{exc}"}, 500)

        return self.send_json({"error": "not found"}, 404)

    def do_GET(self):
        self.route("GET")

    def do_HEAD(self):
        self.route("HEAD")

    def do_POST(self):
        self.route("POST")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()


def _find_ssl_files(cert_arg, key_arg):
    if cert_arg and key_arg and os.path.isfile(cert_arg) and os.path.isfile(key_arg):
        return cert_arg, key_arg
    if os.path.isdir(CERTS_DIR):
        c1, k1 = os.path.join(CERTS_DIR, "fullchain.pem"), os.path.join(CERTS_DIR, "privkey.pem")
        if os.path.isfile(c1) and os.path.isfile(k1):
            return c1, k1
        pems = sorted(glob.glob(os.path.join(CERTS_DIR, "*.pem")) + glob.glob(os.path.join(CERTS_DIR, "*.crt")))
        keys = sorted(glob.glob(os.path.join(CERTS_DIR, "*.key")))
        if pems and keys:
            return pems[0], keys[0]
    return None, None


class ReusableHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def main():
    ap = argparse.ArgumentParser(description="FTC live leaderboard (FTCScout API)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8361)
    ap.add_argument("--ssl-port", type=int, default=8443)
    ap.add_argument("--ssl-cert", default="")
    ap.add_argument("--ssl-key", default="")
    ap.add_argument("--open", action="store_true", help="Automatically open http://localhost:<port> in default browser")
    args = ap.parse_args()

    os.makedirs(os.path.join(BASE_DIR, "data"), exist_ok=True)
    cfg = load_json(CONFIG_PATH, None)
    if not cfg:
        cfg = dict(DEFAULT_CONFIG)
        save_json(CONFIG_PATH, cfg)
    state["config"] = cfg
    state["bundle"] = migrate_bundle(load_json(DATA_PATH, {}))
    for w in state["bundle"]["events"].values():
        w["meta"] = event_status(w)
    state["bundle"].setdefault("updatedAt", None)
    state["bundle"]["season"] = cfg["season"]
    state["scouting"] = load_json(SCOUT_PATH, {})
    state["dossier"] = load_json(DOSSIER_PATH, {"teams": {}})
    state["picklist"] = load_json(PICKLIST_PATH, {})
    state["advancement"] = load_json(ADV_PATH, None)
    recompute_analysis(state["bundle"])

    threading.Thread(target=poller, daemon=True).start()

    cert_file, key_file = _find_ssl_files(args.ssl_cert, args.ssl_key) if args.ssl_port > 0 else (None, None)
    if cert_file and key_file:
        try:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=cert_file, keyfile=key_file)
            https_srv = ReusableHTTPServer((args.host, args.ssl_port), Handler)
            https_srv.socket = ctx.wrap_socket(https_srv.socket, server_side=True)
            threading.Thread(target=https_srv.serve_forever, daemon=True).start()
            print(f"FTC leaderboard HTTPS on https://localhost:{args.ssl_port}  (cert: {os.path.basename(cert_file)})")
        except Exception as exc:
            print(f"HTTPS startup skipped ({exc}); continuing with HTTP only.")

    try:
        srv = ReusableHTTPServer((args.host, args.port), Handler)
    except OSError as exc:
        print(f"Port {args.port} is already in use ({exc}). Try: python server.py --port 8362", flush=True)
        raise SystemExit(1)

    lan_note = "  (accessible on LAN)" if args.host == "0.0.0.0" else ""
    api_note = "enabled" if first_api.is_enabled() else "disabled"
    print(f"FTC leaderboard on http://localhost:{args.port}  (http://127.0.0.1:{args.port}){lan_note}  events: {', '.join(cfg['events'])}  |  FIRST API: {api_note}", flush=True)
    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(f"http://localhost:{args.port}")).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
