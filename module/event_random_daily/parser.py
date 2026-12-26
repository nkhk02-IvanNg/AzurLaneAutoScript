"""Pure parser/classifier for all 15 official Azur Lane UR `进阶PT每日随机任务` entries.

Task pool verified identical across CN UR events (阿尔萨斯 / 虎 / 诺曼底 / 列克星敦II轻量化复刻)
from `CN/sharecfgdata/task_data_template.lua`.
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
    ('clear_event_stage', 3, ('活动关卡', '任意活动', '通过.*活动')),
    ('enhance_equip', 2, ('强化装备', '装备强化')),
    ('commission', 2, ('军事委托', '委托')),
    ('exercise', 2, ('演习',)),
    ('retire', 2, ('舰船退役', '退役')),
    ('gacha', 1, ('建造舰船', '建造')),
    ('tactical', 2, ('战术训练', '战术学院', '战术')),
    ('sink_enemies', 20, ('击沉.*敌人', '击沉', '任意敌人')),
    ('dorm_feed', 5, ('补充食物', '后宅.*食物', '食物')),
    ('spend_oil', 300, ('消耗.*石油', '石油')),
    ('enhance_ship', 5, ('舰船强化', '强化舰船')),
    ('open_box', 1, ('科技箱', '打开.*箱')),
    ('research', 1, ('科研',)),
    ('dorm_interact', 1, ('后宅.*互动', '后宅的舰船')),
    ('secretary_interact', 1, ('秘书舰.*互动', '秘书舰')),
)

TITLE_KEYWORDS = ('进阶PT每日随机', '每日随机任务', '每日随机进阶', '每日随机', '随机任务')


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
    """Extract (current, total) from strings like '1/3', '0 / 300', '213' (OCR misread slash)."""
    raw = str(text or '').strip().replace('／', '/').replace('\\', '/').replace('l', '/').replace('I', '/')
    m = re.search(r'(\d+)\s*/\s*(\d+)', raw)
    if m:
        cur = int(m.group(1))
        total = int(m.group(2))
        if total > 0:
            return cur, total
    return 0, default_total


def parse_random_task_card(title: str, desc: str, progress_text: str = '') -> Optional[ParsedRandomTask]:
    """Return ParsedRandomTask if card matches `进阶PT每日随机任务`, else None."""
    if not is_random_daily_title(title):
        return None
    task_key, default_total = classify_random_task(desc)
    if not task_key:
        # Try combined text in case title/desc OCR lines overlapped slightly.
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
