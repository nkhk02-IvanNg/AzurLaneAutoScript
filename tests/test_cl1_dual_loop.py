"""Offline unit tests for Infinite CL1 Dual-Loop (PermanentLeveling, AP overflow, yellow coin recovery)."""

import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from module.campaign.os_run import OSCampaignRun
from module.config.config import TaskEnd
from module.os.tasks.hazard_leveling import OpsiHazard1Leveling
from module.os.tasks.meowfficer_farming import OpsiMeowfficerFarming
from module.os_handler.action_point import ActionPointHandler, ActionPointLimit
from module.os_handler.os_status import OSStatus


class FakeCL1Config:
    """In-memory mock config matching AzurLaneConfig's interface without touching disk."""

    def __init__(
        self,
        permanent=True,
        yellow_coins_preserve=15000,
        ap_overflow=3000,
        akashi_filter='ActionPoint > PurpleCoins',
        enabled_tasks=None,
        buy_ap_limit=0,
        oil_limit=1000,
        meow_ap_preserve=1000,
        target_zone=0,
        hazard_level=5,
    ):
        self.enabled_tasks = set(
            enabled_tasks
            if enabled_tasks is not None
            else ['OpsiHazard1Leveling', 'OpsiMeowfficerFarming', 'OpsiAbyssal', 'OpsiObscure']
        )
        self.cross_store = {
            'OpsiHazard1Leveling.OpsiHazard1Leveling.PermanentLeveling': permanent,
            'OpsiHazard1Leveling.OpsiHazard1Leveling.YellowCoinsPreserve': yellow_coins_preserve,
            'OpsiHazard1Leveling.OpsiHazard1Leveling.ActionPointOverflow': ap_overflow,
            'OpsiShop.Storage.Storage.BoughtAllYellowCoinItems': False,
            'OpsiAshBeacon.OpsiAshBeacon.EnsureFullyCollected': False,
        }
        self.overrides = {}
        self.cross_sets = {}
        self.delays = []
        self.called_tasks = []

        self.OpsiGeneral_AkashiShopFilter = akashi_filter
        self.OpsiGeneral_DoRandomMapEvent = True
        self.OpsiGeneral_BuyActionPointLimit = buy_ap_limit
        self.OpsiGeneral_OilLimit = oil_limit
        self.OpsiHazard1Leveling_TargetZone = target_zone
        self.OpsiMeowfficerFarming_ActionPointPreserve = meow_ap_preserve
        self.OpsiMeowfficerFarming_HazardLevel = hazard_level
        self.OpsiMeowfficerFarming_TargetZone = target_zone
        self.OpsiFleet_Fleet = 1
        self.OpsiFleet_Submarine = False
        self.OS_ACTION_POINT_PRESERVE = 0
        self.OS_ACTION_POINT_BOX_USE = True
        self.task = SimpleNamespace(command='OpsiHazard1Leveling')

    def is_task_enabled(self, task):
        return task in self.enabled_tasks

    def cross_get(self, keys, default=None):
        return self.cross_store.get(keys, default)

    def cross_set(self, keys, value):
        self.cross_sets[keys] = value
        if keys.endswith('.Scheduler.Enable') and value:
            self.enabled_tasks.add(keys.split('.')[0])

    def override(self, **kwargs):
        self.overrides.update(kwargs)
        for k, v in kwargs.items():
            setattr(self, k, v)

    @contextmanager
    def multi_set(self):
        yield

    def task_delay(self, **kwargs):
        self.delays.append(kwargs)

    def task_call(self, task):
        self.called_tasks.append(task)

    def task_stop(self):
        raise TaskEnd

    def check_task_switch(self):
        pass


class TestOSStatusCL1Properties(unittest.TestCase):
    def test_permanent_vs_standard_thresholds(self):
        st = object.__new__(OSStatus)
        st.config = FakeCL1Config(permanent=True, yellow_coins_preserve=18000, ap_overflow=3500)
        self.assertTrue(st.is_cl1_permanent)
        self.assertEqual(st.cl1_yellow_coins_preserve, 18000)
        self.assertEqual(st.cl1_ap_overflow, 3500)

        # Zero disables threshold
        st.config.cross_store['OpsiHazard1Leveling.OpsiHazard1Leveling.YellowCoinsPreserve'] = 0
        st.config.cross_store['OpsiHazard1Leveling.OpsiHazard1Leveling.ActionPointOverflow'] = 0
        self.assertEqual(st.cl1_yellow_coins_preserve, 0)
        self.assertEqual(st.cl1_ap_overflow, 0)

        # Invalid/negative values sanitize cleanly
        self.assertEqual(OSStatus._safe_non_negative_int('-50', 15000), 0)
        self.assertEqual(OSStatus._safe_non_negative_int('bad', 15000), 15000)
        self.assertEqual(OSStatus._safe_non_negative_int('2500.0', 3000), 2500)

        # Non-permanent mode falls back to upstream yellow_coins_preserve (100000) & fixed 3000 cap
        st2 = object.__new__(OSStatus)
        st2.config = FakeCL1Config(permanent=False, yellow_coins_preserve=15000, ap_overflow=9999)
        self.assertFalse(st2.is_cl1_permanent)
        self.assertEqual(st2.cl1_yellow_coins_preserve, 100000)
        self.assertEqual(st2.cl1_ap_overflow, 3000)


