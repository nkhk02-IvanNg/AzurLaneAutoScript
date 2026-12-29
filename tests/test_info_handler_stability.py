"""Offline unit tests for low-morale OCR stop-loss and story_skip bounded click-reset protection."""

import unittest
from collections import deque
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from module.base.button import Button
from module.base.timer import Timer
from module.exception import ScriptEnd
from module.handler.assets import POPUP_CANCEL, POPUP_CONFIRM, STORY_SKIP_3
from module.handler.info_handler import InfoHandler
from module.os_handler.assets import CLICK_SAFE_AREA as OS_CLICK_SAFE_AREA


class FakeDevice:
    def __init__(self, initial_clicks=()):
        self.click_record = deque(initial_clicks, maxlen=15)
        self.clicked = []
        self.image = None

    def click(self, button):
        self.clicked.append(str(button))
        self.click_record.append(str(button))

    def click_record_remove(self, button):
        removed = 0
        for _ in range(self.click_record.maxlen):
            try:
                self.click_record.remove(str(button))
                removed += 1
            except ValueError:
                break
        return removed


class FakeFleet:
    def __init__(self, current=50, recover_minutes=45):
        self.current = current
        self._recover_minutes = recover_minutes

    def get_recovered(self, expected_reduce=0):
        return datetime.now() + timedelta(minutes=self._recover_minutes)


class TestLowEmotionStopLoss(unittest.TestCase):
    def _make_handler(self, is_ignore=False, popup_visible=True, ocr_text=''):
        h = object.__new__(InfoHandler)
        h.device = FakeDevice()
        h.config = SimpleNamespace(
            task_delay=MagicMock(),
            STORY_OPTION=0,
            STORY_ALLOW_SKIP=False,
        )
        h._low_emotion_ocr_timer = Timer(2)
        h.emotion = SimpleNamespace(
            is_ignore=is_ignore,
            fleets=[FakeFleet(current=40, recover_minutes=50), FakeFleet(current=80, recover_minutes=40)],
            reduce_per_battle_before_entering=2,
            update=MagicMock(),
            record=MagicMock(),
            show=MagicMock(),
        )
        h.appear = MagicMock(side_effect=lambda btn, **kw: popup_visible and btn in (POPUP_CONFIRM, POPUP_CANCEL))
        h.interval_reset = MagicMock()
        h._read_popup_body_text = MagicMock(return_value=ocr_text)
        return h

    def test_ignore_mode_confirms_popup_and_resets_auto_search_interval(self):
        h = self._make_handler(is_ignore=True, popup_visible=True)
        res = h.handle_combat_low_emotion()
        self.assertTrue(res)
        self.assertEqual(h.device.clicked, ['POPUP_CONFIRM_IGNORE_LOW_EMOTION'])
        h.interval_reset.assert_called_once()
        h._read_popup_body_text.assert_not_called()

    def test_calculate_mode_ignores_unrelated_popup_text(self):
        h = self._make_handler(is_ignore=False, popup_visible=True, ocr_text='确认消耗石油开始自律作战吗？')
        res = h.handle_combat_low_emotion()
        self.assertFalse(res)
        self.assertEqual(h.device.clicked, [])
        h.emotion.record.assert_not_called()
        h.config.task_delay.assert_not_called()

    def test_calculate_mode_detects_fleet1_low_morale_and_stops_cleanly(self):
        h = self._make_handler(
            is_ignore=False,
            popup_visible=True,
            ocr_text='第一舰队中存在低心情状态舰船，继续出击将导致好感度下降',
        )
        with self.assertRaises(ScriptEnd):
            h.handle_combat_low_emotion()

        self.assertEqual(h.device.clicked, ['POPUP_CANCEL_LOW_EMOTION_STOP'])
        self.assertEqual(h.emotion.fleets[0].current, 0)
        self.assertEqual(h.emotion.fleets[1].current, 80)
        h.emotion.update.assert_called_once()
        h.emotion.record.assert_called_once()
        h.emotion.show.assert_called_once()
        h.config.task_delay.assert_called_once()
        delay_target = h.config.task_delay.call_args[1]['target']
        self.assertGreater(delay_target, datetime.now() + timedelta(minutes=25))

    def test_calculate_mode_detects_fleet2_english_morale_popup(self):
        h = self._make_handler(
            is_ignore=False,
            popup_visible=True,
            ocr_text='Fleet 2 ships have low morale, affinity will be reduced',
        )
        with self.assertRaises(ScriptEnd):
            h.handle_combat_low_emotion()

        self.assertEqual(h.emotion.fleets[0].current, 40)
        self.assertEqual(h.emotion.fleets[1].current, 0)

    def test_calculate_mode_skips_gracefully_on_ocr_exception(self):
        h = self._make_handler(is_ignore=False, popup_visible=True)
        h._read_popup_body_text.side_effect = RuntimeError('ocr failure')
        self.assertFalse(h.handle_combat_low_emotion())
        self.assertEqual(h.device.clicked, [])


