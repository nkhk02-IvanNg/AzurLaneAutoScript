"""Regression unit tests for runtime post-mortem fixes and sync-upstream workflow hardening."""

import os
import unittest
from collections import deque
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import yaml

import module.config.server as server
from module.base.timer import Timer
from module.combat.assets import BATTLE_PREPARATION, BATTLE_STATUS_S
from module.exercise.combat import ExerciseCombat
from module.handler.assets import POPUP_CANCEL, POPUP_CONFIRM
from module.handler.info_handler import InfoHandler
from module.os_combat.combat import Combat as OSCombat
from module.os_handler.map_event import MapEventHandler
from module.ui.page import page_exercise
from module.ui.ui import UI


class TestNetworkReconnectPopupRegression(unittest.TestCase):
    """Regressions for error dirs 1798475648589 (OpsiObscure) and 1798474362580 (OpsiDaily)."""

    def _make_handler(self, ocr_text, popup_visible=True):
        h = object.__new__(InfoHandler)
        h.device = SimpleNamespace(clicked=[], click=lambda btn: h.device.clicked.append(str(btn)))
        h._network_reconnect_ocr_timer = Timer(2)
        h.appear = MagicMock(side_effect=lambda btn, **kw: popup_visible and btn in (POPUP_CONFIRM, POPUP_CANCEL))
        h._read_popup_body_text = MagicMock(return_value=ocr_text)
        return h

    def test_confirms_reconnect_popups_across_servers(self):
        samples = [
            '服务器连接失败，是否重新连接? [111]',
            '伺服器連線失敗，是否重新連線？',
            'Server connection failed, reconnect?',
            'サーバーとの接続が切断されました。再接続しますか？',
        ]
        for text in samples:
            h = self._make_handler(ocr_text=text, popup_visible=True)
            self.assertTrue(h.handle_network_reconnect_popup(), f'Should confirm reconnect text: {text}')
            self.assertEqual(h.device.clicked, ['POPUP_CONFIRM_RECONNECT'])

    def test_does_not_confirm_unrelated_two_button_modals(self):
        for text in [
            '余烬信标坐标已收集完毕，是否前往解析？',
            '确认撤离当前海域吗？',
            '第一舰队存在低心情舰船',
            '',
        ]:
            h = self._make_handler(ocr_text=text, popup_visible=True)
            self.assertFalse(h.handle_network_reconnect_popup(), f'Must NOT confirm unrelated text: {text}')
            self.assertEqual(h.device.clicked, [])

    def test_rate_limits_ocr_and_handles_ocr_errors_safely(self):
        h = self._make_handler(ocr_text='服务器连接失败，是否重新连接?')
        h._read_popup_body_text.side_effect = RuntimeError('ocr boom')
        self.assertFalse(h.handle_network_reconnect_popup())
        # Second immediate call within 2s cooldown must be skipped without re-invoking OCR
        self.assertFalse(h.handle_network_reconnect_popup())
        self.assertEqual(h._read_popup_body_text.call_count, 1)

    def test_os_map_event_handles_reconnect_after_ash_popup(self):
        me = object.__new__(MapEventHandler)
        me.handle_map_get_items = MagicMock(return_value=False)
        me.handle_os_game_tips = MagicMock(return_value=False)
        me.handle_map_archives = MagicMock(return_value=False)
        me.handle_guild_popup_cancel = MagicMock(return_value=False)
        me.handle_ash_popup = MagicMock(return_value=False)
        me.handle_network_reconnect_popup = MagicMock(return_value=True)
        me.handle_urgent_commission = MagicMock(return_value=False)
        me.handle_story_skip = MagicMock(return_value=False)

        self.assertEqual(me.handle_map_event(), 'network_reconnect')
        me.handle_network_reconnect_popup.assert_called_once()

        # Ash popup takes strict precedence over reconnect popup
        me.handle_ash_popup.return_value = True
        me.handle_network_reconnect_popup.reset_mock()
        self.assertEqual(me.handle_map_event(), 'ash_popup')
        me.handle_network_reconnect_popup.assert_not_called()

    def test_os_auto_search_combat_handles_reconnect_in_loading_and_execute(self):
        combat = object.__new__(OSCombat)
        combat.config = SimpleNamespace(Submarine_Fleet=0, Submarine_Mode='do_not_use')
        combat.device = MagicMock()
        combat.submarine_call_reset = MagicMock()
        combat.handle_combat_automation_confirm = MagicMock(return_value=False)
        combat.handle_os_auto_search_map_option = MagicMock(return_value=False)
        combat.handle_submarine_call = MagicMock(return_value=False)
        combat.handle_auto_search_battle_status = MagicMock(return_value=False)
        combat.handle_auto_search_exp_info = MagicMock(return_value=False)

        # Loading loop: frame 1 hits reconnect popup -> continue; frame 2 enters combat (pause truthy -> break)
        combat.handle_network_reconnect_popup = MagicMock(side_effect=[True, False])
        combat.is_combat_executing = MagicMock(side_effect=['PAUSE_NaturalFlow', None])
        # Execute loop: frame 1 not in map & not executing -> handle_map_event handles reconnect; frame 2 in map -> exits
        combat.is_in_map = MagicMock(side_effect=[False, True])
        combat.handle_map_event = MagicMock(return_value='network_reconnect')

        self.assertTrue(combat.auto_search_combat())
        self.assertEqual(combat.handle_network_reconnect_popup.call_count, 2)
        combat.handle_map_event.assert_called_once()