class TestCL1HazardLevelingDualLoop(unittest.TestCase):
    def _build_cl1(self, config, yellow_coins=20000, ap_total=500):
        cl1 = object.__new__(OpsiHazard1Leveling)
        cl1.config = config
        cl1._ash_fully_collected = True
        cl1._action_point_total = ap_total
        cl1.zone = SimpleNamespace(zone_id=22)
        cl1.is_zone_name_hidden = True
        cl1.get_yellow_coins = MagicMock(return_value=yellow_coins)
        cl1.get_current_zone = MagicMock()
        cl1.is_in_opsi_explore = MagicMock(return_value=False)
        cl1.globe_goto = MagicMock()
        cl1.name_to_zone = MagicMock(side_effect=lambda z: SimpleNamespace(zone_id=z))
        cl1.fleet_set = MagicMock()
        cl1.run_strategic_search = MagicMock()
        cl1.handle_after_auto_search = MagicMock()
        cl1.action_point_set = MagicMock()
        # Break out of infinite loop after 1 iteration unless task_stop raises first
        cl1.config.check_task_switch = MagicMock(side_effect=StopIteration)
        return cl1

    def test_permanent_mode_preserves_akashi_filter_and_uses_min_cost_5(self):
        cfg = FakeCL1Config(permanent=True, yellow_coins_preserve=15000, ap_overflow=3000, akashi_filter='CustomFilter')
        cl1 = self._build_cl1(cfg, yellow_coins=25000, ap_total=1200)
        with patch.object(OpsiHazard1Leveling, 'nearest_task_cooling_down', new=None):
            with self.assertRaises(StopIteration):
                cl1.os_hazard1_leveling()

        self.assertTrue(cfg.overrides.get('OpsiGeneral_DoRandomMapEvent'))
        self.assertNotIn('OpsiGeneral_AkashiShopFilter', cfg.overrides)
        self.assertEqual(cfg.OpsiGeneral_AkashiShopFilter, 'CustomFilter')
        self.assertEqual(cfg.OS_ACTION_POINT_PRESERVE, 0)
        cl1.action_point_set.assert_called_once_with(
            cost=70, min_cost=5, keep_current_ap=True, check_rest_ap=True
        )

    def test_standard_mode_forces_akashi_filter_and_200_ap_preserve(self):
        cfg = FakeCL1Config(permanent=False, enabled_tasks=['OpsiHazard1Leveling'])
        cl1 = self._build_cl1(cfg, yellow_coins=150000, ap_total=1200)
        with patch.object(OpsiHazard1Leveling, 'nearest_task_cooling_down', new=None):
            with self.assertRaises(StopIteration):
                cl1.os_hazard1_leveling()

        self.assertEqual(cfg.overrides.get('OpsiGeneral_AkashiShopFilter'), 'ActionPoint')
        self.assertEqual(cfg.OS_ACTION_POINT_PRESERVE, 200)
        self.assertEqual(cfg.cross_sets.get('OpsiMeowfficerFarming.Scheduler.Enable'), True)
        cl1.action_point_set.assert_called_once_with(
            cost=70, min_cost=None, keep_current_ap=True, check_rest_ap=True
        )

    def test_yellow_coin_floor_triggers_handoff_to_ap_consumers(self):
        cfg = FakeCL1Config(
            permanent=True,
            yellow_coins_preserve=15000,
            enabled_tasks=['OpsiHazard1Leveling', 'OpsiAbyssal', 'OpsiObscure', 'OpsiMeowfficerFarming'],
        )
        cl1 = self._build_cl1(cfg, yellow_coins=12000, ap_total=500)
        with patch.object(OpsiHazard1Leveling, 'nearest_task_cooling_down', new=None):
            with self.assertRaises(TaskEnd):
                cl1.os_hazard1_leveling()

        self.assertEqual(cfg.delays, [{'server_update': True}])
        self.assertEqual(cfg.called_tasks, ['OpsiAbyssal', 'OpsiObscure', 'OpsiMeowfficerFarming'])
        cl1.action_point_set.assert_not_called()

    def test_ap_overflow_triggers_handoff_when_consumer_enabled(self):
        cfg = FakeCL1Config(permanent=True, yellow_coins_preserve=15000, ap_overflow=3000)
        cl1 = self._build_cl1(cfg, yellow_coins=25000, ap_total=3100)
        with patch.object(OpsiHazard1Leveling, 'nearest_task_cooling_down', new=None):
            with self.assertRaises(TaskEnd):
                cl1.os_hazard1_leveling()

        self.assertIn('OpsiMeowfficerFarming', cfg.called_tasks)
        cl1.run_strategic_search.assert_not_called()

    def test_ap_overflow_continues_if_no_consumer_enabled_or_cap_disabled(self):
        # No AP consumer enabled -> continue CL1 even when AP >= cap
        cfg = FakeCL1Config(
            permanent=True,
            yellow_coins_preserve=15000,
            ap_overflow=3000,
            enabled_tasks=['OpsiHazard1Leveling'],
        )
        cl1 = self._build_cl1(cfg, yellow_coins=25000, ap_total=4500)
        with patch.object(OpsiHazard1Leveling, 'nearest_task_cooling_down', new=None):
            with self.assertRaises(StopIteration):
                cl1.os_hazard1_leveling()
        cl1.run_strategic_search.assert_called_once()
        self.assertEqual(cfg.called_tasks, [])

        # ActionPointOverflow == 0 -> never hand off on AP overflow
        cfg2 = FakeCL1Config(permanent=True, yellow_coins_preserve=15000, ap_overflow=0)
        cl2 = self._build_cl1(cfg2, yellow_coins=25000, ap_total=9000)
        with patch.object(OpsiHazard1Leveling, 'nearest_task_cooling_down', new=None):
            with self.assertRaises(StopIteration):
                cl2.os_hazard1_leveling()
        cl2.run_strategic_search.assert_called_once()


