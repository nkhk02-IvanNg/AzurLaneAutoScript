"""Targeted automation for UR event `进阶PT每日随机任务` (5 tokens/day, 10 on rerun).

Calibrated against real CN 1080p->720p screenshots (`2026-12-27`):
- `page_mission` -> `活动` tab (`upper=6`):
  - Cards have NO title line; horizontal white bottom borders sit ~152px apart (`y=234, 386, 537, 689`).
  - Dynamic border detection handles arbitrary scroll offsets cleanly.
  - Desc box: `(240, yb-106, 610, yb-62)` via `cnocr`, `letter=(235,235,235), threshold=128`.
  - Progress box: `(580, yb-62, 672, yb-36)` via `DigitCounter`, `letter=(220,220,220), threshold=128`.
  - Reward count: `(755, yb-44, 836, yb-10)` via `Digit`, `letter=(255,255,255), threshold=128`.
- `page_storage` -> `装备` detail popup:
  - Orange `强化` button sits at `(659, 625, 819, 675)` — matches existing `UPGRADE_ENTER.png`
    crop `[624:674, 759:919]` with similarity `0.9688` (zero new asset PNGs needed).
"""

from contextlib import contextmanager
from typing import List, Optional

import cv2
import numpy as np

from module.base.button import Button
from module.base.timer import Timer
from module.combat.assets import GET_ITEMS_1, GET_ITEMS_2, GET_SHIP
from module.commission.commission import RewardCommission
from module.config.deep import deep_get
from module.dorm.dorm import RewardDorm
from module.event.base import EventBase
from module.event_random_daily.parser import ParsedRandomTask, parse_mission_card
from module.exercise.exercise import Exercise
from module.gacha.gacha_reward import RewardGacha
from module.gacha.ui import GachaUI
from module.logger import logger
from module.ocr.ocr import Digit, DigitCounter, Ocr
from module.research.research import RewardResearch
from module.retire.assets import IN_RETIREMENT_CHECK
from module.retire.enhancement import Enhancement
from module.retire.retirement import Retirement
from module.reward.assets import MISSION_MULTI, MISSION_SINGLE
from module.reward.reward import Reward
from module.storage.storage import EQUIPMENT_GRIDS, StorageFull, StorageHandler
from module.tactical.tactical_class import RewardTacticalClass
from module.ui.assets import BACK_ARROW, DORM_CHECK, STORAGE_CHECK
from module.storage.assets import DISASSEMBLE
from module.ui.page import page_build, page_dock, page_dorm, page_main, page_main_white, page_mission
from module.ui.scroll import Scroll
from module.ui.ui import UI

# ---- Calibrated 1280x720 CN regions ----
MISSION_LIST_SCROLL_AREA = Button(
    area=(1254, 90, 1264, 680), color=(), button=(1254, 90, 1264, 680), name='RANDOM_DAILY_SCROLL_AREA'
)
MISSION_LIST_SCROLL = Scroll(MISSION_LIST_SCROLL_AREA, color=(247, 211, 66), name='RANDOM_DAILY_SCROLL')

MISSION_DESC_X = (240, 610)
MISSION_PROGRESS_X = (580, 672)
MISSION_REWARD_X = (755, 836)
MISSION_ICON_X = (700, 830)
MISSION_CLAIM_X = (1090, 1245)

SECRETARY_TAP_AREA = Button(
    area=(540, 260, 740, 440), color=(), button=(540, 260, 740, 440), name='SECRETARY_TAP_AREA'
)

# Existing ALAS asset `./assets/cn/equipment/UPGRADE_ENTER.png` has the orange `强化` button at [624:674, 759:919].
UPGRADE_TEMPLATE_PATH = './assets/cn/equipment/UPGRADE_ENTER.png'
UPGRADE_TEMPLATE_CROP = (759, 624, 919, 674)  # (x1, y1, x2, y2)
STORAGE_EQUIP_POPUP_SEARCH = (630, 595, 855, 700)
UPGRADE_MATCH_THRESHOLD = 0.85