class TestBattleEndRecoveryInUiGetCurrentPageRegression(unittest.TestCase):
    """Regression for error dir 1798430456046 (Exercise startup stuck on Victory S screen)."""

    def setUp(self):
        self._prev_server = server.server
        server.server = 'cn'

    def tearDown(self):
        server.server = self._prev_server

    def _make_victory_s_canvas(self):
        BATTLE_STATUS_S.ensure_template()
        x1, y1, x2, y2 = BATTLE_STATUS_S.area
        canvas = np.zeros((720, 1280, 3), dtype=np.uint8)
        canvas[y1:y2, x1:x2] = BATTLE_STATUS_S.image
        return canvas

    def test_handle_ui_battle_end_matches_real_template_and_rejects_flat_color(self):
        ui = object.__new__(UI)
        ui.interval_timer = {}
        ui.device = SimpleNamespace(
            image=self._make_victory_s_canvas(),
            clicked=[],
            click=lambda btn: ui.device.clicked.append(str(btn)),
        )
        self.assertTrue(ui.handle_ui_battle_end())
        self.assertEqual(ui.device.clicked, ['BATTLE_STATUS_S'])

        # Flat solid yellow patch without real S-rank template texture must be rejected
        flat_canvas = np.zeros((720, 1280, 3), dtype=np.uint8)
        x1, y1, x2, y2 = BATTLE_STATUS_S.area
        flat_canvas[y1:y2, x1:x2] = BATTLE_STATUS_S.color
        ui.interval_timer = {}
        ui.device.image = flat_canvas
        ui.device.clicked = []
        self.assertFalse(ui.handle_ui_battle_end())
        self.assertEqual(ui.device.clicked, [])

    def test_ui_get_current_page_clears_victory_screen_and_returns_page_exercise(self):
        ui = object.__new__(UI)
        ui.interval_timer = {}
        ui.config = SimpleNamespace(Emulator_ControlMethod='MaaTouch', Emulator_ScreenshotMethod='nemu_ipc', SERVER='cn')
        victory_img = self._make_victory_s_canvas()
        state = {'cleared': False}

        def fake_click(btn):
            if str(btn) == 'BATTLE_STATUS_S':
                state['cleared'] = True

        ui.device = SimpleNamespace(
            image=victory_img,
            has_cached_image=True,
            screenshot=MagicMock(return_value=victory_img),
            click=fake_click,
            app_is_running=MagicMock(return_value=True),
            get_orientation=MagicMock(),
        )
        ui.ui_page_appear = MagicMock(side_effect=lambda page: state['cleared'] and page == page_exercise)
        ui.appear_then_click = MagicMock(return_value=False)
        ui.ui_additional = MagicMock(return_value=False)

        # Simulate elapsed time past battle_end_timer (1.5s) on 2nd frame via patched Timer
        with patch('module.ui.ui.Timer') as mock_timer_cls:
            orientation_t = MagicMock(reached=MagicMock(return_value=False))
            battle_end_t = MagicMock(reached=MagicMock(return_value=True))
            timeout_t = MagicMock(reached=MagicMock(return_value=False))
            battle_end_t.start.return_value = battle_end_t
            timeout_t.start.return_value = timeout_t
            mock_timer_cls.side_effect = [orientation_t, battle_end_t, timeout_t]

            page = ui.ui_get_current_page(skip_first_screenshot=True)

        self.assertEqual(page, page_exercise)
        self.assertTrue(state['cleared'])


