import os
import re
import shutil
from datetime import datetime, timedelta
from typing import Any, Dict

from module.logger import logger

RE_DATED_LOG = re.compile(r"^(\d{4}-\d{2}-\d{2})_.*\.txt$")


def _dir_size(path: str) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for fn in files:
            fp = os.path.join(root, fn)
            try:
                total += os.path.getsize(fp)
            except OSError:
                pass
    return total


def get_log_storage_stats(log_dir: str = "./log") -> Dict[str, Any]:
    """
    Collect current disk usage and item counts for log/*.txt and log/error/*.
    """
    log_files = 0
    log_bytes = 0
    error_dirs = 0
    error_bytes = 0

    if os.path.isdir(log_dir):
        try:
            for entry in os.scandir(log_dir):
                if entry.is_file() and entry.name.endswith(".txt"):
                    log_files += 1
                    try:
                        log_bytes += entry.stat().st_size
                    except OSError:
                        pass
        except OSError:
            pass

    err_root = os.path.join(log_dir, "error")
    if os.path.isdir(err_root):
        try:
            for entry in os.scandir(err_root):
                if entry.is_dir():
                    error_dirs += 1
                    error_bytes += _dir_size(entry.path)
        except OSError:
            pass

    return {
        "log_files": log_files,
        "log_bytes": log_bytes,
        "error_dirs": error_dirs,
        "error_bytes": error_bytes,
        "total_bytes": log_bytes + error_bytes,
    }


def cleanup_old_logs(
    log_dir: str = "./log",
    keep_log_days: int = 14,
    keep_error_count: int = 30,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Remove old dated text logs (> keep_log_days old, never touching today's logs)
    and trim log/error/* folders down to the newest `keep_error_count` directories.
    """
    keep_log_days = max(1, int(keep_log_days))
    keep_error_count = max(1, int(keep_error_count))

    today = datetime.now().date()
    cutoff_date = today - timedelta(days=keep_log_days)

    deleted_logs = 0
    deleted_errors = 0
    freed_bytes = 0

    if os.path.isdir(log_dir):
        try:
            for entry in os.scandir(log_dir):
                if not entry.is_file():
                    continue
                m = RE_DATED_LOG.match(entry.name)
                if not m:
                    continue
                try:
                    file_date = datetime.strptime(m.group(1), "%Y-%m-%d").date()
                except ValueError:
                    continue
                if file_date >= today or file_date >= cutoff_date:
                    continue
                try:
                    sz = entry.stat().st_size
                except OSError:
                    sz = 0
                if not dry_run:
                    try:
                        os.remove(entry.path)
                    except OSError:
                        continue
                deleted_logs += 1
                freed_bytes += sz
        except OSError:
            pass

    err_root = os.path.join(log_dir, "error")
    if os.path.isdir(err_root):
        try:
            dirs = [e for e in os.scandir(err_root) if e.is_dir()]
            # Sort newest first by modification time, breaking ties by folder name descending
            dirs.sort(key=lambda e: (e.stat().st_mtime, e.name), reverse=True)
            for stale in dirs[keep_error_count:]:
                sz = _dir_size(stale.path)
                if not dry_run:
                    shutil.rmtree(stale.path, ignore_errors=True)
                deleted_errors += 1
                freed_bytes += sz
        except OSError:
            pass

    if (deleted_logs or deleted_errors) and not dry_run:
        logger.info(
            f"Log maintenance cleaned {deleted_logs} old log(s) and {deleted_errors} error folder(s), "
            f"freed {freed_bytes / (1024 * 1024):.2f} MB"
        )

    stats = get_log_storage_stats(log_dir)
    stats.update({
        "deleted_logs": deleted_logs,
        "deleted_errors": deleted_errors,
        "freed_bytes": freed_bytes,
        "dry_run": dry_run,
    })
    return stats
