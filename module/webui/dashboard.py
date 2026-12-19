import html
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from module.config.deep import deep_get
from module.webui.lang import t


RE_LOG_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2}):(\d{2})\.\d+ \| (\w+) \| (.*)$")
RE_TASK_START = re.compile(r"Scheduler: Start task `([^`]+)`")
RE_ACTION_POINT = re.compile(r"Action points:\s*(\d+)\((\d+)\),\s*oil:\s*(\d+)")
RE_OCR_OIL = re.compile(r"\[OCR_OIL[^\]]*\]\s*(\d+)")
RE_OCR_COIN = re.compile(r"\[OCR_(?:COIN|MEOWFFICER_COINS)[^\]]*\]\s*(\d+)")
RE_OCR_YELLOW = re.compile(r"\[OCR_SHOP_YELLOW_COINS[^\]]*\]\s*(\d+)")
RE_OCR_PURPLE = re.compile(r"\[OCR_SHOP_PURPLE_COINS[^\]]*\]\s*(\d+)")
RE_SCREEN_SIZE = re.compile(r"\[Screen_size\]\s*(.+)")
RE_RESEARCH_CLAIMED = re.compile(r"Received rewards from (\d+) projects")
RE_CL1_ZONE = re.compile(r"OS hazard 1 leveling, zone_id=(\d+)")


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _format_num(num: Optional[int]) -> str:
    if num is None:
        return "--"
    if num >= 100000:
        return f"{num / 10000.0:.1f}w"
    return f"{num:,}"


def _format_countdown(target: Any, now: datetime) -> str:
    if not isinstance(target, datetime):
        try:
            target = datetime.strptime(str(target), "%Y-%m-%d %H:%M:%S")
        except Exception:
            return "--"
    delta = int((target - now).total_seconds())
    if delta <= 0:
        return "待执行"
    hours, rem = divmod(delta, 3600)
    minutes = rem // 60
    if hours >= 24:
        days = hours // 24
        rem_h = hours % 24
        return f"{days}天 {rem_h}时后"
    if hours > 0:
        return f"{hours}时 {minutes}分后"
    return f"{max(1, minutes)}分钟后"