# Calibrated `强化 INFORM` confirmation popup (after clicking `强化` in storage equip detail):
# Header reads exact '强化', orange confirm button `强化 [coin] 20` sits at (651, 554, 943, 606) with ~8887 orange px.
UPGRADE_CONFIRM_HEADER = Button(area=(320, 102, 412, 142), color=(), button=(320, 102, 412, 142), name='UPGRADE_HDR')
UPGRADE_CONFIRM_BTN = Button(area=(651, 554, 943, 606), color=(), button=(651, 554, 943, 606), name='UPGRADE_CONFIRM')
UPGRADE_CANCEL_BTN = Button(area=(336, 554, 628, 606), color=(), button=(336, 554, 628, 606), name='UPGRADE_CANCEL')
UPGRADE_COST_OCR = Button(area=(810, 562, 895, 598), color=(), button=(810, 562, 895, 598), name='UPGRADE_COST')
UPGRADE_DONE_CONTINUE_BTN = Button(
    area=(560, 470, 720, 504), color=(), button=(560, 470, 720, 504), name='UPGRADE_DONE_CONTINUE'
)
UPGRADE_CONFIRM_ORANGE_MIN_PX = 5000
UPGRADE_MAX_SAFE_COIN_COST = 200

CALIBRATED_MISSION_AND_EQUIP = True

_UPGRADE_TPL_CACHE = None


def _get_upgrade_button_template():
    global _UPGRADE_TPL_CACHE
    if _UPGRADE_TPL_CACHE is None:
        raw = cv2.imread(UPGRADE_TEMPLATE_PATH)
        if raw is None:
            return None
        x1, y1, x2, y2 = UPGRADE_TEMPLATE_CROP
        # ALAS screenshots are RGB; cv2.imread returns BGR.
        _UPGRADE_TPL_CACHE = cv2.cvtColor(raw[y1:y2, x1:x2], cv2.COLOR_BGR2RGB)
    return _UPGRADE_TPL_CACHE