class TestExercisePrepManjuuAndReconnectRegression(unittest.TestCase):
    """Regression for error dir 1798365633607 (Exercise _combat_preparation spamming clicks over LOADING manjuus)."""

    def test_combat_preparation_waits_for_manjuu_instead_of_spamming_clicks(self):
        ex = object.__new__(ExerciseCombat)
        ex.device = MagicMock()
        ex.interval_reset = MagicMock()

        # Frame 1: BATTLE_PREPARATION visible, no manjuu -> clicks once
        # Frame 2 & 3: 4 LOADING manjuus spinning -> waits, resets BATTLE_PREPARATION interval, NO click!
        # Frame 4: combat executing -> breaks cleanly
        ex.handle_manjuu = MagicMock(side_effect=[False, True, True, False])
        ex.handle_network_reconnect_popup = MagicMock(return_value=False)
        ex.appear = MagicMock(side_effect=[True, False])
        ex.is_combat_executing = MagicMock(return_value='PAUSE_NaturalFlow')

        ex._combat_preparation(skip_first_screenshot=True)

        ex.device.click.assert_called_once_with(BATTLE_PREPARATION)
        self.assertEqual(ex.interval_reset.call_count, 2)

    def test_combat_preparation_handles_network_reconnect_popup(self):
        ex = object.__new__(ExerciseCombat)
        ex.device = MagicMock()
        ex.interval_reset = MagicMock()
        ex.handle_manjuu = MagicMock(return_value=False)
        ex.handle_network_reconnect_popup = MagicMock(side_effect=[True, False])
        ex.appear = MagicMock(return_value=False)
        ex.is_combat_executing = MagicMock(return_value='PAUSE_NaturalFlow')

        ex._combat_preparation(skip_first_screenshot=True)

        ex.handle_network_reconnect_popup.assert_called_with('EXERCISE_PREPARATION')
        ex.interval_reset.assert_called_once_with(BATTLE_PREPARATION)
        ex.device.click.assert_not_called()


class TestSyncUpstreamWorkflowHardening(unittest.TestCase):
    """Verify .github/workflows/sync-upstream.yml handles disabled GitHub Issues cleanly without masking conflicts."""

    def test_workflow_yaml_valid_and_issue_calls_guarded(self):
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        wf_path = os.path.join(repo_root, '.github', 'workflows', 'sync-upstream.yml')
        with open(wf_path, 'r', encoding='utf-8') as f:
            raw = f.read()
        parsed = yaml.safe_load(raw)
        self.assertIsInstance(parsed, dict)
        steps = parsed['jobs']['sync']['steps']
        script = steps[-1]['run']

        # Listing issues must tolerate disabled Issues without aborting the job
        self.assertIn('gh issue list', script)
        self.assertIn('2>/dev/null || true', script)
        # Conflict summary must ALWAYS be written to GITHUB_STEP_SUMMARY
        self.assertIn('GITHUB_STEP_SUMMARY', script)
        # Issue comment/create failures must emit warnings instead of crashing before exit 1
        self.assertIn('if ! gh issue create', script)
        self.assertIn('if ! gh issue comment', script)
        self.assertIn('::warning::', script)
        # Real merge conflicts must still fail the workflow (exit 1)
        self.assertIn('exit 1', script)