class TestStorySkipBoundedClickReset(unittest.TestCase):
    def _make_story_handler(self, allow_skip=False, options_count=1):
        h = object.__new__(InfoHandler)
        h.config = SimpleNamespace(STORY_OPTION=0, STORY_ALLOW_SKIP=allow_skip)
        h.story_popup_timeout = Timer(10, count=20)
        h._story_confirm = Timer(0.5, count=1)
        h._story_option_timer = Timer(2)
        h._story_option_record = options_count
        h._story_option_confirm = Timer(0)
        h._story_multi_clear_count = 0
        h._story_multi_clear_timer = Timer(60).start()
        h._is_story_black = MagicMock(return_value=False)
        h.interval_reset = MagicMock()
        h.appear_then_click = MagicMock(return_value=False)
        h.appear = MagicMock(side_effect=lambda btn, **kw: btn == STORY_SKIP_3)

        options = [
            Button(area=(330, 200 + i * 60, 980, 250 + i * 60), color=(247, 247, 247),
                   button=(330, 200 + i * 60, 980, 250 + i * 60),
                   name=f'STORY_OPTION_{i + 1}_OF_{options_count}')
            for i in range(options_count)
        ]
        h._story_option_buttons_2 = MagicMock(return_value=options)

        alternating = [str(options[0]), str(OS_CLICK_SAFE_AREA)] * 5
        h.device = FakeDevice(initial_clicks=alternating)
        return h, options[0]

    def test_bounded_reset_allows_two_clears_per_60s_window_then_stops(self):
        h, opt = self._make_story_handler(allow_skip=False, options_count=1)

        # Clear #1
        self.assertTrue(h.story_skip())
        self.assertEqual(h._story_multi_clear_count, 1)
        # Old alternating clicks removed; only the newly clicked option remains
        self.assertEqual(list(h.device.click_record), [str(opt)])

        # Rebuild alternating history for Clear #2 inside same 60s window
        h._story_option_timer.clear()
        h._story_option_record = 1
        h.device.click_record = deque([str(opt), str(OS_CLICK_SAFE_AREA)] * 5, maxlen=15)
        self.assertTrue(h.story_skip())
        self.assertEqual(h._story_multi_clear_count, 2)
        self.assertEqual(list(h.device.click_record), [str(opt)])

        # Attempt #3 inside same 60s window MUST NOT clear click_record
        h._story_option_timer.clear()
        h._story_option_record = 1
        h.device.click_record = deque([str(opt), str(OS_CLICK_SAFE_AREA)] * 5, maxlen=15)
        self.assertTrue(h.story_skip())
        self.assertEqual(h._story_multi_clear_count, 2)
        self.assertGreaterEqual(list(h.device.click_record).count(str(opt)), 5)

        # After 60s window expires, counter resets and clearing works again
        h._story_multi_clear_timer = Timer(0).start()
        h._story_option_timer.clear()
        h._story_option_record = 1
        h.device.click_record = deque([str(opt), str(OS_CLICK_SAFE_AREA)] * 5, maxlen=15)
        self.assertTrue(h.story_skip())
        self.assertEqual(h._story_multi_clear_count, 1)
        self.assertEqual(list(h.device.click_record), [str(opt)])

    def test_no_clear_when_story_allow_skip_or_multiple_options(self):
        # STORY_ALLOW_SKIP=True -> never clears
        h1, opt1 = self._make_story_handler(allow_skip=True, options_count=1)
        self.assertTrue(h1.story_skip())
        self.assertEqual(h1._story_multi_clear_count, 0)
        self.assertGreaterEqual(list(h1.device.click_record).count(str(opt1)), 5)

        # Multiple options (options_count=2) -> never clears
        h2, opt2 = self._make_story_handler(allow_skip=False, options_count=2)
        self.assertTrue(h2.story_skip())
        self.assertEqual(h2._story_multi_clear_count, 0)
        self.assertGreaterEqual(list(h2.device.click_record).count(str(opt2)), 5)


if __name__ == '__main__':
    unittest.main()