def parse_today_log_metrics(config_name: str, log_dir: str = "./log") -> Dict[str, Any]:
    """
    Parse today's instance log file to collect live operational telemetry.
    Fast single-pass streaming scan; safe when log file does not exist yet.
    """
    today = datetime.now().strftime("%Y-%m-%d")
    log_path = os.path.join(log_dir, f"{today}_{config_name}.txt")
    log_date = today
    is_today = True

    if not os.path.exists(log_path) and os.path.isdir(log_dir):
        suffix = f"_{config_name}.txt"
        candidates = sorted(
            [fn for fn in os.listdir(log_dir) if fn.endswith(suffix) and len(fn) == 10 + len(suffix)],
            reverse=True,
        )
        if candidates:
            log_path = os.path.join(log_dir, candidates[0])
            log_date = candidates[0][:10]
            is_today = (log_date == today)

    metrics: Dict[str, Any] = {
        "log_exists": False,
        "log_path": log_path,
        "log_date": log_date,
        "is_today": is_today,
        "battles_today": 0,
        "tasks_started": 0,
        "task_counts": {},
        "akashi_hits": 0,
        "cl1_runs": 0,
        "research_claimed": 0,
        "warnings_count": 0,
        "errors_count": 0,
        "latest_oil": None,
        "latest_coin": None,
        "latest_ap_current": None,
        "latest_ap_total": None,
        "latest_yellow_coins": None,
        "latest_purple_coins": None,
        "latest_screen_size": None,
        "hourly_battles": [0] * 24,
        "hourly_tasks": [0] * 24,
        "recent_events": [],
    }

    if not os.path.exists(log_path):
        return metrics

    metrics["log_exists"] = True
    events: List[Dict[str, str]] = []

    def push_event(ts: str, kind: str, badge: str, text: str) -> None:
        events.append({"time": ts, "kind": kind, "badge": badge, "text": text})
        if len(events) > 40:
            del events[:20]

    try:
        with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line:
                    continue
                m = RE_LOG_TIME.match(line)
                if not m:
                    continue
                _, hh, mm, ss, level, msg = m.groups()
                hour = int(hh)
                ts = f"{hh}:{mm}:{ss}"

                if level == "WARNING":
                    metrics["warnings_count"] += 1
                elif level in ("ERROR", "CRITICAL"):
                    metrics["errors_count"] += 1
                    push_event(ts, "danger", level, msg[:96])
                    continue

                if "Combat execute" in msg:
                    metrics["battles_today"] += 1
                    metrics["hourly_battles"][hour] += 1
                    continue

                tm = RE_TASK_START.search(msg)
                if tm:
                    task_name = tm.group(1)
                    metrics["tasks_started"] += 1
                    metrics["hourly_tasks"][hour] += 1
                    metrics["task_counts"][task_name] = metrics["task_counts"].get(task_name, 0) + 1
                    label = t(f"Task.{task_name}.name")
                    if label == f"Task.{task_name}.name":
                        label = task_name
                    push_event(ts, "task", "任务", f"启动 {label}")
                    continue

                if "Found Akashi" in msg or "Enhanced Akashi match" in msg or "purchasing before leaving" in msg:
                    metrics["akashi_hits"] += 1
                    push_event(ts, "akashi", "绿猫", msg[:96])
                    continue

                cm = RE_CL1_ZONE.search(msg)
                if cm:
                    metrics["cl1_runs"] += 1
                    push_event(ts, "info", "侵蚀1", f"出击海域 zone_id={cm.group(1)}")
                    continue

                rm = RE_RESEARCH_CLAIMED.search(msg)
                if rm:
                    cnt = _safe_int(rm.group(1), 1)
                    metrics["research_claimed"] += cnt
                    push_event(ts, "success", "科研", f"收取 {cnt} 项科研奖励")
                    continue

                am = RE_ACTION_POINT.search(msg)
                if am:
                    metrics["latest_ap_current"] = _safe_int(am.group(1))
                    metrics["latest_ap_total"] = _safe_int(am.group(2))
                    metrics["latest_oil"] = _safe_int(am.group(3))
                    continue

                om = RE_OCR_OIL.search(msg)
                if om:
                    metrics["latest_oil"] = _safe_int(om.group(1))
                    continue

                cnm = RE_OCR_COIN.search(msg)
                if cnm:
                    metrics["latest_coin"] = _safe_int(cnm.group(1))
                    continue

                ym = RE_OCR_YELLOW.search(msg)
                if ym:
                    metrics["latest_yellow_coins"] = _safe_int(ym.group(1))
                    continue

                pm = RE_OCR_PURPLE.search(msg)
                if pm:
                    metrics["latest_purple_coins"] = _safe_int(pm.group(1))
                    continue

                sm = RE_SCREEN_SIZE.search(msg)
                if sm:
                    metrics["latest_screen_size"] = sm.group(1).strip()
                    continue
    except OSError:
        pass

    metrics["recent_events"] = list(reversed(events[-8:]))
    return metrics


