"""Targeted automation for UR event `进阶PT每日随机任务` (5 tokens/day, 10 on rerun).

Design goals:
- Zero edits to upstream core modules (`reward.py`, `storage.py`, `dorm.py`, `retire/*`, `event/*`).
- Scans `page_mission` -> `活动` tab (`upper=6`) so it works across all past/current/future UR events
  without depending on volatile event banner layouts or left-sidebar tab ordering.
- Strictly resource-safe: only executes the single random task rolled today, and aborts `enhance_equip`
  unless OCR explicitly confirms the `强化` button on a filtered common (N) item.
"""

import re
from contextlib import contextmanager
from typing import Optional

from module.base.button import Button
from module.base.timer import Timer
from module.combat.assets import GET_ITEMS_1, GET_ITEMS_2, GET_SHIP
from module.commission.commission import RewardCommission
from module.config.deep import deep_get
from module.dorm.dorm import RewardDorm
from module.event.base import EventBase
from module.event_random_daily.parser import ParsedRandomTask, parse_random_task_card
from module.exercise.exercise import Exercise
from module.gacha.gacha_reward import RewardGacha
from module.logger import logger
from module.ocr.ocr import Ocr
from module.research.research import RewardResearch
from module.retire.enhancement import Enhancement
from module.retire.retirement import Retirement
from module.reward.assets import MISSION_MULTI, MISSION_SINGLE
from module.reward.reward import Reward
from module.storage.storage import EQUIPMENT_GRIDS, StorageFull, StorageHandler
from module.tactical.tactical_class import RewardTacticalClass
from module.ui.assets import BACK_ARROW, DORM_CHECK
from module.ui.page import page_dock, page_dorm, page_main, page_main_white, page_mission
from module.ui.scroll import Scroll
from module.ui.ui import UI

# ---- Calibration regions (1280x720 CN baseline) ----
# Derived from `module/reward/assets.py` (MISSION_SINGLE row 1: y=133..163, MISSION_UNFINISH: y=122..154).
# Verify/refine against a live `page_mission` -> `活动` screenshot before setting Scheduler.Enable=true.
MISSION_LIST_SCROLL_AREA = Button(
    area=(1254, 90, 1264, 680), color=(), button=(1254, 90, 1264, 680), name='RANDOM_DAILY_SCROLL_AREA'
)
MISSION_LIST_SCROLL = Scroll(MISSION_LIST_SCROLL_AREA, color=(247, 211, 66), name='RANDOM_DAILY_SCROLL')

# Visible mission cards on `page_mission` (4-5 rows fit on screen; step ~116px starting ~y=88).
MISSION_ROW_Y_START = 88
MISSION_ROW_STEP = 116
MISSION_ROW_COUNT = 5
MISSION_TITLE_X = (255, 845)
MISSION_DESC_X = (255, 845)
MISSION_PROGRESS_X = (860, 1020)
MISSION_CLAIM_X = (1035, 1205)

# Safe secretary tap region in the center of `page_main` / `page_main_white`.
SECRETARY_TAP_AREA = Button(
    area=(540, 260, 740, 440), color=(), button=(540, 260, 740, 440), name='SECRETARY_TAP_AREA'
)

# Equipment detail popup regions after clicking EQUIPMENT_GRIDS[0, 0] in `page_storage` -> equipment.
# Guarded by explicit OCR verification (`'强化' in text`) before any click is sent!
EQUIP_ENHANCE_BTN = Button(
    area=(620, 490, 860, 620), color=(), button=(620, 490, 860, 620), name='EQUIP_ENHANCE_BTN'
)
EQUIP_ENHANCE_CONFIRM_BTN = Button(
    area=(710, 520, 960, 660), color=(), button=(710, 520, 960, 660), name='EQUIP_ENHANCE_CONFIRM_BTN'
)

# Update this flag to True after verifying coordinates against real CN screenshots.
CALIBRATED_MISSION_AND_EQUIP = False


