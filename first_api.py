"""Optional FIRST Official FTC Events API v2.0 client.

Reads credentials strictly from environment variables or a local git-ignored
.env file (FTC_API_USER / FTC_API_KEY / FTC_CHAMP_CODE). Never logs, raises, or
returns credentials. When credentials are absent, every public function cleanly
returns None so the server continues running solely on FTCScout.
"""
import base64
import datetime as dt
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")
API_BASE = "https://ftc-api.firstinspires.org"

_local = threading.local()
_rate_lock = threading.Lock()
_rate_state = {"next": 0.0}
_sem = threading.Semaphore(3)
MIN_INTERVAL = 0.2


def _now_iso():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _load_env_file(path=ENV_PATH):
    vals = {}
    if not os.path.isfile(path):
        return vals
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k:
                    vals[k] = v
    except Exception:
        pass
    return vals


def get_credentials():
    env_file = _load_env_file()
    user = (os.environ.get("FTC_API_USER") or env_file.get("FTC_API_USER") or "").strip()
    key = (os.environ.get("FTC_API_KEY") or env_file.get("FTC_API_KEY") or "").strip()
    champ = (os.environ.get("FTC_CHAMP_CODE") or env_file.get("FTC_CHAMP_CODE") or "CNCMP").strip().upper()
    return user, key, champ or "CNCMP"


def is_enabled():
    user, key, _ = get_credentials()
    return bool(user and key)


def _session(user, key):
    s = getattr(_local, "s", None)
    token = base64.b64encode(f"{user}:{key}".encode("utf-8")).decode("ascii")
    if s is None or getattr(_local, "tok", None) != token:
        s = requests.Session()
        s.headers.update({
            "Authorization": f"Basic {token}",
            "Accept": "application/json",
            "User-Agent": "FTC-Leaderboard/2.1",
        })
        _local.s = s
        _local.tok = token
    return s


def _throttle():
    with _rate_lock:
        t = time.time()
        wait = _rate_state["next"] - t
        _rate_state["next"] = max(t, _rate_state["next"]) + MIN_INTERVAL
    if wait > 0:
        time.sleep(wait)


def get_json(path, timeout=15, retries=3):
    user, key, _ = get_credentials()
    if not (user and key):
        return None
    last_err = None
    for i in range(retries + 1):
        try:
            with _sem:
                _throttle()
                r = _session(user, key).get(API_BASE + path, timeout=timeout)
            if r.status_code in (204, 304, 404):
                return None
            if r.status_code == 429:
                delay = float(r.headers.get("Retry-After") or 2 * (i + 1))
                with _rate_lock:
                    _rate_state["next"] = max(_rate_state["next"], time.time() + delay)
                last_err = RuntimeError("FIRST API 429 Too Many Requests")
                continue
            if r.status_code in (401, 403):
                raise RuntimeError(f"FIRST API auth failed (HTTP {r.status_code})")
            r.raise_for_status()
            if not r.text.strip():
                return None
            return r.json()
        except RuntimeError:
            raise
        except Exception as exc:
            last_err = RuntimeError(f"FIRST API request failed ({type(exc).__name__})")
            time.sleep(0.6 * (i + 1))
    raise last_err


def _safe_get(path):
    try:
        return get_json(path)
    except Exception:
        return None


def fetch_event_official(code, season):
    if not is_enabled():
        return None
    code = code.strip().upper()
    with ThreadPoolExecutor(3) as ex:
        f_adv = ex.submit(_safe_get, f"/v2.0/{season}/advancement/{code}")
        f_pts = ex.submit(_safe_get, f"/v2.0/{season}/advancement/{code}/points")
        f_all = ex.submit(_safe_get, f"/v2.0/{season}/alliances/{code}")
        adv = f_adv.result()
        pts = f_pts.result()
        allc = f_all.result()
    if adv is None and pts is None and allc is None:
        return None
    return {
        "advancement": adv,
        "points": pts,
        "alliances": allc,
        "fetchedAt": _now_iso(),
    }


def fetch_championship_overview(season, champ_code=None):
    if not is_enabled():
        return None
    _, _, default_champ = get_credentials()
    champ_code = (champ_code or default_champ or "CNCMP").strip().upper()

    with ThreadPoolExecutor(3) as ex:
        f_ev = ex.submit(get_json, f"/v2.0/{season}/events?eventCode={champ_code}")
        f_tm = ex.submit(get_json, f"/v2.0/{season}/teams?eventCode={champ_code}")
        f_src = ex.submit(get_json, f"/v2.0/{season}/advancement/{champ_code}/source")
        ev_res = f_ev.result()
        tm_res = f_tm.result()
        src_res = f_src.result()

    ev_list = (ev_res or {}).get("events") or []
    ev_raw = ev_list[0] if ev_list else {}
    championship = {
        "code": ev_raw.get("code") or champ_code,
        "name": ev_raw.get("name") or champ_code,
        "dateStart": ev_raw.get("dateStart"),
        "dateEnd": ev_raw.get("dateEnd"),
        "venue": ev_raw.get("venue"),
        "address": ev_raw.get("address"),
        "city": ev_raw.get("city"),
        "stateprov": ev_raw.get("stateprov"),
        "published": bool(ev_raw.get("published")),
    } if ev_raw else {"code": champ_code, "name": champ_code, "published": False}

    roster_set = set()
    tm_payload = tm_res or {}
    for t in tm_payload.get("teams") or []:
        if t.get("teamNumber") is not None:
            roster_set.add(int(t["teamNumber"]))
    page_total = int(tm_payload.get("pageTotal") or 0)
    if page_total > 1:
        for pg in range(2, page_total + 1):
            more = _safe_get(f"/v2.0/{season}/teams?eventCode={champ_code}&page={pg}") or {}
            for t in more.get("teams") or []:
                if t.get("teamNumber") is not None:
                    roster_set.add(int(t["teamNumber"]))
    roster_teams = sorted(roster_set)

    sources = []
    team_adv_source = {}
    raw_adv_count = 0
    total_slots = 0

    src_list = src_res if isinstance(src_res, list) else []
    for s in src_list:
        ev_code = s.get("advancedFrom")
        if not ev_code:
            continue
        slots = int(s.get("slots") or 0)
        adv_items = s.get("advancement") or []
        advancing = []
        declined = []
        for x in adv_items:
            tn = x.get("team")
            if tn is None:
                continue
            tn_int = int(tn)
            if x.get("declined"):
                declined.append(tn_int)
            elif x.get("status") == "FIRST":
                advancing.append(tn_int)
                team_adv_source.setdefault(str(tn_int), []).append({
                    "event": ev_code,
                    "slot": x.get("slot"),
                    "criteria": x.get("criteria"),
                })
        raw_adv_count += len(advancing)
        total_slots += slots
        sources.append({
            "eventCode": ev_code,
            "slots": slots,
            "advancing": advancing,
            "declined": declined,
            "raw": adv_items,
        })

    return {
        "season": season,
        "champCode": champ_code,
        "championship": championship,
        "rosterTeams": roster_teams,
        "rosterCount": len(roster_teams),
        "sources": sources,
        "teamAdvSource": team_adv_source,
        "uniqueAdvancedTeams": sorted(int(k) for k in team_adv_source),
        "rawAdvancedCount": raw_adv_count,
        "totalSlots": total_slots,
        "fetchedAt": _now_iso(),
    }