def compute_fleet_morale(config_data: Dict[str, Any], now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """
    Calculate real-time recovered fleet emotion from stored values and timestamps.
    """
    if now is None:
        now = datetime.now()

    recover_rates = {
        "not_in_dormitory": 20.0,
        "dormitory_floor_1": 40.0,
        "dormitory_floor_2": 50.0,
    }
    results: List[Dict[str, Any]] = []
    seen = set()

    for task_key in ("Main", "Event", "Event2"):
        if not deep_get(config_data, [task_key, "Scheduler", "Enable"], False):
            continue
        stage = deep_get(config_data, [task_key, "Campaign", "Name"], "")
        task_label = t(f"Task.{task_key}.name")
        if task_label == f"Task.{task_key}.name":
            task_label = task_key

        for idx in (1, 2):
            base_val = deep_get(config_data, [task_key, "Emotion", f"Fleet{idx}Value"], None)
            record = deep_get(config_data, [task_key, "Emotion", f"Fleet{idx}Record"], None)
            if base_val is None or record is None:
                continue
            fleet_no = deep_get(config_data, [task_key, "Fleet", f"Fleet{idx}"], idx)
            if fleet_no == 0:
                continue
            dedup_key = (task_key, idx)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)

            recover_mode = deep_get(config_data, [task_key, "Emotion", f"Fleet{idx}Recover"], "dormitory_floor_1")
            control_mode = deep_get(config_data, [task_key, "Emotion", f"Fleet{idx}Control"], "prevent_green_face")
            oath = bool(deep_get(config_data, [task_key, "Emotion", f"Fleet{idx}Oath"], False))
            rate = recover_rates.get(recover_mode, 30.0) + (10.0 if oath else 0.0)
            max_morale = 119 if recover_mode == "not_in_dormitory" else 150

            rec_dt = record if isinstance(record, datetime) else None
            if rec_dt is None:
                try:
                    rec_dt = datetime.strptime(str(record), "%Y-%m-%d %H:%M:%S")
                except Exception:
                    rec_dt = now

            elapsed_hours = max(0.0, (now - rec_dt).total_seconds() / 3600.0)
            current = min(max_morale, int(round(_safe_int(base_val, max_morale) + elapsed_hours * rate)))
            current = max(0, current)

            if current >= 120:
                tier = "bonus"
                tier_label = "经验加成"
            elif current >= 40:
                tier = "normal"
                tier_label = "状态良好"
            else:
                tier = "low"
                tier_label = "心情偏低"

            results.append({
                "task_key": task_key,
                "fleet_idx": idx,
                "fleet_no": fleet_no,
                "recover_mode": recover_mode,
                "control_mode": control_mode,
                "title": f"{task_label} · {stage}" if stage else task_label,
                "fleet_label": f"编队 {fleet_no}",
                "value": current,
                "max": max_morale,
                "pct": min(100.0, current / float(max_morale) * 100.0),
                "tier": tier,
                "tier_label": tier_label,
                "rate": int(rate),
            })

    return results[:4]


def _render_svg_ring(value: float, max_value: float, color_class: str, center_text: str, sub_text: str) -> str:
    pct = max(0.0, min(1.0, (value / max_value) if max_value > 0 else 0.0))
    radius = 28
    circumference = 2.0 * 3.14159265 * radius
    dashoffset = circumference * (1.0 - pct)
    return (
        f'<div class="nd-ring-wrap">'
        f'<svg class="nd-ring-svg" viewBox="0 0 72 72">'
        f'<circle class="nd-ring-track" cx="36" cy="36" r="{radius}" />'
        f'<circle class="nd-ring-fill {color_class}" cx="36" cy="36" r="{radius}" '
        f'stroke-dasharray="{circumference:.1f}" stroke-dashoffset="{dashoffset:.1f}" />'
        f'</svg>'
        f'<div class="nd-ring-center">'
        f'<span class="nd-ring-val">{html.escape(center_text)}</span>'
        f'<span class="nd-ring-sub">{html.escape(sub_text)}</span>'
        f'</div>'
        f'</div>'
    )


def _render_hourly_chart(hourly_battles: List[int], hourly_tasks: List[int], current_hour: int) -> str:
    totals = [b + t_cnt for b, t_cnt in zip(hourly_battles, hourly_tasks)]
    peak = max(totals) if totals else 0
    scale_max = max(peak, 4)

    bars_html = []
    for h in range(24):
        b = hourly_battles[h]
        tc = hourly_tasks[h]
        total = b + tc
        h_pct = max(6, int(round(total / float(scale_max) * 100))) if total > 0 else 4
        b_pct = int(round(b / float(total) * 100)) if total > 0 else 0
        is_now = " nd-bar-now" if h == current_hour else ""
        has_data = " nd-bar-active" if total > 0 else ""
        tooltip = f"{h:02d}:00 | 战斗 {b} 场 · 任务 {tc} 次"
        label = f"{h:02d}" if h % 3 == 0 else ""
        bars_html.append(
            f'<div class="nd-bar-col{is_now}" title="{html.escape(tooltip)}">'
            f'  <div class="nd-bar-track">'
            f'    <div class="nd-bar-fill{has_data}" style="height:{h_pct}%">'
            f'      <div class="nd-bar-combat" style="height:{b_pct}%"></div>'
            f'    </div>'
            f'  </div>'
            f'  <span class="nd-bar-lbl">{label}</span>'
            f'</div>'
        )
    return "".join(bars_html)


