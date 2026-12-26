"""Pure parser/classifier for all 15 official Azur Lane UR `进阶PT每日随机任务` entries.

Task pool verified identical across CN UR events (阿尔萨斯 / 虎 / 诺曼底 / 列克星敦II轻量化复刻)
from `CN/sharecfgdata/task_data_template.lua`.

On `page_mission` -> `活动` tab, Azur Lane does NOT render the task title (`进阶PT每日随机任务`);
only the description (`强化装备2次`), progress (`0/2`), and reward icon (5 UR tickets, or 10 on rerun)
are displayed. Therefore `parse_mission_card()` matches using BOTH:
1. Exact task description pattern + exact `total == expected_total`, AND
2. Reward badge count in (5, 10) (or pink UR ticket icon pixels fallback).
"""

import re
from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class ParsedRandomTask:
    task_key: str
    title: str
    desc: str
    current: int
    total: int

    @property
    def remain(self) -> int:
        return max(0, self.total - self.current)

    @property
    def completed(self) -> bool:
        return self.total > 0 and self.current >= self.total


# (task_key, default_total, regex_keywords) — ordered so more specific patterns come first.
RANDOM_TASK_PATTERNS = (
    ('clear_event_stage', 3, ('通过.*任意活动关卡', '任意活动关卡', '通过.*活动关卡')),
    ('enhance_equip', 2, ('强化装备', '装备强化')),
    ('commission', 2, ('完成军事委托', '军事委托')),
    ('exercise', 2, ('进行.*演习', '演习')),
    ('retire', 2, ('舰船退役', '退役')),
    ('gacha', 1, ('建造舰船',)),
    ('tactical', 2, ('战术训练', '战术学院')),
    ('sink_enemies', 20, ('击沉任意敌人', '击沉.*敌人')),
    ('dorm_feed', 5, ('后宅补充食物', '补充食物')),
    ('spend_oil', 300, ('累计消耗.*石油', '消耗.*石油')),
    ('enhance_ship', 5, ('舰船强化', '强化舰船')),
    ('open_box', 1, ('打开任意科技箱', '任意科技箱', '科技箱')),
    ('research', 1, ('进行.*科研', '科研')),
    ('dorm_interact', 1, ('与后宅的舰船互动', '后宅.*互动')),
    ('secretary_interact', 1, ('与秘书舰互动', '秘书舰.*互动', '秘书舰')),
)

TITLE_KEYWORDS = ('进阶PT每日随机', '每日随机任务', '每日随机进阶', '每日随机', '随机任务')
VALID_UR_TICKET_REWARDS = (5, 10)


def _normalize_text(text: str) -> str:
    if not text:
        return ''
    return re.sub(r'[\s\u3000·•.,，。:：;；!！?？\[\]（）()『』「」"\']+', '', str(text))


def is_random_daily_title(text: str) -> bool:
    norm = _normalize_text(text).upper()
    if not norm:
        return False
    return any(k.upper() in norm for k in TITLE_KEYWORDS)


def classify_random_task(desc: str) -> Tuple[Optional[str], int]:
    """Map OCR'd mission description text to (task_key, default_total)."""
    norm = _normalize_text(desc)
    if not norm:
        return None, 0
    for key, default_total, patterns in RANDOM_TASK_PATTERNS:
        for pat in patterns:
            if re.search(pat, norm):
                return key, default_total
    return None, 0


def parse_progress(text: str, default_total: int = 0) -> Tuple[int, int]:
    """Extract (current, total) from strings like '1/3', '0 / 300', '2／2', '1l3'."""
    raw = str(text or '').strip().replace('／', '/').replace('\\', '/').replace('l', '/').replace('I', '/')
    m = re.search(r'(\d+)\s*/\s*(\d+)', raw)
    if m:
        cur = int(m.group(1))
        total = int(m.group(2))
        if total > 0:
            return cur, total
    return 0, default_total


def parse_mission_card(
    desc: str,
    current: int,
    total: int,
    reward_count: Optional[int] = None,
    pink_pixels: int = 0,
    title: str = '进阶PT每日随机任务',
) -> Optional[ParsedRandomTask]:
    """Match a real `page_mission` -> `活动` card (which has no title line)."""
    task_key, expected_total = classify_random_task(desc)
    if not task_key:
        return None

    # Guard 1: reward must be 5 (normal UR event) or 10 (rerun), or pink UR ticket icon present.
    reward_ok = (reward_count in VALID_UR_TICKET_REWARDS) or (reward_count is None and pink_pixels >= 120) or (
        pink_pixels >= 200 and reward_count not in (150, 300, 500, 1000, 1500, 2000)
    )
    if not reward_ok:
        return None

    # Guard 2: if OCR read a valid `total`, it MUST match the official task target_num
    # (prevents colliding with e.g. `建造舰船3次。` when UR random daily is `建造舰船1次`).
    if total > 0 and total != expected_total:
        return None
    if total <= 0:
        total = expected_total

    cur = max(0, int(current))
    return ParsedRandomTask(
        task_key=task_key,
        title=title,
        desc=str(desc).strip(),
        current=cur,
        total=int(total),
    )


def parse_random_task_card(title: str, desc: str, progress_text: str = '') -> Optional[ParsedRandomTask]:
    """Legacy helper when an explicit title line is present."""
    if not is_random_daily_title(title):
        return None
    task_key, default_total = classify_random_task(desc)
    if not task_key:
        task_key, default_total = classify_random_task(f'{title}{desc}')
    if not task_key:
        return None
    cur, total = parse_progress(progress_text, default_total=default_total)
    if total <= 0:
        total = default_total
    return ParsedRandomTask(
        task_key=task_key,
        title=title.strip(),
        desc=desc.strip(),
        current=cur,
        total=total,
    )
