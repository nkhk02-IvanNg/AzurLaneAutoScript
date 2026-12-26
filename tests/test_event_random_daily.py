"""Unit tests for `module.event_random_daily.parser`."""

import unittest

from module.event_random_daily.parser import (
    classify_random_task,
    is_random_daily_title,
    parse_progress,
    parse_random_task_card,
)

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

    def test_title_matching(self):
        self.assertTrue(is_random_daily_title('『诺曼底活动』进阶PT每日随机任务'))
        self.assertTrue(is_random_daily_title('进阶PT每日随机任务'))
        self.assertTrue(is_random_daily_title('『列克星敦II轻量化复刻』进阶PT每日随机任务'))
        self.assertFalse(is_random_daily_title('SP首次通关'))
        self.assertFalse(is_random_daily_title('每日SP通关'))

    def test_progress_parsing(self):
        self.assertEqual(parse_progress('1/3'), (1, 3))
        self.assertEqual(parse_progress('0 / 300'), (0, 300))
        self.assertEqual(parse_progress('2／2'), (2, 2))
        self.assertEqual(parse_progress('1l3'), (1, 3))
        self.assertEqual(parse_progress(''), (0, 0))

    def test_card_parse_and_remain(self):
        card = parse_random_task_card('『献给你的浪漫序章』进阶PT每日随机任务', '通过3次任意活动关卡', '1/3')
        self.assertIsNotNone(card)
        self.assertEqual(card.task_key, 'clear_event_stage')
        self.assertEqual(card.remain, 2)
        self.assertFalse(card.completed)

        done_card = parse_random_task_card('进阶PT每日随机任务', '打开任意科技箱1个', '1/1')
        self.assertIsNotNone(done_card)
        self.assertTrue(done_card.completed)
        self.assertEqual(done_card.remain, 0)

        self.assertIsNone(parse_random_task_card('进阶PT挑战任务-阿尔萨斯', '使用阿尔萨斯击败B3旗舰', '0/1'))


if __name__ == '__main__':
    unittest.main()
