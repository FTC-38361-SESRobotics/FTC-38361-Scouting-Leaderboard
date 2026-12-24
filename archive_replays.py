"""Optional incremental backup/archiver for local match replay videos.

Downloads always stay in data/replays/ first. When FTC_REPLAY_BACKUP_DIR is set
(in environment or local git-ignored .env) and the target drive is currently
mounted, this module copies new or changed video files to that folder without
ever deleting or moving files from data/replays/.

Each file is copied to <dest>.part, verified by exact byte size, and atomically
renamed into place so a sudden USB disconnect cannot leave a corrupt MP4.
"""
import argparse
import json
import os
import shutil
import threading
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SRC = os.path.join(BASE_DIR, "data", "replays")
ENV_PATH = os.path.join(BASE_DIR, ".env")
VIDEO_EXTS = (".mp4", ".webm", ".mkv", ".mov")
MIN_FREE_BYTES = 200 * 1024 * 1024  # keep >= 200 MB headroom

_sync_lock = threading.Lock()
_last_result = {
    "configured": False,
    "mounted": False,
    "copied": 0,
    "skipped": 0,
    "errors": [],
    "ts": None,
}


def _load_env_value(key, path=ENV_PATH):
    val = os.environ.get(key)
    if val is not None:
        return val.strip().strip('"').strip("'")
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == key:
                    return v.strip().strip('"').strip("'")
    except Exception:
        pass
    return ""


def get_backup_dir(override=None):
    if override:
        return override.strip()
    return _load_env_value("FTC_REPLAY_BACKUP_DIR")


def _drive_ready(dest_dir):
    if not dest_dir:
        return False
    drive, _ = os.path.splitdrive(dest_dir)
    if drive:
        root = drive + os.sep
        return os.path.isdir(root)
    parent = os.path.dirname(os.path.abspath(dest_dir))
    return os.path.isdir(parent)


def get_last_status():
    dest = get_backup_dir()
    out = dict(_last_result)
    out["configured"] = bool(dest)
    out["mounted"] = _drive_ready(dest) if dest else False
    return out