class EventRandomDaily(UI):
    def _opt(self, key: str, default):
        return deep_get(self.config.data, f'EventRandomDaily.EventRandomDaily.{key}', default=default)

    @contextmanager
    def _temp_config(self, overrides: dict):
        """Temporarily override attributes on `self.config` without persisting them."""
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

    def _row_buttons(self, idx: int):
        y0 = MISSION_ROW_Y_START + idx * MISSION_ROW_STEP
        title_btn = Button(
            area=(MISSION_TITLE_X[0], y0, MISSION_TITLE_X[1], y0 + 38),
            color=(),
            button=(MISSION_TITLE_X[0], y0, MISSION_TITLE_X[1], y0 + 38),
            name=f'RDT_TITLE_{idx}',
        )
        desc_btn = Button(
            area=(MISSION_DESC_X[0], y0 + 38, MISSION_DESC_X[1], y0 + 82),
            color=(),
            button=(MISSION_DESC_X[0], y0 + 38, MISSION_DESC_X[1], y0 + 82),
            name=f'RDT_DESC_{idx}',
        )
        prog_btn = Button(
            area=(MISSION_PROGRESS_X[0], y0 + 20, MISSION_PROGRESS_X[1], y0 + 72),
            color=(),
            button=(MISSION_PROGRESS_X[0], y0 + 20, MISSION_PROGRESS_X[1], y0 + 72),
            name=f'RDT_PROG_{idx}',
        )
        claim_btn = Button(
            area=(MISSION_CLAIM_X[0], y0 + 18, MISSION_CLAIM_X[1], y0 + 78),
            color=(),
            button=(MISSION_CLAIM_X[0], y0 + 18, MISSION_CLAIM_X[1], y0 + 78),
            name=f'RDT_CLAIM_{idx}',
        )
        return title_btn, desc_btn, prog_btn, claim_btn

    def _scan_visible_mission_rows(self) -> Optional[tuple]:
        """OCR visible mission cards on `page_mission` -> `活动` tab.

        Returns:
            (ParsedRandomTask, claim_btn) if found, else None.
        """
        img = self.device.image
        for idx in range(MISSION_ROW_COUNT):
            title_btn, desc_btn, prog_btn, claim_btn = self._row_buttons(idx)
            title = Ocr(title_btn, lang='cnocr', name=title_btn.name).ocr(img)
            if not title:
                continue
            desc = Ocr(desc_btn, lang='cnocr', name=desc_btn.name).ocr(img)
            prog = Ocr(prog_btn, lang='cnocr', alphabet='0123456789/', name=prog_btn.name).ocr(img)
            parsed = parse_random_task_card(title, desc, prog)
            if parsed is not None:
                logger.info(
                    f'Found random daily task on row {idx}: key={parsed.task_key}, '
                    f'desc="{parsed.desc}", progress={parsed.current}/{parsed.total}'
                )
                return parsed, claim_btn
        return None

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
            # Clear potential dialogue bubble on white/legacy main page.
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
        self.ui_back(DORM_CHECK)
        return 'done' if clicks >= remain else 'delay'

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

    def _do_retire(self, remain: int) -> str:
        if not self._opt('AllowRetire', True):
            logger.info('AllowRetire disabled; delaying')
            return 'delay'
        retire = Retirement(self.config, self.device)
        self.ui_ensure(page_dock)
        retired = retire.retire_ships_old(amount=max(1, remain), rarity=('N',))
        logger.info(f'Retired {retired}/{remain} common (N) ship(s)')
        return 'done' if retired >= remain else 'delay'

    def _do_enhance_ship(self, remain: int) -> str:
        if not self._opt('AllowEnhanceShip', True):
            logger.info('AllowEnhanceShip disabled; delaying')
            return 'delay'
        enh = Enhancement(self.config, self.device)
        self.ui_ensure(page_dock)
        enhanced = enh.enhance_ships()
        logger.info(f'Enhanced ship batch result: {enhanced}')
        return 'done' if enhanced > 0 else 'delay'

    def _do_enhance_equip(self, remain: int) -> str:
        if not self._opt('AllowEquipEnhance', True):
            logger.info('AllowEquipEnhance disabled; delaying')
            return 'delay'
        if not CALIBRATED_MISSION_AND_EQUIP:
            logger.warning(
                'EQUIP_ENHANCE_BTN is awaiting screenshot calibration; '
                'skipping equip enhance safely instead of guessing coordinates.'
            )
            return 'delay'
        storage = StorageHandler(self.config, self.device)
        storage.ui_goto_storage()
        storage._storage_enter_equipment()
        storage.equipment_filter_set(rarity='common')
        self.device.click(EQUIPMENT_GRIDS[(0, 0)])
        self.device.sleep(0.6)
        self.device.screenshot()
        btn_text = Ocr(EQUIP_ENHANCE_BTN, lang='cnocr', name='EQUIP_ENHANCE_CHECK').ocr(self.device.image)
        if '强化' not in str(btn_text):
            logger.warning(f'Equip enhance safety guard triggered (got "{btn_text}"); aborting without clicking')
            self.device.click(BACK_ARROW)
            return 'delay'
        for idx in range(max(1, remain)):
            self.device.click(EQUIP_ENHANCE_BTN)
            self.device.sleep(0.6)
            self.device.screenshot()
            confirm_text = Ocr(
                EQUIP_ENHANCE_CONFIRM_BTN, lang='cnocr', name='EQUIP_ENHANCE_CONFIRM'
            ).ocr(self.device.image)
            if re.search(r'强化|确定|确认', str(confirm_text)):
                self.device.click(EQUIP_ENHANCE_CONFIRM_BTN)
                self.device.sleep(0.8)
            logger.info(f'Enhanced common equipment step {idx + 1}/{remain}')
        return 'done'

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
        if not CALIBRATED_MISSION_AND_EQUIP:
            logger.warning(
                'EventRandomDaily layout is awaiting screenshot calibration; '
                'provide `任务->活动` and `仓库->装备详情` screenshots to enable full auto-execution.'
            )

        found = self.find_random_daily_task()
        if found is None:
            logger.info('No active `进阶PT每日随机任务` found on `page_mission` -> `活动` tab (already claimed or no UR event)')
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
