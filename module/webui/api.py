import asyncio
import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from rich.console import Console
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from module.config.config import AzurLaneConfig
from module.config.deep import deep_get, deep_iter, deep_set
from module.config.utils import (
    alas_instance,
    dict_to_kv,
    filepath_args,
    filepath_config,
    filepath_i18n,
    read_file,
)
from module.logger import logger
from module.notify import handle_notify
from module.webui import lang
from module.webui.dashboard import (
    _format_countdown,
    compute_fleet_morale,
    parse_today_log_metrics,
)
from module.webui.lang import t
from module.webui.log_maintenance import cleanup_old_logs, get_log_storage_stats
from module.webui.process_manager import ProcessManager
from module.webui.setting import State
from module.webui.updater import updater
from module.webui.utils import parse_pin_value, re_fullmatch

RE_SAFE_NAME = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
RE_SAFE_IMAGE = re.compile(r"^[A-Za-z0-9._-]+\.(?:png|jpg|jpeg|webp)$", re.IGNORECASE)
RE_LOG_LINE = re.compile(
    r"^(?:(\d{4}-\d{2}-\d{2})\s+)?(\d{2}:\d{2}:\d{2}(?:\.\d+)?)\s*\|\s*(\w+)\s*\|\s*(.*)$"
)
RE_CONSOLE_LINE = re.compile(
    r"^(INFO|WARNING|ERROR|CRITICAL|DEBUG)\s+(\d{2}:\d{2}:\d{2}(?:\.\d+)?)\s*[│|]\s*(.*)$"
)
RE_ERROR_LINE = re.compile(
    r"\b(?:ERROR|CRITICAL)\b.*|^[A-Za-z_][A-Za-z0-9_]*Error:.*$"
)

_SCHEMA_CACHE: Dict[str, Any] = {}
_CONFIG_CACHE: Dict[str, Tuple[AzurLaneConfig, float]] = {}
_SYNC_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_LOG_RENDER_CONSOLE = Console(no_color=True, width=220, legacy_windows=False)


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return obj


def _validate_instance_name(name: str) -> bool:
    return bool(name and RE_SAFE_NAME.match(name) and name != "template")


def _check_auth(request: Request) -> Optional[JSONResponse]:
    pwd = State.deploy_config.Password
    if not pwd:
        return None
    token = (
        request.headers.get("X-Alas-Key")
        or request.query_params.get("key")
        or request.cookies.get("alas_key")
    )
    if str(token or "") != str(pwd):
        return JSONResponse({"error": "Unauthorized", "auth_required": True}, status_code=401)
    return None


def _parse_log_entry(raw_text: str, idx: int) -> Dict[str, Any]:
    text = raw_text.rstrip("\r\n")
    m = RE_LOG_LINE.match(text)
    if m:
        _, ts, level, msg = m.groups()
        return {"id": idx, "time": ts[:8], "level": level.upper(), "text": msg, "raw": text}
    m2 = RE_CONSOLE_LINE.match(text)
    if m2:
        level, ts, msg = m2.groups()
        return {"id": idx, "time": ts[:8], "level": level.upper(), "text": msg, "raw": text}
    upper = text.upper()
    level = "INFO"
    if "CRITICAL" in upper:
        level = "CRITICAL"
    elif "ERROR" in upper or "TRACEBACK" in upper:
        level = "ERROR"
    elif "WARNING" in upper:
        level = "WARNING"
    return {"id": idx, "time": "", "level": level, "text": text, "raw": text}


def _render_renderable_text(item: Any) -> str:
    if isinstance(item, str):
        return item
    try:
        with _LOG_RENDER_CONSOLE.capture() as capture:
            _LOG_RENDER_CONSOLE.print(item, end="")
        return capture.get()
    except Exception:
        return str(item)


def _read_tail_log_lines(config_name: str, limit: int = 300, log_dir: str = "./log") -> List[Dict[str, Any]]:
    today = datetime.now().strftime("%Y-%m-%d")
    candidates: List[str] = []
    today_path = os.path.join(log_dir, f"{today}_{config_name}.txt")
    if os.path.exists(today_path):
        candidates.append(today_path)
    if os.path.isdir(log_dir):
        suffix = f"_{config_name}.txt"
        older = sorted(
            [fn for fn in os.listdir(log_dir) if fn.endswith(suffix) and len(fn) == 10 + len(suffix)],
            reverse=True,
        )
        for fn in older:
            fp = os.path.join(log_dir, fn)
            if fp not in candidates:
                candidates.append(fp)

    best_lines: List[str] = []
    for fp in candidates[:3]:
        try:
            with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                raw = [ln for ln in f.readlines()[-limit:] if ln.strip()]
        except OSError:
            continue
        if len(raw) > 5:
            best_lines = raw
            break
        if len(raw) > len(best_lines):
            best_lines = raw
    return [_parse_log_entry(line, i) for i, line in enumerate(best_lines)]