def sync_once(src_dir=DEFAULT_SRC, dest_dir=None, dry_run=False, verbose=False):
    dest = get_backup_dir(dest_dir)
    if not dest:
        res = {"ok": True, "configured": False, "mounted": False, "copied": 0, "skipped": 0, "bytesCopied": 0, "errors": [], "note": "FTC_REPLAY_BACKUP_DIR not set"}
        _last_result.update({k: res[k] for k in ("configured", "mounted", "copied", "skipped", "errors")})
        _last_result["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        return res

    if not _drive_ready(dest):
        res = {"ok": True, "configured": True, "mounted": False, "copied": 0, "skipped": 0, "bytesCopied": 0, "errors": [], "note": "backup drive not connected"}
        _last_result.update({k: res[k] for k in ("configured", "mounted", "copied", "skipped", "errors")})
        _last_result["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        return res

    if not os.path.isdir(src_dir):
        res = {"ok": True, "configured": True, "mounted": True, "copied": 0, "skipped": 0, "bytesCopied": 0, "errors": [], "note": "source replays folder missing"}
        return res

    if not _sync_lock.acquire(blocking=False):
        return {"ok": True, "configured": True, "mounted": True, "busy": True, "copied": 0, "skipped": 0, "bytesCopied": 0, "errors": []}

    copied = 0
    skipped = 0
    bytes_copied = 0
    errors = []
    try:
        if not dry_run:
            os.makedirs(dest, exist_ok=True)
        files = sorted(
            fn for fn in os.listdir(src_dir)
            if fn.lower().endswith(VIDEO_EXTS) and os.path.isfile(os.path.join(src_dir, fn))
        )
        for fn in files:
            src_path = os.path.join(src_dir, fn)
            dst_path = os.path.join(dest, fn)
            part_path = dst_path + ".part"
            try:
                src_size = os.path.getsize(src_path)
            except OSError as exc:
                errors.append(f"{fn}: {type(exc).__name__}")
                continue

            if os.path.isfile(dst_path):
                try:
                    if os.path.getsize(dst_path) == src_size:
                        skipped += 1
                        continue
                except OSError:
                    pass

            if not _drive_ready(dest):
                errors.append("backup drive disconnected mid-sync")
                break

            try:
                free = shutil.disk_usage(dest if os.path.isdir(dest) else os.path.splitdrive(dest)[0] + os.sep).free
                if free < src_size + MIN_FREE_BYTES:
                    errors.append(f"{fn}: insufficient free space on backup drive")
                    break
            except OSError:
                errors.append("backup drive disconnected")
                break

            if dry_run:
                copied += 1
                bytes_copied += src_size
                if verbose:
                    print(f"[DRY-RUN] would copy {fn} ({src_size / 1024 / 1024:.2f} MB)")
                continue

            try:
                if verbose:
                    print(f"Copying {fn} ({src_size / 1024 / 1024:.2f} MB)...", flush=True)
                shutil.copy2(src_path, part_path)
                if os.path.getsize(part_path) != src_size:
                    raise IOError("size mismatch after copy")
                os.replace(part_path, dst_path)
                copied += 1
                bytes_copied += src_size
            except Exception as exc:
                errors.append(f"{fn}: {type(exc).__name__}")
                try:
                    if os.path.exists(part_path):
                        os.remove(part_path)
                except OSError:
                    pass
                if not _drive_ready(dest):
                    break

        res = {
            "ok": len(errors) == 0,
            "configured": True,
            "mounted": _drive_ready(dest),
            "copied": copied,
            "skipped": skipped,
            "bytesCopied": bytes_copied,
            "errors": errors,
        }
        _last_result.update({k: res[k] for k in ("configured", "mounted", "copied", "skipped", "errors")})
        _last_result["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        return res
    finally:
        _sync_lock.release()


def main():
    ap = argparse.ArgumentParser(description="Incrementally copy local replays to an optional external backup drive.")
    ap.add_argument("--src", default=DEFAULT_SRC, help="Source replays directory (default: data/replays)")
    ap.add_argument("--dest", default="", help="Destination folder (overrides FTC_REPLAY_BACKUP_DIR)")
    ap.add_argument("--dry-run", action="store_true", help="List files that would be copied without writing")
    ap.add_argument("--watch", action="store_true", help="Keep running and check every --interval seconds")
    ap.add_argument("--interval", type=int, default=30, help="Polling interval in seconds for --watch")
    ap.add_argument("--json", action="store_true", help="Output result as JSON")
    args = ap.parse_args()

    if args.watch:
        print(f"Watching {args.src} -> backup every {max(5, args.interval)}s (originals remain intact).", flush=True)
        while True:
            res = sync_once(args.src, args.dest or None, dry_run=args.dry_run, verbose=not args.json)
            if args.json:
                print(json.dumps(res, ensure_ascii=False), flush=True)
            elif res.get("copied") or res.get("errors"):
                print(f"copied={res['copied']} skipped={res['skipped']} errors={len(res['errors'])}", flush=True)
            time.sleep(max(5, args.interval))
    else:
        res = sync_once(args.src, args.dest or None, dry_run=args.dry_run, verbose=not args.json)
        if args.json:
            print(json.dumps(res, ensure_ascii=False))
        else:
            if not res["configured"]:
                print("FTC_REPLAY_BACKUP_DIR is not configured; nothing copied.")
            elif not res["mounted"]:
                print("Backup drive is not connected; skipping archive (originals stay in data/replays/).")
            else:
                mb = res["bytesCopied"] / 1024 / 1024
                print(f"Done: copied={res['copied']} ({mb:.2f} MB), skipped={res['skipped']}, errors={len(res['errors'])}")
                for e in res["errors"]:
                    print("  ERR:", e)


if __name__ == "__main__":
    main()
