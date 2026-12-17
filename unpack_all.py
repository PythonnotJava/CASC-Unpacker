r"""Unpack the whole Warcraft III Reforged CASC store to normal files.

    python unpack_all.py                 # everything -> CASC\extracted
    python unpack_all.py --limit 200     # only the first 200 unique files (test)
    python unpack_all.py --workers 8 --out D:\wc3ext

Layout:  <out>/War3.w3mod:<path>  ->  <out>/War3.w3mod/<path>
Entries that share the same content key become hard links (no extra space).
Already-written files are skipped, so the job can be re-run to resume.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from multiprocessing import Pool

INSTALL = r"D:\Battle\Warcraft III"
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(HERE, "extracted")
PROGRESS = os.path.join(HERE, "unpack_progress.json")

_BAD = '<>:"|?*'


def sanitize(part: str) -> str:
    out = "".join("_" if (c in _BAD or ord(c) < 32) else c for c in part)
    return out.rstrip(" .") or "_"


def target(out_root: str, path: str) -> str:
    p = path.replace("\\", "/").replace(":", "/")
    parts = [sanitize(x) for x in p.split("/") if x and x not in (".", "..")]
    return os.path.join(out_root, *parts)


def _lp(p: str) -> str:
    """long-path helper (Windows)."""
    p = os.path.abspath(p)
    if os.name == "nt" and len(p) >= 240 and not p.startswith("\\\\?\\"):
        return "\\\\?\\" + p
    return p


def _read(storage, path):
    return storage.read(path)


# --------------------------------------------------------------------------
_storage = None


def _init():
    global _storage
    from wc3files import casc
    _storage = casc.CascStorage()
    _storage.open(INSTALL)


def _work(batch):
    """batch = [(content_key, [paths...]), ...] -> (files, bytes, errors)"""
    written = 0
    total = 0
    errors = []
    for _ckey, paths in batch:
        primary = None
        for p in paths:
            dst = target(_OUT, p)
            if os.path.exists(_lp(dst)):
                if primary is None:
                    primary = dst
                written += 1
                continue
            if primary is None:
                try:
                    data = _read(_storage, p)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{p}: {e}")
                    continue
                try:
                    os.makedirs(_lp(os.path.dirname(dst)), exist_ok=True)
                    with open(_lp(dst), "wb") as fh:
                        fh.write(data)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{p}: {e}")
                    continue
                primary = dst
                written += 1
                total += len(data)
            else:
                try:
                    os.makedirs(_lp(os.path.dirname(dst)), exist_ok=True)
                    try:
                        os.link(_lp(primary), _lp(dst))
                    except OSError:
                        with open(_lp(dst), "wb") as fh, open(_lp(primary), "rb") as src:
                            fh.write(src.read())
                    written += 1
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{p}: {e}")
    return written, total, errors


_OUT = DEFAULT_OUT


def _init_worker(out_root):
    global _OUT
    _OUT = out_root
    _init()


def write_progress(obj):
    """atomic-ish progress write; never let it kill the job."""
    try:
        tmp = PROGRESS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh)
        os.replace(tmp, PROGRESS)
    except OSError:
        pass


def build_tasks(limit=None):
    from wc3files import casc
    s = casc.CascStorage()
    s.open(INSTALL)
    by_ckey = {}
    for e in s.files():
        by_ckey.setdefault(e.content_key, []).append(e.path)
    tasks = [(ck, ps) for ck, ps in by_ckey.items()]
    # biggest first keeps workers evenly busy at the end
    if limit:
        tasks = tasks[:limit]
    return tasks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--workers", type=int, default=min(8, (os.cpu_count() or 4) - 1))
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    out_root = os.path.abspath(args.out)
    os.makedirs(out_root, exist_ok=True)

    t0 = time.time()
    tasks = build_tasks(args.limit or None)
    total_files = sum(len(p) for _, p in tasks)
    print(f"{len(tasks)} unique contents / {total_files} files -> {out_root}", flush=True)

    done_files = 0
    done_bytes = 0
    errors = []
    chunk = 40
    batches = [tasks[i:i + chunk] for i in range(0, len(tasks), chunk)]
    last = time.time()

    with Pool(args.workers, initializer=_init_worker, initargs=(out_root,)) as pool:
        for i, (files, nbytes, errs) in enumerate(pool.imap_unordered(_work, batches)):
            done_files += files
            done_bytes += nbytes
            errors.extend(errs)
            now = time.time()
            if now - last > 5 or i == len(batches) - 1:
                last = now
                prog = {
                    "done_files": done_files, "total_files": total_files,
                    "done_gb": round(done_bytes / 1e9, 2), "batches": i + 1,
                    "batches_total": len(batches), "errors": len(errors),
                    "elapsed_s": round(now - t0, 1), "out": out_root,
                    "finished": i == len(batches) - 1,
                }
                write_progress(prog)
                print(json.dumps(prog), flush=True)

    write_progress({"done_files": done_files, "total_files": total_files,
                    "done_gb": round(done_bytes / 1e9, 2), "errors": len(errors),
                    "elapsed_s": round(time.time() - t0, 1), "out": out_root,
                    "finished": True})
    print("DONE", done_files, "files", round(done_bytes / 1e9, 2), "GB,", len(errors), "errors",
          f"in {time.time() - t0:.0f}s", flush=True)
    if errors:
        with open(os.path.join(HERE, "unpack_errors.txt"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(errors[:5000]))


if __name__ == "__main__":
    main()