class TestItemExpirePopupRegression(unittest.TestCase):
    """Regression for error dir 1798560253384 ('道具即将超时' expiring-item modal on login/page_main)."""

    def setUp(self):
        self._prev_server = server.server
        server.server = 'cn'

    def tearDown(self):
        server.server = self._prev_server

    def _make_item_expire_canvas(self):
        from module.handler.assets import MAINTENANCE_ANNOUNCE
        MAINTENANCE_ANNOUNCE.ensure_template()
        tpl = MAINTENANCE_ANNOUNCE.image
        canvas = np.zeros((720, 1280, 3), dtype=np.uint8)
        # Place red [X] at (966, 138) matching the wider modal's top-right corner
        h, w = tpl.shape[:2]
        canvas[138:138 + h, 966:966 + w] = tpl
        # Blue header bar, grey Cancel button, blue Go-to-Depot button
        canvas[145:180, 550:950] = (90, 122, 181)
        canvas[540:582, 380:565] = (189, 190, 191)
        canvas[540:582, 715:900] = (120, 160, 211)
        return canvas

    def test_dismisses_item_expire_popup_and_rejects_unrelated_or_plain_screens(self):
        h = object.__new__(InfoHandler)
        h._item_expire_ocr_timer = Timer(2)
        clicked = []
        h.device = SimpleNamespace(
            image=self._make_item_expire_canvas(),
            click=lambda btn: clicked.append((str(btn), btn.area)),
        )

        # Confirm keywords trigger red [X] click at matched position (without entering Depot)
        with patch('module.ocr.ocr.Ocr.ocr', side_effect=['道具即将超时', '以下道具的有效期不足24小时']):
            self.assertTrue(h.handle_item_expire_popup())
        self.assertEqual(len(clicked), 1)
        self.assertEqual(clicked[0][0], 'ITEM_EXPIRE_CLOSE')
        self.assertEqual(clicked[0][1][:2], (966, 138))

        # Immediate second call is rate-limited by Timer(2)
        clicked.clear()
        with patch('module.ocr.ocr.Ocr.ocr', side_effect=AssertionError('OCR should be rate-limited')):
            self.assertFalse(h.handle_item_expire_popup())
        self.assertEqual(clicked, [])

        # Unrelated modal text with identical chrome must NOT be clicked
        h._item_expire_ocr_timer = Timer(2)
        with patch('module.ocr.ocr.Ocr.ocr', side_effect=['确认公告', '服务器维护通知']):
            self.assertFalse(h.handle_item_expire_popup())
        self.assertEqual(clicked, [])

        # Plain screen fails fast at visual gate without ever invoking OCR
        h._item_expire_ocr_timer = Timer(2)
        h.device.image = np.zeros((720, 1280, 3), dtype=np.uint8)
        with patch('module.ocr.ocr.Ocr.ocr', side_effect=AssertionError('Visual gate must short-circuit OCR')):
            self.assertFalse(h.handle_item_expire_popup())

    def test_ui_page_main_popups_dispatches_item_expire_popup(self):
        ui = object.__new__(UI)
        ui.handle_guild_popup_cancel = MagicMock(return_value=False)
        ui.appear_then_click = MagicMock(return_value=False)
        ui.handle_reminder = MagicMock(return_value=False)
        ui.handle_reflux = MagicMock(return_value=False)
        ui.appear = MagicMock(return_value=False)
        ui.handle_item_expire_popup = MagicMock(return_value=True)

        self.assertTrue(ui.ui_page_main_popups())
        ui.handle_item_expire_popup.assert_called_once()

    def _make_item_expired_convert_canvas(self):
        canvas = np.full((720, 1280, 3), 55, dtype=np.uint8)
        # Centered blue Confirm button (533..753, 512..570)
        canvas[512:570, 533:753] = (82, 130, 190)
        # Yellow '>>' conversion arrow (633..659, 333..356)
        canvas[335:355, 635:655] = (235, 200, 30)
        return canvas

    def test_confirms_expired_item_convert_popup_and_rejects_non_matching_screens(self):
        """Regression for error dir 1798646648801 ('超时道具已自动转化' modal during Exercise/reset)."""
        h = object.__new__(InfoHandler)
        h._item_expire_ocr_timer = Timer(2)
        h._item_expired_convert_ocr_timer = Timer(2)
        clicked = []
        h.device = SimpleNamespace(
            image=self._make_item_expired_convert_canvas(),
            click=lambda btn: clicked.append((str(btn), btn.area)),
        )

        # Matches cnocr output seen on real screenshot 1798646648801
        with patch('module.ocr.ocr.Ocr.ocr', side_effect=['超时道具户动转化', '指挥官不在的时间里，有以下道具已经过期并转换']):
            self.assertTrue(h.handle_item_expire_popup())
        self.assertEqual(len(clicked), 1)
        self.assertEqual(clicked[0][0], 'ITEM_EXPIRED_CONVERT_CONFIRM')
        self.assertEqual(clicked[0][1], (545, 518, 740, 564))

        # Rate-limited within Timer(2)
        clicked.clear()
        with patch('module.ocr.ocr.Ocr.ocr', side_effect=AssertionError('OCR should be rate-limited')):
            self.assertFalse(h.handle_item_expire_popup())
        self.assertEqual(clicked, [])

        # Unrelated OCR text must NOT be confirmed
        h._item_expired_convert_ocr_timer = Timer(2)
        with patch('module.ocr.ocr.Ocr.ocr', side_effect=['系统提示', '确认继续执行']):
            self.assertFalse(h.handle_item_expire_popup())
        self.assertEqual(clicked, [])

        # Two-button modal (bright grey Cancel on left) fails fast at visual gate without OCR
        h._item_expired_convert_ocr_timer = Timer(2)
        two_btn_canvas = self._make_item_expired_convert_canvas()
        two_btn_canvas[520:565, 360:500] = (190, 190, 190)
        h.device.image = two_btn_canvas
        with patch('module.ocr.ocr.Ocr.ocr', side_effect=AssertionError('Visual gate must reject 2-button modal')):
            self.assertFalse(h.handle_item_expire_popup())