class TestMeowfficerYellowCoinRecovery(unittest.TestCase):
    def test_yellow_coin_starvation_lowers_and_restores_ap_preserve(self):
        cfg = FakeCL1Config(
            permanent=True,
            yellow_coins_preserve=15000,
            akashi_filter='PurpleCoins > ActionPoint',
            meow_ap_preserve=1000,
            target_zone=44,
        )
        meow = object.__new__(OpsiMeowfficerFarming)
        meow.config = cfg
        meow._ash_fully_collected = True
        meow.get_action_point_limit = MagicMock(return_value=2000)
        meow.is_in_opsi_explore = MagicMock(return_value=False)
        meow.name_to_zone = MagicMock(return_value=SimpleNamespace(zone_id=44))
        meow.globe_goto = MagicMock()
        meow.fleet_set = MagicMock()
        meow.os_order_execute = MagicMock()
        meow.run_auto_search = MagicMock()
        meow.handle_after_auto_search = MagicMock()

        # Sequence of get_yellow_coins() calls:
        # 1) startup check: 8000 (<15000) -> enters yellow_coin_recovery (preserve=200)
        # 2) iter 1 ap_checked check: 8000
        # 3) iter 1 post-run check: 16000 (>=15000) -> restores preserve=1000, ap_checked=False
        # 4) iter 2 ap_checked check: 16000
        coin_seq = iter([8000, 8000, 16000, 16000, 16000])
        meow.get_yellow_coins = MagicMock(side_effect=lambda: next(coin_seq))

        seen_preserves = []

        def fake_ap_set(**kwargs):
            seen_preserves.append(cfg.OS_ACTION_POINT_PRESERVE)

        meow.action_point_set = MagicMock(side_effect=fake_ap_set)

        iterations = {'n': 0}

        def stop_after_two():
            iterations['n'] += 1
            if iterations['n'] >= 2:
                raise StopIteration

        cfg.check_task_switch = MagicMock(side_effect=stop_after_two)

        with patch.object(OpsiMeowfficerFarming, 'nearest_task_cooling_down', new=None), \
             patch('module.os.tasks.meowfficer_farming.get_os_reset_remain', return_value=5):
            with self.assertRaises(StopIteration):
                meow.os_meowfficer_farming()

        # Iter 1 ran with preserve=200 (starvation recovery); Iter 2 rechecked AP with restored preserve=1000!
        self.assertEqual(seen_preserves, [200, 1000])
        # Permanent mode must NOT overwrite custom AkashiShopFilter
        self.assertNotIn('OpsiGeneral_AkashiShopFilter', cfg.overrides)
        self.assertEqual(cfg.OpsiGeneral_AkashiShopFilter, 'PurpleCoins > ActionPoint')