def render_dashboard_html(
    config_name: str,
    state: int,
    config_data: Dict[str, Any],
    running: List[Any],
    pending: List[Any],
    waiting: List[Any],
    metrics: Dict[str, Any],
) -> str:
    """
    Render the Oceanic Naval Command Deck Dashboard HTML.
    """
    now = datetime.now()

    state_map = {
        1: ("running", "运行中", "调度引擎在线执行中"),
        2: ("idle", "待命", "调度器当前处于闲置状态"),
        3: ("warn", "异常停止", "上次任务发生异常，请检查日志"),
        4: ("updating", "更新中", "正在等待或执行版本更新"),
    }
    st_cls, st_text, st_sub = state_map.get(state, ("idle", "闲置", "等待启动"))

    serial = str(deep_get(config_data, "Alas.Emulator.Serial", "auto"))
    emu_name = str(deep_get(config_data, "Alas.EmulatorInfo.name", "") or "Emulator")
    ss_method = str(deep_get(config_data, "Alas.Emulator.ScreenshotMethod", "auto"))
    ctrl_method = str(deep_get(config_data, "Alas.Emulator.ControlMethod", "MaaTouch"))
    high_res = bool(deep_get(config_data, "Alas.Emulator.HighResScaling", True))
    perm_cl1 = bool(deep_get(config_data, "OpsiHazard1Leveling.OpsiHazard1Leveling.PermanentLeveling", False))
    cl1_enabled = bool(deep_get(config_data, "OpsiHazard1Leveling.Scheduler.Enable", False))
    do_random_event = bool(deep_get(config_data, "OpsiGeneral.OpsiGeneral.DoRandomMapEvent", True))
    akashi_filter = str(deep_get(config_data, "OpsiGeneral.OpsiGeneral.AkashiShopFilter", "ActionPoint"))

    today_screen = metrics.get("latest_screen_size") if metrics.get("is_today") else None
    res_label = today_screen or ("1080p 自适应已开启 · 待启动检测" if high_res else "1280x720 原生模式")

    # Hero badges
    pills = [
        f'<span class="nd-pill">{html.escape(emu_name)} · {html.escape(serial)}</span>',
        f'<span class="nd-pill">{html.escape(ss_method)} / {html.escape(ctrl_method)}</span>',
        f'<span class="nd-pill nd-pill-accent">{html.escape(res_label)}</span>',
    ]
    if cl1_enabled:
        cl1_tag = "侵蚀1 · 永久模式" if perm_cl1 else "侵蚀1 · 标准模式"
        pills.append(f'<span class="nd-pill nd-pill-emerald">{cl1_tag}</span>')

    # KPI values
    battles = metrics["battles_today"]
    tasks_cnt = metrics["tasks_started"]
    akashi_hits = metrics["akashi_hits"]
    cl1_runs = metrics["cl1_runs"]
    ap_cur = metrics["latest_ap_current"]
    ap_tot = metrics["latest_ap_total"]
    ap_str = f"{ap_cur} / {ap_tot}" if ap_cur is not None and ap_tot is not None else "--"
    yellow_str = _format_num(metrics["latest_yellow_coins"])
    oil_str = _format_num(metrics["latest_oil"])
    err_cnt = metrics["errors_count"]
    warn_cnt = metrics["warnings_count"]

    if err_cnt == 0:
        health_val = "健康"
        health_sub = f"今日 0 错误 · {warn_cnt} 条提示"
        health_cls = "nd-kpi-emerald"
    else:
        health_val = f"{err_cnt} 异常"
        health_sub = f"今日报错 {err_cnt} 次 · {warn_cnt} 条警告"
        health_cls = "nd-kpi-rose"

    # Fleet morale section
    fleets = compute_fleet_morale(config_data, now=now)
    if fleets:
        morale_cards = []
        for f in fleets:
            ring_cls = (
                "nd-ring-emerald" if f["tier"] == "bonus"
                else ("nd-ring-sky" if f["tier"] == "normal" else "nd-ring-amber")
            )
            ring_svg = _render_svg_ring(f["value"], f["max"], ring_cls, str(f["value"]), "/150")
            morale_cards.append(
                f'<div class="nd-morale-item">'
                f'  {ring_svg}'
                f'  <div class="nd-morale-meta">'
                f'    <div class="nd-morale-title">{html.escape(f["title"])}</div>'
                f'    <div class="nd-morale-fleet">{html.escape(f["fleet_label"])} · +{f["rate"]}/h</div>'
                f'    <span class="nd-tag nd-tag-{f["tier"]}">{f["tier_label"]}</span>'
                f'  </div>'
                f'</div>'
            )
        morale_html = f'<div class="nd-morale-grid">{"".join(morale_cards)}</div>'
    else:
        morale_html = '<div class="nd-empty">暂无启用的主线或活动舰队心情数据</div>'

    # Schedule queue snapshot
    queue_rows = []
    for task in running[:2]:
        name = t(f"Task.{task.command}.name")
        queue_rows.append(
            f'<div class="nd-q-row nd-q-running">'
            f'  <span class="nd-q-dot"></span>'
            f'  <span class="nd-q-name">{html.escape(name)}</span>'
            f'  <span class="nd-q-badge">执行中</span>'
            f'</div>'
        )
    for task in pending[:4]:
        name = t(f"Task.{task.command}.name")
        queue_rows.append(
            f'<div class="nd-q-row nd-q-pending">'
            f'  <span class="nd-q-dot"></span>'
            f'  <span class="nd-q-name">{html.escape(name)}</span>'
            f'  <span class="nd-q-time">队列等待</span>'
            f'</div>'
        )
    for task in waiting[:5]:
        name = t(f"Task.{task.command}.name")
        cd = _format_countdown(task.next_run, now)
        queue_rows.append(
            f'<div class="nd-q-row nd-q-waiting">'
            f'  <span class="nd-q-dot"></span>'
            f'  <span class="nd-q-name">{html.escape(name)}</span>'
            f'  <span class="nd-q-time">{html.escape(cd)}</span>'
            f'</div>'
        )
    queue_html = "".join(queue_rows) if queue_rows else '<div class="nd-empty">当前调度队列为空</div>'

    # Recent events stream
    if metrics["recent_events"]:
        ev_rows = []
        for ev in metrics["recent_events"]:
            ev_rows.append(
                f'<div class="nd-ev-row">'
                f'  <span class="nd-ev-time">{html.escape(ev["time"])}</span>'
                f'  <span class="nd-ev-badge nd-ev-{html.escape(ev["kind"])}">{html.escape(ev["badge"])}</span>'
                f'  <span class="nd-ev-text">{html.escape(ev["text"])}</span>'
                f'</div>'
            )
        events_html = "".join(ev_rows)
    else:
        events_html = '<div class="nd-empty">今日暂无运行记录，启动调度器后将自动采集实时指标</div>'

    # Status switches summary badges
    akashi_has_purple = "PurpleCoins" in akashi_filter
    ap_warn = (
        '<div class="nd-tip nd-tip-warn">当前大世界总行动力超过 3000，非永久侵蚀1模式下会自动暂停随机事件扫描。</div>'
        if (ap_tot is not None and ap_tot > 3000 and not perm_cl1)
        else ""
    )
    akashi_tip = (
        '<div class="nd-tip nd-tip-info">提示：当前明石商店过滤未包含 <code>PurpleCoins</code>，如需购买紫币请在大世界通用设置中添加。</div>'
        if not akashi_has_purple
        else ""
    )

    chart_bars = _render_hourly_chart(metrics["hourly_battles"], metrics["hourly_tasks"], now.hour)

    day_tag = "今日" if metrics.get("is_today", True) else f"最近记录 {metrics.get('log_date', '')[5:]}"
    return f"""
<div class="nd-root">
  <!-- Hero Status Deck -->
  <div class="nd-hero">
    <div class="nd-hero-left">
      <div class="nd-hero-title-row">
        <span class="nd-status-pill nd-status-{st_cls}">
          <span class="nd-pulse-dot"></span>{st_text}
        </span>
        <h2 class="nd-hero-name">{html.escape(config_name)} · 指挥看板</h2>
        <span class="nd-hero-clock">{html.escape(day_tag)} · 刷新于 {now.strftime("%H:%M:%S")}</span>
      </div>
      <div class="nd-hero-sub">{html.escape(st_sub)}</div>
      <div class="nd-pill-row">{"".join(pills)}</div>
    </div>
  </div>

  {ap_warn}
  {akashi_tip}

  <!-- 4-Column KPI Telemetry -->
  <div class="nd-kpi-grid">
    <div class="nd-kpi nd-kpi-sky">
      <div class="nd-kpi-head">
        <span class="nd-kpi-label">今日出击 / 任务</span>
        <svg class="nd-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/>
        </svg>
      </div>
      <div class="nd-kpi-val">{battles} <span class="nd-kpi-unit">战</span></div>
      <div class="nd-kpi-foot">已调度 {tasks_cnt} 次 · 石油 {oil_str}</div>
    </div>

    <div class="nd-kpi nd-kpi-indigo">
      <div class="nd-kpi-head">
        <span class="nd-kpi-label">大世界行动力 / 黄币</span>
        <svg class="nd-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 3"/>
        </svg>
      </div>
      <div class="nd-kpi-val">{ap_str}</div>
      <div class="nd-kpi-foot">黄币 {yellow_str} · 紫币 {_format_num(metrics["latest_purple_coins"])}</div>
    </div>

    <div class="nd-kpi nd-kpi-emerald">
      <div class="nd-kpi-head">
        <span class="nd-kpi-label">绿猫识别 / 侵蚀1</span>
        <svg class="nd-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M12 2l3 7h7l-5.5 4.2L18.5 21 12 16.8 5.5 21l2-7.8L2 9h7z"/>
        </svg>
      </div>
      <div class="nd-kpi-val">{akashi_hits} <span class="nd-kpi-unit">次绿猫</span></div>
      <div class="nd-kpi-foot">侵蚀1 {cl1_runs} 轮 · 科研领取 {metrics["research_claimed"]} 项</div>
    </div>

    <div class="nd-kpi {health_cls}">
      <div class="nd-kpi-head">
        <span class="nd-kpi-label">运行健康度</span>
        <svg class="nd-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M22 12h-4l-3 9L9 3l-3 9H2"/>
        </svg>
      </div>
      <div class="nd-kpi-val">{health_val}</div>
      <div class="nd-kpi-foot">{html.escape(health_sub)}</div>
    </div>
  </div>

  <!-- Main 2-Column Workspace -->
  <div class="nd-main-grid">
    <!-- Left Column: Activity Chart + Fleet Morale -->
    <div class="nd-col">
      <div class="nd-card">
        <div class="nd-card-head">
          <div>
            <div class="nd-card-title">今日 24 小时活跃脉搏</div>
            <div class="nd-card-sub">青色为战斗场次 · 靛蓝为任务调度（悬停查看每小时明细）</div>
          </div>
          <div class="nd-legend">
            <span class="nd-lg-item"><i class="nd-lg-dot nd-lg-combat"></i>战斗</span>
            <span class="nd-lg-item"><i class="nd-lg-dot nd-lg-task"></i>任务</span>
          </div>
        </div>
        <div class="nd-chart-box">{chart_bars}</div>
      </div>

      <div class="nd-card">
        <div class="nd-card-head">
          <div>
            <div class="nd-card-title">舰队心情实时监测</div>
            <div class="nd-card-sub">按后宅楼层与誓约加成实时推算当前心情值</div>
          </div>
        </div>
        {morale_html}
      </div>
    </div>

    <!-- Right Column: Queue + Recent Feed -->
    <div class="nd-col">
      <div class="nd-card">
        <div class="nd-card-head">
          <div>
            <div class="nd-card-title">调度队列快照</div>
            <div class="nd-card-sub">运行 {len(running)} · 待执行 {len(pending)} · 冷却 {len(waiting)}</div>
          </div>
        </div>
        <div class="nd-q-list">{queue_html}</div>
      </div>

      <div class="nd-card">
        <div class="nd-card-head">
          <div>
            <div class="nd-card-title">关键运行动态</div>
            <div class="nd-card-sub">自动提炼任务、绿猫、科研与异常记录</div>
          </div>
          <span class="nd-chip">{'随机事件扫描: 开' if do_random_event else '随机事件扫描: 关'}</span>
        </div>
        <div class="nd-ev-list">{events_html}</div>
      </div>
    </div>
  </div>
</div>
"""