class TestHomographyHighResEdgeFallbackRegression(unittest.TestCase):
    """Regression for error dir 1798562707975 (event_20261216_cn A2 top border lost on 1080p->720p)."""

    def test_high_res_fallback_recovers_missing_axis_only_when_high_res_active(self):
        import cv2
        from module.base.button import Button
        from module.config.config import AzurLaneConfig
        from module.map_detection.homography import Homography

        cfg = AzurLaneConfig('template')
        cfg.HOMO_EDGE_DETECT = True
        cfg.HOMO_EDGE_COLOR_RANGE = (0, 17)
        cfg.HOMO_EDGE_HOUGHLINES_THRESHOLD = 200
        cfg.HOMO_TILE = (140, 140)

        hm = Homography(cfg)
        hm.homo_loaded = True
        hm.homo_size = (600, 500)
        hm.homo_data = np.eye(3, dtype=np.float32)
        hm.homo_invt = np.eye(3, dtype=np.float32)
        hm.ui_mask_homo_stroke = np.full((500, 600), 255, dtype=np.uint8)

        # Synthetic rectified frame: sea background=90, left vertical border x=140 at gray=10 (<=17),
        # top horizontal border y=140 anti-aliased to gray=26 (missed by (0,17), caught by (0,33)).
        warped = np.full((500, 600), 90, dtype=np.uint8)
        warped[140:490, 139:142] = 10   # sharp left border
        warped[139:142, 140:560] = 26   # anti-aliased top border (1080p->720p)

        def fake_tile_center(self_hm, _img, **_kw):
            self_hm.homo_loca = np.array([0.0, 0.0])
            self_hm.map_inner = np.array([350.0, 320.0])
            return True

        dummy_rgb = np.zeros((720, 1280, 3), dtype=np.uint8)
        prev_flag = Button._high_res_active
        try:
            with patch.object(Homography, 'warp', return_value=warped.copy()), \
                    patch.object(Homography, 'search_tile_center', fake_tile_center):
                # Native 720p: strict (0, 17) untouched -> left found, lower missed
                Button._high_res_active = False
                hm.detect(dummy_rgb)
                self.assertTrue(bool(hm.left_edge))
                self.assertFalse(bool(hm.lower_edge))
                self.assertEqual(hm._map_edge_count, (1, 0))

            with patch.object(Homography, 'warp', return_value=warped.copy()), \
                    patch.object(Homography, 'search_tile_center', fake_tile_center):
                # 1080p->720p active: fallback (0, 33) recovers missing horizontal edge while keeping strict left edge
                Button._high_res_active = True
                hm.detect(dummy_rgb)
                self.assertTrue(bool(hm.left_edge))
                self.assertTrue(bool(hm.lower_edge))
                self.assertFalse(bool(hm.right_edge))
                self.assertFalse(bool(hm.upper_edge))
                self.assertEqual(hm._map_edge_count, (1, 1))
        finally:
            Button._high_res_active = prev_flag


if __name__ == '__main__':
    unittest.main()