def _get_live_log_lines(config_name: str, limit: int = 400) -> Tuple[List[Dict[str, Any]], int]:
    pm = ProcessManager.get_manager(config_name)
    snapshot = list(pm.renderables)
    if not snapshot:
        tail = _read_tail_log_lines(config_name, limit=min(limit, 300))
        return tail, 0
    lines: List[Dict[str, Any]] = []
    idx = 0
    for item in snapshot[-limit:]:
        rendered = _render_renderable_text(item)
        for sub in rendered.splitlines():
            if sub.strip():
                lines.append(_parse_log_entry(sub, idx))
                idx += 1
    return lines[-limit:], len(snapshot)


def _get_git_sync_status() -> Dict[str, Any]:
    now = time.time()
    if _SYNC_CACHE["data"] is not None and (now - _SYNC_CACHE["ts"]) < 30:
        return _SYNC_CACHE["data"]

    git_bin = getattr(updater, "git", None) or "git"
    if not os.path.exists(str(git_bin)):
        git_bin = "git"

    def run_git(*args: str) -> str:
        try:
            res = subprocess.run(
                [git_bin, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=4,
            )
            if res.returncode == 0:
                return res.stdout.strip()
        except Exception:
            pass
        return ""

    head_line = run_git("log", "-1", "--pretty=format:%h---%an---%ai---%s")
    head = {"sha": "", "author": "", "time": "", "message": ""}
    if head_line and "---" in head_line:
        parts = head_line.split("---", 3)
        head = {"sha": parts[0], "author": parts[1], "time": parts[2][:19], "message": parts[3]}

    branch = run_git("rev-parse", "--abbrev-ref", "HEAD") or getattr(updater, "Branch", "master")
    behind_origin = run_git("rev-list", "--count", f"HEAD..origin/{branch}")
    ahead_origin = run_git("rev-list", "--count", f"origin/{branch}..HEAD")
    behind_upstream = run_git("rev-list", "--count", "HEAD..upstream/master")
    upstream_sha = run_git("rev-parse", "--short", "upstream/master")

    recent_raw = run_git("log", "-8", "--pretty=format:%h---%an---%ai---%s")
    recent_commits = []
    for row in recent_raw.splitlines():
        parts = row.split("---", 3)
        if len(parts) == 4:
            recent_commits.append({
                "sha": parts[0],
                "author": parts[1],
                "time": parts[2][:19],
                "message": parts[3],
            })

    data = {
        "branch": branch,
        "repository": getattr(State.deploy_config, "Repository", ""),
        "head": head,
        "behind_origin": int(behind_origin) if behind_origin.isdigit() else 0,
        "ahead_origin": int(ahead_origin) if ahead_origin.isdigit() else 0,
        "behind_upstream": int(behind_upstream) if behind_upstream.isdigit() else None,
        "upstream_sha": upstream_sha,
        "updater_state": updater.state,
        "recent_commits": recent_commits,
    }
    _SYNC_CACHE["ts"] = now
    _SYNC_CACHE["data"] = data
    return data


def list_error_reports(log_dir: str = "./log", limit: int = 30) -> List[Dict[str, Any]]:
    err_root = os.path.join(log_dir, "error")
    if not os.path.isdir(err_root):
        return []

    entries = []
    try:
        for e in os.scandir(err_root):
            if e.is_dir() and RE_SAFE_NAME.match(e.name):
                try:
                    mtime = e.stat().st_mtime
                except OSError:
                    mtime = 0
                entries.append((mtime, e.name, e.path))
    except OSError:
        return []

    entries.sort(key=lambda x: (x[0], x[1]), reverse=True)
    reports: List[Dict[str, Any]] = []

    for mtime, folder_id, folder_path in entries[:limit]:
        images = []
        log_path = os.path.join(folder_path, "log.txt")
        try:
            for fn in sorted(os.listdir(folder_path)):
                if RE_SAFE_IMAGE.match(fn):
                    images.append(fn)
        except OSError:
            pass

        ts_str = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")
        if folder_id.isdigit() and len(folder_id) >= 12:
            try:
                ts_str = datetime.fromtimestamp(int(folder_id) / 1000.0).strftime("%Y-%m-%d %H:%M:%S")
            except (ValueError, OSError):
                pass

        task_name = ""
        error_type = "Unknown Error"
        summary = ""
        tail_lines: List[str] = []

        if os.path.exists(log_path):
            try:
                with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
                    all_lines = f.readlines()
                # Extract task header from first 5 lines
                for ln in all_lines[:8]:
                    s = ln.strip()
                    if s and not s.startswith("═") and not s.startswith("20") and len(s) < 48:
                        task_name = s
                        break
                tail = [ln.rstrip("\r\n") for ln in all_lines[-60:]]
                tail_lines = tail[-18:]
                for ln in reversed(tail):
                    s = ln.strip()
                    if not s or "Saving error:" in s:
                        continue
                    if "CRITICAL |" in s or "ERROR |" in s:
                        parts = s.split("|", 2)
                        msg = parts[-1].strip() if len(parts) >= 3 else s
                        if not summary:
                            summary = msg[:160]
                        m_err = re.search(r"([A-Za-z_][A-Za-z0-9_]*Error)\s*:", msg)
                        if m_err:
                            error_type = m_err.group(1)
                            summary = msg[:160]
                            break
                        elif "CRITICAL |" in s and error_type == "Unknown Error":
                            error_type = msg[:60]
                    elif re.match(r"^[A-Za-z_][A-Za-z0-9_]*Error:", s):
                        error_type = s.split(":", 1)[0]
                        summary = s[:160]
                        break
            except OSError:
                pass

        reports.append({
            "id": folder_id,
            "time": ts_str,
            "task": task_name,
            "error_type": error_type,
            "summary": summary or error_type,
            "images": images,
            "thumbnail": f"/api/errors/{folder_id}/image/{images[-1]}" if images else None,
            "has_log": os.path.exists(log_path),
            "tail": tail_lines,
        })

    return reports


def _build_dynamic_schema(language: Optional[str] = None) -> Dict[str, Any]:
    lg = language or lang.LANG or "zh-CN"
    if lg in _SCHEMA_CACHE:
        return _SCHEMA_CACHE[lg]

    menu_raw = read_file(filepath_args("menu"))
    args_raw = read_file(filepath_args("args"))
    try:
        i18n = read_file(filepath_i18n(lg))
    except Exception:
        i18n = read_file(filepath_i18n("zh-CN"))

    def tr(key: str, default: str = "") -> str:
        val = deep_get(i18n, key, None)
        if val is None or isinstance(val, dict):
            return default or key.split(".")[-1]
        return str(val)

    menu_list = []
    for section_key, section in menu_raw.items():
        if section.get("page") == "tool":
            continue
        tasks_out = []
        for task_key in section.get("tasks", []):
            tasks_out.append({
                "key": task_key,
                "name": tr(f"Task.{task_key}.name", task_key),
                "help": tr(f"Task.{task_key}.help", ""),
            })
        menu_list.append({
            "key": section_key,
            "name": tr(f"Menu.{section_key}.name", section_key),
            "tasks": tasks_out,
        })

    tasks_schema: Dict[str, Any] = {}
    for task_key, groups in args_raw.items():
        groups_out = []
        for group_key, items in groups.items():
            if group_key == "Storage":
                continue
            fields_out = []
            for arg_key, spec in items.items():
                display = spec.get("display")
                if display == "hide":
                    continue
                options = spec.get("option")
                options_out = None
                if isinstance(options, list):
                    options_out = [
                        {
                            "value": opt,
                            "label": tr(f"{group_key}.{arg_key}.{opt}", str(opt)),
                        }
                        for opt in options
                    ]
                fields_out.append({
                    "key": arg_key,
                    "path": f"{task_key}.{group_key}.{arg_key}",
                    "name": tr(f"{group_key}.{arg_key}.name", arg_key),
                    "help": tr(f"{group_key}.{arg_key}.help", ""),
                    "type": spec.get("type", "input"),
                    "display": display,
                    "default": spec.get("value"),
                    "valuetype": spec.get("valuetype"),
                    "validate": spec.get("validate"),
                    "options": options_out,
                })
            if fields_out:
                groups_out.append({
                    "key": group_key,
                    "name": tr(f"{group_key}._info.name", group_key),
                    "help": tr(f"{group_key}._info.help", ""),
                    "fields": fields_out,
                })
        tasks_schema[task_key] = {
            "key": task_key,
            "name": tr(f"Task.{task_key}.name", task_key),
            "help": tr(f"Task.{task_key}.help", ""),
            "groups": groups_out,
        }

    schema = {"lang": lg, "menu": menu_list, "tasks": tasks_schema}
    _SCHEMA_CACHE[lg] = schema
    return schema


def _get_instance_queues(config_name: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    cfg_path = filepath_config(config_name)
    try:
        mtime = os.path.getmtime(cfg_path)
    except OSError:
        mtime = -1.0

    cached = _CONFIG_CACHE.get(config_name)
    if cached is not None:
        cfg, prev_mtime = cached
        if mtime != prev_mtime:
            cfg.data = State.config_updater.read_file(config_name)
            _CONFIG_CACHE[config_name] = (cfg, mtime)
    else:
        cfg = AzurLaneConfig(config_name, "")
        cfg.load()
        _CONFIG_CACHE[config_name] = (cfg, mtime)

    cfg.get_next_task()
    pm = ProcessManager.get_manager(config_name)
    now = datetime.now()

    if len(cfg.pending_task) >= 1:
        if pm.alive:
            running_objs = cfg.pending_task[:1]
            pending_objs = cfg.pending_task[1:]
        else:
            running_objs = []
            pending_objs = cfg.pending_task[:]
    else:
        running_objs = []
        pending_objs = []
    waiting_objs = cfg.waiting_task

    def ser(fn_obj) -> Dict[str, Any]:
        cmd = fn_obj.command
        label = t(f"Task.{cmd}.name")
        if label == f"Task.{cmd}.name":
            label = cmd
        nr = fn_obj.next_run
        nr_str = nr.strftime("%Y-%m-%d %H:%M:%S") if isinstance(nr, datetime) else str(nr)
        return {
            "command": cmd,
            "name": label,
            "next_run": nr_str,
            "countdown": _format_countdown(nr, now),
        }

    return (
        [ser(x) for x in running_objs],
        [ser(x) for x in pending_objs],
        [ser(x) for x in waiting_objs],
        cfg.data,
    )


# ----------------- Route Handlers -----------------


async def api_meta(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    instances = alas_instance()
    return JSONResponse({
        "instances": instances,
        "electron": bool(State.electron),
        "theme": getattr(State.deploy_config, "Theme", "default"),
        "lang": lang.LANG,
        "git": _get_git_sync_status(),
    })


async def api_instances_list(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    out = []
    for name in alas_instance():
        pm = ProcessManager.get_manager(name)
        try:
            running, pending, waiting, _ = _get_instance_queues(name)
        except Exception:
            running, pending, waiting = [], [], []
        out.append({
            "name": name,
            "state": pm.state,
            "alive": pm.alive,
            "running_task": running[0] if running else None,
            "next_task": pending[0] if pending else (waiting[0] if waiting else None),
            "pending_count": len(pending),
            "waiting_count": len(waiting),
        })
    return JSONResponse({"instances": out})


async def api_instances_create(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)
    name = str(body.get("name", "")).strip()
    template = str(body.get("template", "template")).strip() or "template"
    if not _validate_instance_name(name):
        return JSONResponse({"error": "配置名称仅支持字母、数字、下划线和短横线"}, status_code=400)
    if name in alas_instance():
        return JSONResponse({"error": f"配置 `{name}` 已存在"}, status_code=409)
    src = filepath_config(template)
    dst = filepath_config(name)
    if not os.path.exists(src):
        src = filepath_config("template")
    try:
        shutil.copyfile(src, dst)
    except OSError as e:
        return JSONResponse({"error": str(e)}, status_code=500)
    return JSONResponse({"ok": True, "name": name})


async def _handle_instance_action(request: Request, action: str) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    name = request.path_params["name"]
    if not _validate_instance_name(name) or name not in alas_instance():
        return JSONResponse({"error": f"Unknown instance: {name}"}, status_code=404)

    pm = ProcessManager.get_manager(name)
    if action == "start":
        pm.start(None, updater.event)
    elif action == "stop":
        pm.stop()
    elif action == "restart":
        pm.stop()
        pm.start(None, updater.event)
    else:
        return JSONResponse({"error": f"Unsupported action: {action}"}, status_code=400)

    return JSONResponse({"ok": True, "name": name, "state": pm.state, "alive": pm.alive})


async def api_instance_start(request: Request) -> JSONResponse:
    return await _handle_instance_action(request, "start")


async def api_instance_stop(request: Request) -> JSONResponse:
    return await _handle_instance_action(request, "stop")


async def api_instance_restart(request: Request) -> JSONResponse:
    return await _handle_instance_action(request, "restart")


async def api_instance_dashboard(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    name = request.path_params["name"]
    if not _validate_instance_name(name) or name not in alas_instance():
        return JSONResponse({"error": f"Unknown instance: {name}"}, status_code=404)

    pm = ProcessManager.get_manager(name)
    running, pending, waiting, config_data = _get_instance_queues(name)
    metrics = parse_today_log_metrics(name)
    morale = compute_fleet_morale(config_data)
    latest_errors = list_error_reports(limit=1)

    screen_size = metrics.get("latest_screen_size")
    if not metrics.get("is_today", True):
        screen_size = None
    if not screen_size:
        screen_size = (
            "1080p 自适应"
            if bool(deep_get(config_data, ["Alas", "Emulator", "HighResScaling"], True))
            else "1280x720"
        )

    return JSONResponse({
        "name": name,
        "state": pm.state,
        "alive": pm.alive,
        "now": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "emulator": {
            "serial": deep_get(config_data, ["Alas", "Emulator", "Serial"], "auto"),
            "name": deep_get(config_data, ["Alas", "EmulatorInfo", "name"], ""),
            "screenshot_method": deep_get(config_data, ["Alas", "Emulator", "ScreenshotMethod"], "auto"),
            "control_method": deep_get(config_data, ["Alas", "Emulator", "ControlMethod"], "MaaTouch"),
            "screen_size": screen_size,
        },
        "switches": {
            "high_res_scaling": bool(deep_get(config_data, ["Alas", "Emulator", "HighResScaling"], True)),
            "permanent_cl1": bool(deep_get(config_data, ["OpsiHazard1Leveling", "OpsiHazard1Leveling", "PermanentLeveling"], False)),
            "akashi_scan": bool(deep_get(config_data, ["OpsiGeneral", "OpsiGeneral", "DoRandomMapEvent"], True)),
            "akashi_filter": str(deep_get(config_data, ["OpsiGeneral", "OpsiGeneral", "AkashiShopFilter"], "")),
        },
        "metrics": metrics,
        "morale": morale,
        "tasks": {
            "running": running,
            "pending": pending,
            "waiting": waiting,
        },
        "latest_error": latest_errors[0] if latest_errors else None,
        "storage": get_log_storage_stats(),
    })


async def api_calibrate_morale(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    name = request.path_params["name"]
    if not _validate_instance_name(name) or name not in alas_instance():
        return JSONResponse({"error": f"Unknown instance: {name}"}, status_code=404)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    task_key = str(body.get("task", "Main"))
    fleet_idx = int(body.get("fleet", 1))
    value = int(body.get("value", 119))
    if task_key not in ("Main", "Main2", "Main3", "Event", "Event2", "GemsFarming") or fleet_idx not in (1, 2):
        return JSONResponse({"error": "Invalid task or fleet index"}, status_code=400)

    config = State.config_updater.read_file(name)
    recover_mode = deep_get(config, [task_key, "Emotion", f"Fleet{fleet_idx}Recover"], "dormitory_floor_1")
    max_morale = 119 if recover_mode == "not_in_dormitory" else 150
    clamped = max(0, min(max_morale, value))
    now = datetime.now().replace(microsecond=0)

    deep_set(config, f"{task_key}.Emotion.Fleet{fleet_idx}Value", clamped)
    deep_set(config, f"{task_key}.Emotion.Fleet{fleet_idx}Record", now)
    State.config_updater.write_file(name, config)
    logger.info(f"API calibrated {name} {task_key}.Emotion.Fleet{fleet_idx}Value={clamped}")

    return JSONResponse({
        "ok": True,
        "task": task_key,
        "fleet": fleet_idx,
        "value": clamped,
        "max": max_morale,
        "record": now.strftime("%Y-%m-%d %H:%M:%S"),
    })


async def api_task_run_now(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    name = request.path_params["name"]
    task_key = request.path_params["task"]
    if not _validate_instance_name(name) or name not in alas_instance():
        return JSONResponse({"error": f"Unknown instance: {name}"}, status_code=404)

    config = State.config_updater.read_file(name)
    if task_key not in config or "Scheduler" not in config.get(task_key, {}):
        return JSONResponse({"error": f"Task `{task_key}` has no Scheduler"}, status_code=400)

    target_dt = (datetime.now() - timedelta(seconds=5)).replace(microsecond=0)
    deep_set(config, f"{task_key}.Scheduler.Enable", True)
    deep_set(config, f"{task_key}.Scheduler.NextRun", target_dt)
    State.config_updater.write_file(name, config)
    logger.info(f"API expedited task {name}:{task_key} -> NextRun={target_dt}")
    return JSONResponse({"ok": True, "task": task_key, "next_run": target_dt.strftime("%Y-%m-%d %H:%M:%S")})


async def api_task_toggle(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    name = request.path_params["name"]
    task_key = request.path_params["task"]
    if not _validate_instance_name(name) or name not in alas_instance():
        return JSONResponse({"error": f"Unknown instance: {name}"}, status_code=404)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    enable = bool(body.get("enable", True))
    config = State.config_updater.read_file(name)
    if task_key not in config or "Scheduler" not in config.get(task_key, {}):
        return JSONResponse({"error": f"Task `{task_key}` has no Scheduler"}, status_code=400)

    deep_set(config, f"{task_key}.Scheduler.Enable", enable)
    State.config_updater.write_file(name, config)
    logger.info(f"API toggled task {name}:{task_key}.Scheduler.Enable={enable}")
    return JSONResponse({"ok": True, "task": task_key, "enable": enable})


async def api_schema(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    lg = request.query_params.get("lang") or lang.LANG or "zh-CN"
    return JSONResponse(_build_dynamic_schema(lg))


async def api_config_get(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    name = request.path_params["name"]
    if not _validate_instance_name(name) or name not in alas_instance():
        return JSONResponse({"error": f"Unknown instance: {name}"}, status_code=404)
    config = State.config_updater.read_file(name)
    return JSONResponse({"name": name, "config": _json_safe(config)})


async def api_config_save(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    name = request.path_params["name"]
    if not _validate_instance_name(name) or name not in alas_instance():
        return JSONResponse({"error": f"Unknown instance: {name}"}, status_code=404)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    changes = body.get("changes", {})
    if not isinstance(changes, dict):
        return JSONResponse({"error": "`changes` must be an object"}, status_code=400)

    args_meta = read_file(filepath_args("args"))
    config = State.config_updater.read_file(name)
    n = datetime.now()
    for p, v in deep_iter(config, depth=3):
        if p[-1].endswith("un") and isinstance(v, datetime):
            if (v - n).days >= 31:
                deep_set(config, p, "")

    saved: Dict[str, Any] = {}
    invalid: List[str] = []

    for key, raw_val in changes.items():
        if not isinstance(key, str) or key.count(".") != 2:
            invalid.append(str(key))
            continue
        spec = deep_get(args_meta, key, None)
        if not isinstance(spec, dict):
            invalid.append(key)
            continue

        valuetype = spec.get("valuetype")
        validate = spec.get("validate")
        field_type = spec.get("type")

        if field_type == "checkbox":
            parsed = bool(raw_val)
        elif raw_val is None or (isinstance(raw_val, str) and len(raw_val) == 0):
            parsed = spec.get("value")
        else:
            parsed = parse_pin_value(raw_val, valuetype)

        if field_type == "datetime" and isinstance(parsed, str):
            try:
                parsed = datetime.fromisoformat(parsed.replace("T", " "))
            except ValueError:
                invalid.append(key)
                continue

        check_str = parsed.strftime("%Y-%m-%d %H:%M:%S") if isinstance(parsed, datetime) else str(parsed)
        if validate and not re_fullmatch(validate, check_str):
            invalid.append(key)
            continue

        deep_set(config, key, parsed)
        saved[key] = parsed
        try:
            for set_key, set_value in State.config_updater.save_callback(key, parsed):
                deep_set(config, set_key, set_value)
                saved[set_key] = set_value
        except Exception as exc:
            logger.warning(f"save_callback warning for {key}: {exc}")

    if saved:
        logger.info(f"Save config {filepath_config(name)}, {dict_to_kv(saved)}")
        State.config_updater.write_file(name, config)

    return JSONResponse({
        "ok": len(invalid) == 0,
        "saved": _json_safe(saved),
        "invalid": invalid,
    })


async def api_logs_get(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    name = request.path_params["name"]
    if not _validate_instance_name(name) or name not in alas_instance():
        return JSONResponse({"error": f"Unknown instance: {name}"}, status_code=404)
    try:
        limit = max(20, min(1000, int(request.query_params.get("limit", "400"))))
    except ValueError:
        limit = 400
    pm = ProcessManager.get_manager(name)
    lines, _ = _get_live_log_lines(name, limit=limit)
    return JSONResponse({"name": name, "state": pm.state, "alive": pm.alive, "lines": lines})


async def ws_instance_logs(websocket: WebSocket) -> None:
    pwd = State.deploy_config.Password
    if pwd:
        token = websocket.query_params.get("key") or websocket.cookies.get("alas_key")
        if str(token or "") != str(pwd):
            await websocket.close(code=1008)
            return

    name = websocket.path_params["name"]
    if not _validate_instance_name(name) or name not in alas_instance():
        await websocket.close(code=1008)
        return

    await websocket.accept()
    pm = ProcessManager.get_manager(name)

    try:
        lines, last_len = _get_live_log_lines(name, limit=350)
        last_state = pm.state
        last_alive = pm.alive
        last_tail_ref = pm.renderables[-1] if pm.renderables else None
        seq = len(lines)

        await websocket.send_json({
            "type": "snapshot",
            "state": last_state,
            "alive": last_alive,
            "lines": lines,
        })

        while True:
            try:
                incoming = await asyncio.wait_for(websocket.receive(), timeout=0.3)
                if incoming.get("type") == "websocket.disconnect":
                    break
            except asyncio.TimeoutError:
                pass
            cur_state = pm.state
            cur_alive = pm.alive
            cur_list = list(pm.renderables)
            cur_len = len(cur_list)
            cur_tail_ref = cur_list[-1] if cur_list else None

            if cur_len > 0 and (cur_len != last_len or cur_tail_ref is not last_tail_ref):
                # Find index of previous tail object to extract only newly appended items
                start_pos = 0
                if last_tail_ref is not None:
                    for i in range(cur_len - 1, -1, -1):
                        if cur_list[i] is last_tail_ref:
                            start_pos = i + 1
                            break
                new_items = cur_list[start_pos:]
                if new_items:
                    new_lines = []
                    for item in new_items:
                        rendered = _render_renderable_text(item)
                        for sub in rendered.splitlines():
                            if sub.strip():
                                new_lines.append(_parse_log_entry(sub, seq))
                                seq += 1
                    if new_lines:
                        await websocket.send_json({
                            "type": "append",
                            "state": cur_state,
                            "alive": cur_alive,
                            "lines": new_lines,
                        })
                last_len = cur_len
                last_tail_ref = cur_tail_ref
                last_state = cur_state
                last_alive = cur_alive
            elif cur_state != last_state or cur_alive != last_alive:
                await websocket.send_json({
                    "type": "state",
                    "state": cur_state,
                    "alive": cur_alive,
                })
                last_state = cur_state
                last_alive = cur_alive
    except WebSocketDisconnect:
        pass
    except Exception:
        try:
            await websocket.close()
        except Exception:
            pass


async def api_errors_list(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    try:
        limit = max(1, min(100, int(request.query_params.get("limit", "30"))))
    except ValueError:
        limit = 30
    return JSONResponse({"errors": list_error_reports(limit=limit)})


async def api_error_detail(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    error_id = request.path_params["error_id"]
    if not RE_SAFE_NAME.match(error_id):
        return JSONResponse({"error": "Invalid error id"}, status_code=400)
    folder = os.path.abspath(os.path.join("./log/error", error_id))
    root = os.path.abspath("./log/error")
    if not folder.startswith(root + os.sep) or not os.path.isdir(folder):
        return JSONResponse({"error": "Error report not found"}, status_code=404)

    images = [
        f"/api/errors/{error_id}/image/{fn}"
        for fn in sorted(os.listdir(folder))
        if RE_SAFE_IMAGE.match(fn)
    ]
    log_text = ""
    log_path = os.path.join(folder, "log.txt")
    if os.path.exists(log_path):
        try:
            with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
            log_text = "".join(lines[-500:])
        except OSError:
            pass

    return JSONResponse({
        "id": error_id,
        "images": images,
        "log": log_text,
    })


async def api_error_image(request: Request):
    auth = _check_auth(request)
    if auth:
        return auth
    error_id = request.path_params["error_id"]
    filename = request.path_params["filename"]
    if not RE_SAFE_NAME.match(error_id) or not RE_SAFE_IMAGE.match(filename):
        return JSONResponse({"error": "Invalid path"}, status_code=400)
    root = os.path.abspath("./log/error")
    target = os.path.abspath(os.path.join(root, error_id, filename))
    if not target.startswith(root + os.sep) or not os.path.isfile(target):
        return JSONResponse({"error": "Image not found"}, status_code=404)
    return FileResponse(target)


async def api_error_delete(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    error_id = request.path_params["error_id"]
    if not RE_SAFE_NAME.match(error_id):
        return JSONResponse({"error": "Invalid error id"}, status_code=400)
    root = os.path.abspath("./log/error")
    folder = os.path.abspath(os.path.join(root, error_id))
    if not folder.startswith(root + os.sep) or not os.path.isdir(folder):
        return JSONResponse({"error": "Not found"}, status_code=404)
    shutil.rmtree(folder, ignore_errors=True)
    return JSONResponse({"ok": True, "deleted": error_id})


async def api_logs_storage(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    return JSONResponse(get_log_storage_stats())


async def api_logs_cleanup(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    keep_days = 14
    keep_errors = 30
    try:
        body = await request.json()
        if isinstance(body, dict):
            keep_days = int(body.get("keep_log_days", 14))
            keep_errors = int(body.get("keep_error_count", 30))
    except Exception:
        pass
    res = cleanup_old_logs(keep_log_days=keep_days, keep_error_count=keep_errors)
    return JSONResponse(res)


async def api_updater_status(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    _SYNC_CACHE["ts"] = 0.0
    return JSONResponse(_get_git_sync_status())


async def api_updater_check(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth

    def _run():
        try:
            updater.check_update()
        except Exception as exc:
            logger.warning(f"Updater check error: {exc}")

    threading.Thread(target=_run, daemon=True).start()
    return JSONResponse({"ok": True, "state": "checking"})


async def api_updater_apply(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth

    def _run():
        try:
            updater.run_update()
        except Exception as exc:
            logger.warning(f"Updater apply error: {exc}")

    threading.Thread(target=_run, daemon=True).start()
    return JSONResponse({"ok": True, "state": "updating"})


async def api_notify_test(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    ok = handle_notify(
        "provider: null",
        title="ALAS 桌面提醒测试",
        content="Windows 原生异常通知已就绪，半夜停机将会第一时间提醒你。",
    )
    return JSONResponse({"ok": bool(ok)})


async def api_system_reload(request: Request) -> JSONResponse:
    auth = _check_auth(request)
    if auth:
        return auth
    ev = getattr(State, "restart_event", None)
    if ev is None:
        return JSONResponse({"ok": False, "error": "当前启动模式未启用热重启 (EnableReload=false)"}, status_code=400)

    def _trigger():
        time.sleep(0.3)
        ev.set()

    threading.Thread(target=_trigger, daemon=True).start()
    return JSONResponse({"ok": True})


def get_api_routes() -> List[Any]:
    return [
        Route("/api/meta", api_meta, methods=["GET"]),
        Route("/api/instances", api_instances_list, methods=["GET"]),
        Route("/api/instances", api_instances_create, methods=["POST"]),
        Route("/api/instances/{name}/start", api_instance_start, methods=["POST"]),
        Route("/api/instances/{name}/stop", api_instance_stop, methods=["POST"]),
        Route("/api/instances/{name}/restart", api_instance_restart, methods=["POST"]),
        Route("/api/instances/{name}/dashboard", api_instance_dashboard, methods=["GET"]),
        Route("/api/instances/{name}/morale", api_calibrate_morale, methods=["POST"]),
        Route("/api/instances/{name}/tasks/{task}/run-now", api_task_run_now, methods=["POST"]),
        Route("/api/instances/{name}/tasks/{task}/toggle", api_task_toggle, methods=["POST"]),
        Route("/api/schema", api_schema, methods=["GET"]),
        Route("/api/instances/{name}/config", api_config_get, methods=["GET"]),
        Route("/api/instances/{name}/config", api_config_save, methods=["POST"]),
        Route("/api/instances/{name}/logs", api_logs_get, methods=["GET"]),
        WebSocketRoute("/api/ws/logs/{name}", ws_instance_logs),
        Route("/api/errors", api_errors_list, methods=["GET"]),
        Route("/api/errors/{error_id}", api_error_detail, methods=["GET"]),
        Route("/api/errors/{error_id}", api_error_delete, methods=["DELETE"]),
        Route("/api/errors/{error_id}/image/{filename}", api_error_image, methods=["GET"]),
        Route("/api/logs/storage", api_logs_storage, methods=["GET"]),
        Route("/api/logs/cleanup", api_logs_cleanup, methods=["POST"]),
        Route("/api/updater", api_updater_status, methods=["GET"]),
        Route("/api/updater/check", api_updater_check, methods=["POST"]),
        Route("/api/updater/apply", api_updater_apply, methods=["POST"]),
        Route("/api/notify/test", api_notify_test, methods=["POST"]),
        Route("/api/system/reload", api_system_reload, methods=["POST"]),
    ]