def find_upgrade_button_in_image(img_rgb, search_area):
    """Locate the orange `强化` button inside `search_area` using ALAS's UPGRADE_ENTER template.

    Returns:
        (sim, (x1, y1, x2, y2)) if matched >= threshold, else (best_sim, None).
    """
    tpl = _get_upgrade_button_template()
    if tpl is None or img_rgb is None:
        return 0.0, None
    sx1, sy1, sx2, sy2 = search_area
    sub = img_rgb[sy1:sy2, sx1:sx2]
    th, tw = tpl.shape[:2]
    if sub.shape[0] < th or sub.shape[1] < tw:
        return 0.0, None
    res = cv2.matchTemplate(sub, tpl, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    if max_val >= UPGRADE_MATCH_THRESHOLD:
        bx1 = sx1 + int(max_loc[0])
        by1 = sy1 + int(max_loc[1])
        return float(max_val), (bx1, by1, bx1 + tw, by1 + th)
    return float(max_val), None


def is_upgrade_confirm_popup(img_rgb) -> tuple:
    """Verify the `强化 INFORM` modal is open and return (ok, coin_cost, header_text, orange_px)."""
    if img_rgb is None:
        return False, 0, '', 0
    hdr = Ocr(UPGRADE_CONFIRM_HEADER, lang='cnocr', letter=(235, 235, 235), threshold=128, name='UPGRADE_HDR').ocr(
        img_rgb
    )
    x1, y1, x2, y2 = UPGRADE_CONFIRM_BTN.area
    sub = img_rgb[y1:y2, x1:x2]
    r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    orange_px = int(np.sum((r > 180) & (g > 110) & (b < 100)))
    ok = ('强化' in str(hdr)) and (orange_px >= UPGRADE_CONFIRM_ORANGE_MIN_PX)
    cost = Digit(UPGRADE_COST_OCR, letter=(240, 240, 240), threshold=128, name='UPGRADE_COST').ocr(img_rgb) if ok else 0
    return ok, int(cost or 0), str(hdr), orange_px


def is_upgrade_done_popup(img_rgb) -> bool:
    """Detect the full-screen `强化完成 COMPLETED` (`点击继续`) overlay shown after each enhance step."""
    if img_rgb is None:
        return False
    txt = Ocr(
        UPGRADE_DONE_CONTINUE_BTN, lang='cnocr', letter=(220, 220, 220), threshold=100, name='UPGRADE_DONE_CNT'
    ).ocr(img_rgb)
    return '继续' in str(txt) or '点击' in str(txt)


def is_upgrade_maxed_popup(img_rgb) -> bool:
    """Detect the `到达强化上限` banner shown when a common item is already at max enhance level (+3)."""
    if img_rgb is None:
        return False
    txt = Ocr(
        UPGRADE_DONE_CONTINUE_BTN, lang='cnocr', letter=(220, 220, 220), threshold=100, name='UPGRADE_MAX_CHK'
    ).ocr(img_rgb)
    return '上限' in str(txt) or '到达强化' in str(txt)


def count_yellow_bar_tip_pixels(img_rgb, yb: int) -> int:
    """Count solid gold progress-bar pixels at the right tip (x=610..660); >=200 means COMPLETE."""
    y1 = max(0, yb - 34)
    y2 = max(y1 + 1, yb - 18)
    tip = img_rgb[y1:y2, 610:660]
    r, g, b = tip[:, :, 0], tip[:, :, 1], tip[:, :, 2]
    return int(np.sum((r > 200) & (g > 170) & (b < 120)))


def detect_mission_card_bottoms(img_rgb) -> List[int]:
    """Detect visible `page_mission` card white horizontal bottom borders dynamically."""
    # Check neutral white/cool border lines (exclude bright yellow COMPLETE progress bars where R >> B).
    strip = img_rgb[:, 200:1000, :].astype(np.int16)
    gray = strip.mean(axis=2)
    cool_mask = (gray > 145) & ((strip[:, :, 0] - strip[:, :, 2]) < 25)
    row_ratio = np.mean(cool_mask, axis=1)
    borders = np.where(row_ratio > 0.55)[0]
    groups = []
    for y in borders:
        if y < 190 or y > 712:
            continue
        if not groups or y > groups[-1][-1] + 5:
            groups.append([int(y)])
        else:
            groups[-1].append(int(y))
    return [int(np.mean(g)) for g in groups]


def count_pink_ticket_pixels(img_rgb, yb: int) -> int:
    """Count pink/magenta UR ticket pixels inside a mission row's reward icon."""
    y1 = max(0, yb - 128)
    y2 = max(y1 + 1, yb - 23)
    icon = img_rgb[y1:y2, MISSION_ICON_X[0]:MISSION_ICON_X[1]]
    r, g, b = icon[:, :, 0], icon[:, :, 1], icon[:, :, 2]
    return int(np.sum((r > 180) & (g < 170) & (b > 160)))


def scan_mission_rows_from_image(img_rgb) -> Optional[tuple]:
    """Scan a 1280x720 RGB `page_mission` -> `活动` screenshot for `进阶PT每日随机任务`.

    Returns:
        (ParsedRandomTask, claim_button) if found, else None.
    """
    bottoms = detect_mission_card_bottoms(img_rgb)
    for idx, yb in enumerate(bottoms):
        b_desc = Button(
            area=(MISSION_DESC_X[0], max(0, yb - 106), MISSION_DESC_X[1], max(1, yb - 62)),
            color=(),
            button=(MISSION_DESC_X[0], max(0, yb - 106), MISSION_DESC_X[1], max(1, yb - 62)),
            name=f'RDT_DESC_{idx}',
        )
        b_prog = Button(
            area=(MISSION_PROGRESS_X[0], max(0, yb - 62), MISSION_PROGRESS_X[1], max(1, yb - 36)),
            color=(),
            button=(MISSION_PROGRESS_X[0], max(0, yb - 62), MISSION_PROGRESS_X[1], max(1, yb - 36)),
            name=f'RDT_PROG_{idx}',
        )
        b_rew = Button(
            area=(MISSION_REWARD_X[0], max(0, yb - 44), MISSION_REWARD_X[1], max(1, yb - 10)),
            color=(),
            button=(MISSION_REWARD_X[0], max(0, yb - 44), MISSION_REWARD_X[1], max(1, yb - 10)),
            name=f'RDT_REW_{idx}',
        )
        desc = Ocr(b_desc, lang='cnocr', letter=(235, 235, 235), threshold=128, name=b_desc.name).ocr(img_rgb)
        if not desc:
            continue
        bar_tip_yellow = count_yellow_bar_tip_pixels(img_rgb, yb)
        if bar_tip_yellow >= 200:
            cur, total = 0, 0  # `COMPLETE` row hides numeric `n/n`; parser fills expected_total below.
        else:
            cur, _, total = DigitCounter(b_prog, letter=(220, 220, 220), threshold=128, name=b_prog.name).ocr(img_rgb)
        rew = Digit(b_rew, letter=(255, 255, 255), threshold=128, name=b_rew.name).ocr(img_rgb)
        pink = count_pink_ticket_pixels(img_rgb, yb)
        parsed = parse_mission_card(desc, cur, total, reward_count=rew or None, pink_pixels=pink)
        if parsed is not None:
            if bar_tip_yellow >= 200:
                parsed = ParsedRandomTask(
                    task_key=parsed.task_key,
                    title=parsed.title,
                    desc=parsed.desc,
                    current=parsed.total,
                    total=parsed.total,
                )
            claim_btn = Button(
                area=(MISSION_CLAIM_X[0], max(0, yb - 110), MISSION_CLAIM_X[1], max(1, yb - 24)),
                color=(),
                button=(MISSION_CLAIM_X[0], max(0, yb - 110), MISSION_CLAIM_X[1], max(1, yb - 24)),
                name=f'RDT_CLAIM_{idx}',
            )
            logger.info(
                f'Found random daily task row {idx} (yb={yb}): key={parsed.task_key}, '
                f'desc="{parsed.desc}", progress={parsed.current}/{parsed.total}, '
                f'rew={rew}, pink={pink}, bar_tip_yellow={bar_tip_yellow}'
            )
            return parsed, claim_btn
    return None


class EventRandomDaily(UI):
    def _opt(self, key: str, default):
        return deep_get(self.config.data, f'EventRandomDaily.EventRandomDaily.{key}', default=default)

    @contextmanager
    def _temp_config(self, overrides: dict):
        saved = {}
        for k, v in overrides.items():
            if hasattr(self.config, k):
                saved[k] = getattr(self.config, k)
            setattr(self.config, k, v)
        try:
            yield
        finally:
            for k, v in saved.items():
                setattr(self.config, k, v)

    def _scan_visible_mission_rows(self) -> Optional[tuple]:
        return scan_mission_rows_from_image(self.device.image)

    def find_random_daily_task(self, max_pages: int = 8) -> Optional[tuple]:
        """Navigate to `page_mission` -> `活动` tab and scan for `进阶PT每日随机任务`."""
        self.ui_ensure(page_mission)
        reward_helper = Reward(self.config, self.device)
        reward_helper.reward_side_navbar_ensure(upper=6)
        self.device.sleep(0.4)
        self.device.screenshot()

        if MISSION_LIST_SCROLL.appear(main=self):
            MISSION_LIST_SCROLL.set_top(main=self, skip_first_screenshot=True)

        for page in range(max_pages):
            self.device.screenshot()
            hit = self._scan_visible_mission_rows()
            if hit is not None:
                return hit
            if not MISSION_LIST_SCROLL.appear(main=self) or MISSION_LIST_SCROLL.at_bottom(main=self):
                break
            logger.info(f'Random daily task not on page {page + 1}, scrolling down')
            MISSION_LIST_SCROLL.next_page(main=self)

        return None

    def _claim_mission_rewards(self):
        """Claim completed mission rewards on `page_mission` -> `活动` tab."""
        self.ui_ensure(page_mission)
        reward_helper = Reward(self.config, self.device)
        reward_helper.reward_side_navbar_ensure(upper=6)
        timeout = Timer(2, count=5).start()
        for _ in self.loop():
            if self.appear_then_click(MISSION_MULTI, offset=(20, 20), interval=2):
                timeout.reset()
                continue
            if self.match_template_color(MISSION_SINGLE, offset=(50, 200)):
                self.device.click(MISSION_SINGLE)
                timeout.reset()
                continue
            if self.appear_then_click(GET_ITEMS_1, offset=(30, 30), interval=1):
                timeout.reset()
                continue
            if self.appear_then_click(GET_ITEMS_2, offset=(30, 30), interval=1):
                timeout.reset()
                continue
            if self.appear_then_click(GET_SHIP, offset=(20, 20), interval=1):
                timeout.reset()
                continue
            if timeout.reached():
                break

    def _resolve_active_event_folder(self) -> str:
        for path in ('EventSp.Campaign.Event', 'Event.Campaign.Event', 'EventA.Campaign.Event'):
            folder = deep_get(self.config.data, path, default='')
            if folder and folder != 'campaign_main':
                return str(folder)
        return ''

    def _do_clear_event_stage(self, remain: int) -> str:
        folder = self._resolve_active_event_folder()
        stage = str(self._opt('EventStage', 'A1') or 'A1').strip().lower()
        if not folder:
            logger.warning('No active event folder configured in EventSp/Event; cannot run event stage')
            return 'delay'
        logger.info(f'Running event stage {stage} in {folder} x {remain}')
        event = EventBase(self.config, self.device)
        event = event.get_capsule_event(folder) or event
        with self._temp_config({'Campaign_Event': folder, 'Campaign_Name': stage, 'Campaign_Mode': 'normal'}):
            event.run_stage(stage, folder=folder, total=max(1, remain))
        return 'done' if event.run_count >= remain else 'delay'

    def _do_secretary_interact(self, remain: int) -> str:
        self.ui_ensure(page_main)
        for _ in range(max(1, remain)):
            logger.info('Tapping secretary ship center area')
            self.device.click(SECRETARY_TAP_AREA)
            self.device.sleep(1.5)
            if self.appear(page_main_white.check_button, offset=(30, 30)) or self.appear(
                page_main.check_button, offset=(30, 30)
            ):
                continue
            self.device.click(SECRETARY_TAP_AREA)
            self.device.sleep(0.8)
        return 'done'

    def _do_dorm_interact(self, remain: int) -> str:
        dorm = RewardDorm(self.config, self.device)
        self.ui_ensure(page_dorm)
        self.device.sleep(0.8)
        self.device.screenshot()
        count = dorm._dorm_receive_click()
        logger.info(f'Dorm interact clicked {count} love/coin bubble(s)')
        return 'done' if count > 0 else 'delay'

    def _do_dorm_feed(self, remain: int) -> str:
        if not self._opt('AllowDormFeed', True):
            logger.info('AllowDormFeed disabled; delaying')
            return 'delay'
        dorm = RewardDorm(self.config, self.device)
        self.ui_ensure(page_dorm)
        dorm.dorm_feed_enter()
        try:
            food, fill = dorm.dorm_food_get()
            if not food or food[0].amount <= 0:
                logger.warning('No cheapest dorm food (1000 unit) available; delaying')
                return 'delay'
            if fill < 1000:
                logger.info(f'Dorm food storage almost full (to_fill={fill} < 1000); delaying 60m')
                return 'delay_long'
            clicks = min(max(1, remain), food[0].amount, fill // 1000)
            logger.info(f'Feeding dorm cheapest food x {clicks} (to_fill={fill})')
            btn = dorm._dorm_food.buttons[0]
            for _ in range(clicks):
                self.device.click(btn)
                self.device.sleep((0.45, 0.7))
            return 'done' if clicks >= remain else 'delay'
        finally:
            self.ui_back(DORM_CHECK)

    def _do_open_box(self, remain: int) -> str:
        if not self._opt('AllowOpenBox', True):
            logger.info('AllowOpenBox disabled; delaying')
            return 'delay'
        storage = StorageHandler(self.config, self.device)
        storage.ui_goto_storage()
        storage._storage_enter_material()
        storage._wait_until_storage_stable()
        rarities = (1, 2) if self._opt('AllowBoxT2Fallback', False) else (1,)
        opened = 0
        for rarity in rarities:
            if opened >= remain:
                break
            try:
                used = storage._storage_use_box_execute(rarity=rarity, amount=remain - opened)
                opened += used
            except StorageFull:
                logger.warning('Storage full while trying to open tech box')
                return 'delay'
        logger.info(f'Opened {opened}/{remain} tech box(es)')
        return 'done' if opened >= remain else 'delay'

    def _enter_retirement(self, retire: Retirement, timeout: float = 12.0) -> bool:
        """Navigate to `page_build` and enter the retirement dock (`IN_RETIREMENT_CHECK`) via the sidebar's bottom tab."""
        self.ui_ensure(page_build)
        gacha_ui = GachaUI(self.config, self.device)
        end_timer = Timer(timeout).start()
        click_interval = Timer(2.5)
        skip_first = True
        while True:
            if skip_first:
                skip_first = False
            else:
                self.device.screenshot()

            if retire.handle_game_tips():
                end_timer.reset()
                click_interval.clear()
                continue
            if self.appear(IN_RETIREMENT_CHECK, offset=(20, 20)):
                return True
            if end_timer.reached():
                logger.warning('Failed to enter retirement view (`IN_RETIREMENT_CHECK`) from page_build; aborting safely')
                return False

            _, minimum, maximum = gacha_ui._gacha_side_navbar.get_info(main=gacha_ui)
            if minimum is not None and maximum is not None and maximum >= 3 and click_interval.reached():
                retire_btn = gacha_ui._gacha_side_navbar.grids.buttons[maximum]
                logger.info(f'Entering retirement via {retire_btn} (gacha sidebar range {(minimum, maximum)})')
                self.device.click(retire_btn)
                click_interval.reset()

    def _do_retire(self, remain: int) -> str:
        if not self._opt('AllowRetire', True):
            logger.info('AllowRetire disabled; delaying')
            return 'delay'
        retire = Retirement(self.config, self.device)
        if not self._enter_retirement(retire):
            return 'delay'
        try:
            retire.handle_dock_cards_loading()
            if not self.appear(IN_RETIREMENT_CHECK, offset=(20, 20)):
                logger.warning('Lost retirement view (`IN_RETIREMENT_CHECK`) after dock load; aborting safely')
                return 'delay'
            retired = retire.retire_ships_old(amount=max(1, remain), rarity=('N',))
            logger.info(f'Retired {retired}/{remain} common (N) ship(s)')
            return 'done' if retired >= remain else 'delay'
        finally:
            self.device.screenshot()
            if self.appear(IN_RETIREMENT_CHECK, offset=(20, 20)):
                retire._retirement_quit()

    def _do_enhance_ship(self, remain: int) -> str:
        if not self._opt('AllowEnhanceShip', True):
            logger.info('AllowEnhanceShip disabled; delaying')
            return 'delay'
        enh = Enhancement(self.config, self.device)
        self.ui_ensure(page_dock)
        enh.handle_dock_cards_loading()
        enhanced = enh.enhance_ships()
        logger.info(f'Enhanced ship batch result: {enhanced}')
        return 'done' if enhanced > 0 else 'delay'

    def _wait_upgrade_confirm_popup(self, timeout: float = 5.5) -> tuple:
        """Poll until the `强化 INFORM` modal finishes animating in/refreshing (dismissing `强化完成` if shown)."""
        timer = Timer(timeout).start()
        last = (False, 0, '', 0)
        while not timer.reached():
            self.device.screenshot()
            if is_upgrade_maxed_popup(self.device.image):
                logger.info('Selected equipment reached max enhance level (`到达强化上限`)')
                return False, -1, '到达强化上限', 0
            if is_upgrade_done_popup(self.device.image):
                logger.info('Dismissing `强化完成` overlay')
                self.device.click(BACK_ARROW, control_check=False)
                self.device.sleep(0.6)
                continue
            last = is_upgrade_confirm_popup(self.device.image)
            if last[0]:
                return last
            self.device.sleep(0.35)
        return last

    def _close_equip_upgrade_modals(self, timeout: float = 10.0):
        """Close `强化完成`, `强化 INFORM`, and equipment detail popups cleanly back to `page_storage`."""
        timer = Timer(timeout).start()
        attempts = 0
        while not timer.reached() and attempts < 10:
            attempts += 1
            self.device.screenshot()
            if self.appear(DISASSEMBLE, offset=(20, 20)):
                return True
            if is_upgrade_done_popup(self.device.image):
                logger.info('Dismissing `强化完成` overlay')
                self.device.click(BACK_ARROW if attempts % 2 == 1 else UPGRADE_DONE_CONTINUE_BTN, control_check=False)
                self.device.sleep(0.6)
                continue
            ok, _, _, _ = is_upgrade_confirm_popup(self.device.image)
            if ok:
                logger.info('Closing `强化 INFORM` modal via `取消`')
                self.device.click(UPGRADE_CANCEL_BTN, control_check=False)
                self.device.sleep(0.6)
                continue
            _, detail_box = find_upgrade_button_in_image(self.device.image, STORAGE_EQUIP_POPUP_SEARCH)
            if detail_box is not None:
                logger.info('Closing equipment detail popup by tapping blank left margin')
                self.device.click(
                    Button(area=(80, 300, 180, 420), color=(), button=(80, 300, 180, 420), name='EQUIP_CLOSE'),
                    control_check=False,
                )
                self.device.sleep(0.5)
                continue
            if self.appear(STORAGE_CHECK, offset=(20, 20)):
                return True
            # Fallback: alternate BACK_ARROW and center continue region for any completion overlay.
            self.device.click(BACK_ARROW if attempts % 2 == 1 else UPGRADE_DONE_CONTINUE_BTN, control_check=False)
            self.device.sleep(0.5)
        logger.warning('Timed out closing equip upgrade modal; attempting BACK_ARROW fallback')
        self.device.click(BACK_ARROW)
        self.device.sleep(0.5)
        return False

    def _do_enhance_equip(self, remain: int) -> str:
        if not self._opt('AllowEquipEnhance', True):
            logger.info('AllowEquipEnhance disabled; delaying')
            return 'delay'
        storage = StorageHandler(self.config, self.device)
        storage.ui_goto_storage()
        storage._storage_enter_equipment()
        storage.equipment_filter_set(rarity='common')
        self.device.click(EQUIPMENT_GRIDS[(0, 0)])
        self.device.sleep(0.6)
        self.device.screenshot()

        sim, box = find_upgrade_button_in_image(self.device.image, STORAGE_EQUIP_POPUP_SEARCH)
        if box is None:
            logger.warning(
                f'Storage equip popup `强化` button template match too low (sim={sim:.3f}); aborting safely'
            )
            self._close_equip_upgrade_modals()
            return 'delay'

        logger.info(f'Matched storage equip `强化` button (sim={sim:.3f}) at {box}')
        enter_btn = Button(area=box, color=(), button=box, name='STORAGE_EQUIP_UPGRADE')
        self.device.click(enter_btn)
        self.device.sleep(0.6)

        upgraded = 0
        for idx in range(max(1, remain)):
            ok, cost, hdr, orange_px = self._wait_upgrade_confirm_popup(timeout=4.5)
            if not ok:
                logger.warning(
                    f'Upgrade confirm popup not detected on step {idx + 1}/{remain} '
                    f'(hdr="{hdr}", orange_px={orange_px})'
                )
                break
            if cost > UPGRADE_MAX_SAFE_COIN_COST:
                logger.warning(
                    f'Upgrade coin cost {cost} exceeds safe limit {UPGRADE_MAX_SAFE_COIN_COST}; aborting safely'
                )
                break
            self.device.click(UPGRADE_CONFIRM_BTN)
            upgraded += 1
            logger.info(f'Enhanced common equipment step {upgraded}/{remain} (cost={cost}, orange_px={orange_px})')
            # Wait for the `强化成功` flash animation before polling step `idx + 2`.
            self.device.sleep(1.2)

        self._close_equip_upgrade_modals()
        return 'recheck' if upgraded > 0 else 'delay'

    def _do_gacha(self, remain: int) -> str:
        gacha = RewardGacha(self.config, self.device)
        with self._temp_config({'Gacha_Amount': max(1, remain)}):
            ok = gacha.gacha_run()
        return 'done' if ok else 'delay'

    def _do_commission(self, remain: int) -> str:
        RewardCommission(self.config, self.device).run()
        return 'recheck'

    def _do_exercise(self, remain: int) -> str:
        Exercise(self.config, self.device).run()
        return 'recheck'

    def _do_tactical(self, remain: int) -> str:
        RewardTacticalClass(self.config, self.device).run()
        return 'recheck'

    def _do_research(self, remain: int) -> str:
        RewardResearch(self.config, self.device).run()
        return 'recheck'

    def _do_combat_passive(self, task_key: str, remain: int) -> str:
        main_on = bool(deep_get(self.config.data, 'Main.Scheduler.Enable', default=False))
        event_on = bool(deep_get(self.config.data, 'Event.Scheduler.Enable', default=False))
        if main_on or event_on:
            logger.info(f'{task_key} (remain={remain}) will finish naturally via Main/Event; delaying 30m')
            return 'delay'
        if self._opt('AllowCombatFallback', False):
            runs = 1 if task_key == 'spend_oil' else 2
            return self._do_clear_event_stage(runs)
        logger.info(f'{task_key} requires combat and AllowCombatFallback=False; delaying 30m')
        return 'delay'

    def execute_task(self, task: ParsedRandomTask) -> str:
        remain = max(1, task.remain)
        handlers = {
            'clear_event_stage': self._do_clear_event_stage,
            'enhance_equip': self._do_enhance_equip,
            'commission': self._do_commission,
            'exercise': self._do_exercise,
            'retire': self._do_retire,
            'gacha': self._do_gacha,
            'tactical': self._do_tactical,
            'dorm_feed': self._do_dorm_feed,
            'enhance_ship': self._do_enhance_ship,
            'open_box': self._do_open_box,
            'research': self._do_research,
            'dorm_interact': self._do_dorm_interact,
            'secretary_interact': self._do_secretary_interact,
        }
        if task.task_key in ('sink_enemies', 'spend_oil'):
            return self._do_combat_passive(task.task_key, remain)
        fn = handlers.get(task.task_key)
        if fn is None:
            logger.warning(f'No handler for random daily task key: {task.task_key}')
            return 'delay'
        return fn(remain)

    def run(self):
        logger.hr('Event random daily', level=1)
        found = self.find_random_daily_task()
        if found is None:
            logger.info(
                'No active `进阶PT每日随机任务` found on `page_mission` -> `活动` tab (already claimed or no UR event)'
            )
            self.config.task_delay(server_update=True)
            return

        task, _ = found
        if task.completed:
            logger.info(f'Random daily task `{task.task_key}` already completed ({task.current}/{task.total}), claiming')
            self._claim_mission_rewards()
            self.config.task_delay(server_update=True)
            return

        status = self.execute_task(task)
        if status in ('done', 'recheck'):
            recheck = self.find_random_daily_task()
            if recheck is None or recheck[0].completed:
                logger.info('Random daily task verified complete, claiming reward')
                self._claim_mission_rewards()
                self.config.task_delay(server_update=True)
                return
            logger.info(
                f'Random daily task `{recheck[0].task_key}` still in progress '
                f'({recheck[0].current}/{recheck[0].total}); delaying 30m'
            )
            self.config.task_delay(minute=30)
            return

        if status == 'delay_long':
            self.config.task_delay(minute=60)
        else:
            self.config.task_delay(minute=30)
