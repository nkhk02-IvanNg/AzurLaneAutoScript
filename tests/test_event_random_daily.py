"""Unit tests for `module.event_random_daily`."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from module.event_random_daily.event_random_daily import EventRandomDaily
from module.event_random_daily.parser import (
    classify_random_task,
    is_random_daily_title,
    parse_mission_card,
    parse_progress,
    parse_random_task_card,
)
from module.retire.assets import IN_RETIREMENT_CHECK, SHIP_CONFIRM
from module.retire.retirement import Retirement
from module.ui.assets import DORM_CHECK
from module.ui.page import page_build, page_dock, page_dorm

OFFICIAL_15_TASKS = [
    ('通过3次任意活动关卡', 'clear_event_stage', 3),
    ('强化装备2次', 'enhance_equip', 2),
    ('完成军事委托2次', 'commission', 2),
    ('进行2次演习', 'exercise', 2),
    ('舰船退役2次', 'retire', 2),
    ('建造舰船1次', 'gacha', 1),
    ('进行2次战术训练', 'tactical', 2),
    ('击沉任意敌人20艘', 'sink_enemies', 20),
    ('后宅补充食物5次', 'dorm_feed', 5),
    ('累计消耗300石油', 'spend_oil', 300),
    ('舰船强化5次', 'enhance_ship', 5),
    ('打开任意科技箱1个', 'open_box', 1),
    ('进行1次科研', 'research', 1),
    ('与后宅的舰船互动1次', 'dorm_interact', 1),
    ('与秘书舰互动1次', 'secretary_interact', 1),
]


class TestEventRandomDailyParser(unittest.TestCase):
    def test_all_15_official_tasks(self):
        for desc, expected_key, expected_total in OFFICIAL_15_TASKS:
            key, total = classify_random_task(desc)
            self.assertEqual(key, expected_key, f'Mismatch for desc={desc}')
            self.assertEqual(total, expected_total, f'Total mismatch for desc={desc}')

    def test_mission_card_filtering(self):
        # Real Row 0 from CN screenshot
        hit = parse_mission_card('强化装备2次', 0, 2, reward_count=5, pink_pixels=425)
        self.assertIsNotNone(hit)
        self.assertEqual(hit.task_key, 'enhance_equip')
        self.assertEqual(hit.remain, 2)

        # Lightweight rerun (10 tickets)
        rerun = parse_mission_card('打开任意科技箱1个', 0, 1, reward_count=10, pink_pixels=300)
        self.assertIsNotNone(rerun)
        self.assertEqual(rerun.task_key, 'open_box')

        # Reject regular event missions seen on same screenshot
        self.assertIsNone(parse_mission_card('建造舰船3次。', 0, 3, reward_count=300, pink_pixels=0))
        self.assertIsNone(parse_mission_card('舰队出征，获得15次胜利。', 0, 15, reward_count=300, pink_pixels=0))
        self.assertIsNone(parse_mission_card('通关1次任意主线困难关卡', 0, 1, reward_count=150, pink_pixels=7))
        # Reject wrong total even if reward_count OCR returned None
        self.assertIsNone(parse_mission_card('建造舰船3次。', 0, 3, reward_count=None, pink_pixels=200))

    def test_title_matching(self):
        self.assertTrue(is_random_daily_title('『诺曼底活动』进阶PT每日随机任务'))
        self.assertTrue(is_random_daily_title('进阶PT每日随机任务'))
        self.assertFalse(is_random_daily_title('SP首次通关'))
        self.assertFalse(is_random_daily_title('进阶PT挑战任务-阿尔萨斯'))

    def test_progress_parsing(self):
        self.assertEqual(parse_progress('1/3'), (1, 3))
        self.assertEqual(parse_progress('0 / 300'), (0, 300))
        self.assertEqual(parse_progress('2／2'), (2, 2))
        self.assertEqual(parse_progress('1l3'), (1, 3))
        self.assertEqual(parse_progress(''), (0, 0))

    def test_card_parse_legacy_helper(self):
        card = parse_random_task_card('『献给你的浪漫序章』进阶PT每日随机任务', '通过3次任意活动关卡', '1/3')
        self.assertIsNotNone(card)
        self.assertEqual(card.remain, 2)
        self.assertFalse(card.completed)
        self.assertIsNone(parse_random_task_card('进阶PT挑战任务-阿尔萨斯', '使用阿尔萨斯击败B3旗舰', '0/1'))


class TestEventRandomDailyHandlers(unittest.TestCase):
    """Regressions for error dirs 1798736933634..1798737482775 (`_do_retire` entering page_dock instead of retire)."""

    def _make_erd(self, opts=None):
        erd = object.__new__(EventRandomDaily)
        erd.config = SimpleNamespace(data={'EventRandomDaily': {'EventRandomDaily': opts or {}}})
        erd.device = SimpleNamespace(
            image=None,
            clicked=[],
            screenshot=MagicMock(),
            sleep=MagicMock(),
            click=lambda btn, **_kw: erd.device.clicked.append(btn),
        )
        erd.ui_ensure = MagicMock()
        erd.ui_back = MagicMock()
        erd.appear = MagicMock(return_value=False)
        return erd

    def test_enter_retirement_uses_page_build_bottom_sidebar_tab(self):
        for sidebar_max in (3, 4):  # 4-tab regular vs 5-tab limited sidebar
            erd = self._make_erd()
            retire = SimpleNamespace(handle_game_tips=MagicMock(side_effect=[True, False, False]))
            erd.appear = MagicMock(side_effect=[False, True])
            fake_buttons = [f'TAB_{i}' for i in range(5)]
            fake_navbar = SimpleNamespace(
                get_info=MagicMock(return_value=(0, 0, sidebar_max)),
                grids=SimpleNamespace(buttons=fake_buttons),
            )
            fake_gacha_ui = SimpleNamespace(_gacha_side_navbar=fake_navbar)

            with patch('module.event_random_daily.event_random_daily.GachaUI', return_value=fake_gacha_ui):
                ok = erd._enter_retirement(retire, timeout=5.0)

            self.assertTrue(ok)
            erd.ui_ensure.assert_called_once_with(page_build)
            self.assertEqual(erd.device.clicked, [f'TAB_{sidebar_max}'])

    def test_do_retire_aborts_cleanly_when_not_entering_retirement(self):
        erd = self._make_erd()
        erd._enter_retirement = MagicMock(return_value=False)
        fake_retire = SimpleNamespace(
            handle_dock_cards_loading=MagicMock(),
            retire_ships_old=MagicMock(),
            _retirement_quit=MagicMock(),
        )
        with patch('module.event_random_daily.event_random_daily.Retirement', return_value=fake_retire):
            status = erd._do_retire(2)

        self.assertEqual(status, 'delay')
        fake_retire.retire_ships_old.assert_not_called()
        fake_retire._retirement_quit.assert_not_called()

    def test_do_retire_verifies_in_retirement_and_always_quits(self):
        erd = self._make_erd()
        erd._enter_retirement = MagicMock(return_value=True)
        erd.appear = MagicMock(return_value=True)
        fake_retire = SimpleNamespace(
            handle_dock_cards_loading=MagicMock(),
            retire_ships_old=MagicMock(return_value=2),
            _retirement_quit=MagicMock(),
        )
        with patch('module.event_random_daily.event_random_daily.Retirement', return_value=fake_retire):
            status = erd._do_retire(2)

        self.assertEqual(status, 'done')
        fake_retire.handle_dock_cards_loading.assert_called_once()
        fake_retire.retire_ships_old.assert_called_once_with(amount=2, rarity=('N',))
        fake_retire._retirement_quit.assert_called_once()

    def test_do_dorm_feed_closes_modal_on_early_delay(self):
        erd = self._make_erd()
        fake_dorm = SimpleNamespace(
            dorm_feed_enter=MagicMock(),
            dorm_food_get=MagicMock(return_value=([SimpleNamespace(amount=5)], 500)),
            _dorm_food=SimpleNamespace(buttons=['FOOD_0']),
        )
        with patch('module.event_random_daily.event_random_daily.RewardDorm', return_value=fake_dorm):
            status = erd._do_dorm_feed(5)

        self.assertEqual(status, 'delay_long')
        erd.ui_ensure.assert_called_once_with(page_dorm)
        erd.ui_back.assert_called_once_with(DORM_CHECK)

    def test_do_enhance_ship_waits_for_dock_cards_loading(self):
        erd = self._make_erd()
        fake_enh = SimpleNamespace(
            handle_dock_cards_loading=MagicMock(),
            enhance_ships=MagicMock(return_value=5),
        )
        with patch('module.event_random_daily.event_random_daily.Enhancement', return_value=fake_enh):
            status = erd._do_enhance_ship(5)

        self.assertEqual(status, 'done')
        erd.ui_ensure.assert_called_once_with(page_dock)
        fake_enh.handle_dock_cards_loading.assert_called_once()
        fake_enh.enhance_ships.assert_called_once()


class TestRetireShipsOldHardening(unittest.TestCase):
    """Defense-in-depth regressions on `Retirement.retire_ships_old`."""

    def _make_retire(self):
        r = object.__new__(Retirement)
        r.config = SimpleNamespace(
            OldRetire_N=True,
            OldRetire_R=False,
            OldRetire_SR=False,
            OldRetire_SSR=False,
            is_task_enabled=lambda _t: False,
        )
        r.device = SimpleNamespace(screenshot=MagicMock())
        r.dock_sort_method_dsc_set = MagicMock()
        r.dock_favourite_set = MagicMock()
        r.dock_filter_set = MagicMock()
        r.handle_dock_cards_loading = MagicMock()
        r._retirement_choose = MagicMock(return_value=2)
        r._retirement_confirm = MagicMock()
        r.appear = MagicMock(return_value=False)
        r.match_template_color = MagicMock(return_value=False)
        return r

    def test_aborts_immediately_when_in_retirement_check_missing(self):
        r = self._make_retire()
        r.appear = MagicMock(return_value=False)

        total = r.retire_ships_old(amount=2, rarity=('N',))

        self.assertEqual(total, 0)
        r.dock_sort_method_dsc_set.assert_not_called()
        r.dock_filter_set.assert_not_called()
        r._retirement_choose.assert_not_called()

    def test_caps_unselected_retries_and_does_not_miscount_total(self):
        r = self._make_retire()
        r.appear = MagicMock(side_effect=lambda btn, **_kw: btn == IN_RETIREMENT_CHECK)
        r.match_template_color = MagicMock(return_value=False)

        total = r.retire_ships_old(amount=2, rarity=('N',))

        self.assertEqual(total, 0)
        self.assertEqual(r._retirement_choose.call_count, 3)
        r._retirement_confirm.assert_not_called()

    def test_skips_trailing_sort_reset_if_left_retirement_view(self):
        r = self._make_retire()
        # Present at start & loop entry, gone after failed click (e.g. accidental page jump)
        r.appear = MagicMock(side_effect=[True, True, False, False])
        r.match_template_color = MagicMock(return_value=False)

        total = r.retire_ships_old(amount=2, rarity=('N',))

        self.assertEqual(total, 0)
        self.assertEqual(r._retirement_choose.call_count, 1)
        # Only the initial Ascending sort ran; trailing Descending reset was skipped safely
        r.dock_sort_method_dsc_set.assert_called_once_with(False, wait_loading=False)

    def test_counts_only_confirmed_retirements(self):
        r = self._make_retire()
        r.appear = MagicMock(side_effect=lambda btn, **_kw: btn == IN_RETIREMENT_CHECK)
        r.match_template_color = MagicMock(side_effect=lambda btn, **_kw: btn == SHIP_CONFIRM)

        total = r.retire_ships_old(amount=2, rarity=('N',))

        self.assertEqual(total, 2)
        r._retirement_confirm.assert_called_once()
        self.assertEqual(r.dock_sort_method_dsc_set.call_count, 2)


if __name__ == '__main__':
    unittest.main()