class TestActionPointResidualAndRandomEvent(unittest.TestCase):
    def test_ap_update_keeps_do_random_map_event_in_permanent_mode(self):
        for permanent, expected_override in [(True, None), (False, False)]:
            handler = object.__new__(ActionPointHandler)
            handler.config = FakeCL1Config(permanent=permanent)
            handler.device = SimpleNamespace(image=None)

            fake_items = [
                SimpleNamespace(amount=5000),  # oil
                SimpleNamespace(amount=10),    # 20 AP boxes = 200
                SimpleNamespace(amount=20),    # 50 AP boxes = 1000
                SimpleNamespace(amount=25),    # 100 AP boxes = 2500 -> total 3800 > 3000
            ]
            with patch('module.os_handler.action_point.ACTION_POINT_ITEMS.predict', return_value=fake_items), \
                 patch('module.os_handler.action_point.OCR_ACTION_POINT_REMAIN.ocr', return_value=100):
                handler.action_point_update()

            self.assertEqual(handler._action_point_total, 3800)
            self.assertEqual(handler.config.overrides.get('OpsiGeneral_DoRandomMapEvent'), expected_override)

    def test_handle_action_point_residual_continuation_down_to_5_ap(self):
        def run_case(current_ap, boxes, min_cost):
            h = object.__new__(ActionPointHandler)
            h.config = FakeCL1Config(permanent=True, buy_ap_limit=0)
            h.config.OS_ACTION_POINT_PRESERVE = 0
            h._is_in_action_point = MagicMock(return_value=True)
            h.action_point_safe_get = MagicMock()
            h.action_point_quit = MagicMock()
            h._action_point_current = current_ap
            h._action_point_box = [5000] + list(boxes)
            h._action_point_total = current_ap + boxes[0] * 20 + boxes[1] * 50 + boxes[2] * 100
            return h.handle_action_point(
                zone=None, pinned=None, cost=70, keep_current_ap=True, check_rest_ap=False, min_cost=min_cost
            )

        # Residual 15 AP with no boxes and min_cost=5 -> continues cleanly!
        self.assertTrue(run_case(15, (0, 0, 0), min_cost=5))
        # Boundary: exact 5 AP -> continues cleanly!
        self.assertTrue(run_case(5, (0, 0, 0), min_cost=5))
        # Below 5 AP (4 AP) -> raises ActionPointLimit
        with self.assertRaises(ActionPointLimit):
            run_case(4, (0, 0, 0), min_cost=5)
        # Standard mode (min_cost=None, target=70) with 15 AP -> raises ActionPointLimit
        with self.assertRaises(ActionPointLimit):
            run_case(15, (0, 0, 0), min_cost=None)


class TestOSCampaignRunCL1Integration(unittest.TestCase):
    def test_opsi_hazard1_ap_limit_delay_120m_in_permanent_mode(self):
        for permanent, expected_delay in [
            (True, {'minute': 120, 'server_update': True}),
            (False, {'server_update': True}),
        ]:
            runner = object.__new__(OSCampaignRun)
            runner.config = FakeCL1Config(permanent=permanent)
            campaign = MagicMock()
            campaign.is_cl1_permanent = permanent
            campaign.os_hazard1_leveling.side_effect = ActionPointLimit
            runner.load_campaign = MagicMock(return_value=campaign)

            runner.opsi_hazard1_leveling()
            self.assertEqual(runner.config.delays, [expected_delay])

    def test_should_call_cl1_respects_custom_yellow_coins_floor(self):
        runner = object.__new__(OSCampaignRun)
        runner.config = FakeCL1Config(permanent=True, yellow_coins_preserve=15000)

        camp_rich = SimpleNamespace(
            is_cl1_permanent=True, cl1_yellow_coins_preserve=15000, get_yellow_coins=lambda: 15000
        )
        camp_poor = SimpleNamespace(
            is_cl1_permanent=True, cl1_yellow_coins_preserve=15000, get_yellow_coins=lambda: 14999
        )
        camp_zero_floor = SimpleNamespace(
            is_cl1_permanent=True, cl1_yellow_coins_preserve=0, get_yellow_coins=lambda: 0
        )

        self.assertTrue(runner._should_call_cl1(camp_rich))
        self.assertFalse(runner._should_call_cl1(camp_poor))
        self.assertTrue(runner._should_call_cl1(camp_zero_floor))


if __name__ == '__main__':
    unittest.main()
