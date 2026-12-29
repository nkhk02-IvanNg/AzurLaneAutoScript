"""Offline unit tests for Modern WebUI API (module.webui.api), dashboard metrics, and log maintenance."""

import contextlib
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from starlette.applications import Starlette
from starlette.testclient import TestClient

# Importing module.webui.api transitively calls import_fake_pil_module() from
# module.webui.process_manager. Preserve real PIL modules for sibling tests.
_SAVED_PIL = {k: v for k, v in sys.modules.items() if k == 'PIL' or k.startswith('PIL.')}
from module.webui import api as webui_api  # noqa: E402
if _SAVED_PIL:
    sys.modules.update(_SAVED_PIL)
else:
    from module.webui.fake_pil_module import remove_fake_pil_module  # noqa: E402
    remove_fake_pil_module()
from module.webui.dashboard import (
    _format_countdown,
    compute_fleet_morale,
    parse_today_log_metrics,
)
from module.webui.log_maintenance import cleanup_old_logs, get_log_storage_stats


@contextlib.contextmanager
def _temp_cwd(path):
    orig = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(orig)


class TestLogMaintenance(unittest.TestCase):
    def test_stats_and_cleanup_respect_retention_and_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = os.path.join(tmp, 'log')
            err_dir = os.path.join(log_dir, 'error')
            os.makedirs(err_dir)

            today = datetime.now().date()
            old_date = (today - timedelta(days=20)).strftime('%Y-%m-%d')
            recent_date = (today - timedelta(days=3)).strftime('%Y-%m-%d')
            today_str = today.strftime('%Y-%m-%d')

            files = {
                f'{old_date}_alas.txt': b'A' * 1024,
                f'{recent_date}_alas.txt': b'B' * 512,
                f'{today_str}_alas.txt': b'C' * 256,
                'notes.txt': b'D' * 128,  # non-dated file must never be deleted
            }
            for fn, data in files.items():
                with open(os.path.join(log_dir, fn), 'wb') as f:
                    f.write(data)

            # Create 5 error folders with staggered mtimes; keep newest 2
            base_ts = 1700000000
            for i in range(5):
                sub = os.path.join(err_dir, f'{1798000000000 + i}')
                os.makedirs(sub)
                fp = os.path.join(sub, 'log.txt')
                with open(fp, 'wb') as f:
                    f.write(b'E' * 200)
                os.utime(sub, (base_ts + i * 10, base_ts + i * 10))

            stats = get_log_storage_stats(log_dir)
            self.assertEqual(stats['log_files'], 4)
            self.assertEqual(stats['log_bytes'], 1024 + 512 + 256 + 128)
            self.assertEqual(stats['error_dirs'], 5)
            self.assertEqual(stats['error_bytes'], 1000)
            self.assertEqual(stats['total_bytes'], stats['log_bytes'] + stats['error_bytes'])

            # Dry run reports counts & bytes without deleting anything
            dry = cleanup_old_logs(log_dir=log_dir, keep_log_days=14, keep_error_count=2, dry_run=True)
            self.assertTrue(dry['dry_run'])
            self.assertEqual(dry['deleted_logs'], 1)
            self.assertEqual(dry['deleted_errors'], 3)
            self.assertEqual(dry['freed_bytes'], 1024 + 600)
            self.assertEqual(dry['log_files'], 4)
            self.assertEqual(dry['error_dirs'], 5)

            # Real cleanup deletes only stale log and 3 oldest error dirs
            res = cleanup_old_logs(log_dir=log_dir, keep_log_days=14, keep_error_count=2, dry_run=False)
            self.assertEqual(res['deleted_logs'], 1)
            self.assertEqual(res['deleted_errors'], 3)
            self.assertEqual(res['log_files'], 3)
            self.assertEqual(res['error_dirs'], 2)
            self.assertFalse(os.path.exists(os.path.join(log_dir, f'{old_date}_alas.txt')))
            self.assertTrue(os.path.exists(os.path.join(log_dir, f'{today_str}_alas.txt')))
            self.assertTrue(os.path.exists(os.path.join(log_dir, f'{recent_date}_alas.txt')))
            self.assertTrue(os.path.exists(os.path.join(log_dir, 'notes.txt')))
            remaining_errs = sorted(os.listdir(err_dir))
            self.assertEqual(remaining_errs, ['1798000000003', '1798000000004'])


class TestDashboardMetricsAndMorale(unittest.TestCase):
    def test_parse_today_log_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = datetime.now().strftime('%Y-%m-%d')
            log_path = os.path.join(tmp, f'{today}_testinst.txt')
            lines = [
                f'{today} 08:10:01.100 | INFO | [Screen_size] 1920x1080 -> 1280x720 (scale=1.50x)',
                f'{today} 08:10:02.200 | INFO | Scheduler: Start task `OpsiHazard1Leveling`',
                f'{today} 08:11:00.000 | INFO | OS hazard 1 leveling, zone_id=22',
                f'{today} 08:11:05.000 | INFO | Action points: 132(1850), oil: 9876',
                f'{today} 08:11:10.000 | INFO | [OCR_SHOP_YELLOW_COINS 0.05s] 42000',
                f'{today} 08:11:11.000 | INFO | [OCR_SHOP_PURPLE_COINS 0.05s] 1350',
                f'{today} 08:12:00.000 | INFO | Combat execute',
                f'{today} 08:13:00.000 | INFO | Found Akashi on map',
                f'{today} 09:00:00.000 | INFO | Received rewards from 2 projects',
                f'{today} 09:05:00.000 | WARNING | Mild warning message',
                f'{today} 09:06:00.000 | ERROR | GameStuckError: Wait too long',
            ]
            with open(log_path, 'w', encoding='utf-8') as f:
                f.write('\n'.join(lines) + '\n')

            m = parse_today_log_metrics('testinst', log_dir=tmp)
            self.assertTrue(m['log_exists'])
            self.assertTrue(m['is_today'])
            self.assertEqual(m['battles_today'], 1)
            self.assertEqual(m['hourly_battles'][8], 1)
            self.assertEqual(m['tasks_started'], 1)
            self.assertEqual(m['cl1_runs'], 1)
            self.assertEqual(m['akashi_hits'], 1)
            self.assertEqual(m['research_claimed'], 2)
            self.assertEqual(m['warnings_count'], 1)
            self.assertEqual(m['errors_count'], 1)
            self.assertEqual(m['latest_ap_current'], 132)
            self.assertEqual(m['latest_ap_total'], 1850)
            self.assertEqual(m['latest_oil'], 9876)
            self.assertEqual(m['latest_yellow_coins'], 42000)
            self.assertEqual(m['latest_purple_coins'], 1350)
            self.assertIn('1920x1080', m['latest_screen_size'])

    def test_compute_fleet_morale_caps_dock_at_119_and_dorm_at_150(self):
        now = datetime(2026, 12, 29, 12, 0, 0)
        cfg = {
            'Main': {
                'Scheduler': {'Enable': True},
                'Campaign': {'Name': '12-4'},
                'Fleet': {'Fleet1': 1, 'Fleet2': 2},
                'Emotion': {
                    'Fleet1Value': 100,
                    'Fleet1Record': now - timedelta(hours=3),
                    'Fleet1Recover': 'not_in_dormitory',
                    'Fleet1Control': 'prevent_green_face',
                    'Fleet1Oath': False,
                    'Fleet2Value': 100,
                    'Fleet2Record': now - timedelta(hours=3),
                    'Fleet2Recover': 'dormitory_floor_1',
                    'Fleet2Control': 'keep_high_emotion',
                    'Fleet2Oath': True,
                },
            },
            'Event': {
                'Scheduler': {'Enable': False},
            },
        }
        fleets = compute_fleet_morale(cfg, now=now)
        self.assertEqual(len(fleets), 2)
        f1, f2 = fleets[0], fleets[1]
        # Dock (not_in_dormitory): max is 119
        self.assertEqual(f1['max'], 119)
        self.assertEqual(f1['value'], 119)
        # Dormitory floor 1 (+oath): max is 150
        self.assertEqual(f2['max'], 150)
        self.assertEqual(f2['value'], 150)

    def test_format_countdown(self):
        now = datetime(2026, 12, 29, 12, 0, 0)
        self.assertEqual(_format_countdown(now - timedelta(seconds=10), now), '待执行')
        self.assertEqual(_format_countdown(now + timedelta(minutes=15), now), '15分钟后')
        self.assertEqual(_format_countdown(now + timedelta(hours=2, minutes=30), now), '2时 30分后')
        self.assertEqual(_format_countdown(now + timedelta(days=1, hours=4), now), '1天 4时后')


class TestWebUIApiHelpersAndEndpoints(unittest.TestCase):
    def test_pure_helpers(self):
        self.assertTrue(webui_api._validate_instance_name('alas'))
        self.assertTrue(webui_api._validate_instance_name('my_bot-2'))
        self.assertFalse(webui_api._validate_instance_name('template'))
        self.assertFalse(webui_api._validate_instance_name('../evil'))
        self.assertFalse(webui_api._validate_instance_name(''))
        self.assertFalse(webui_api._validate_instance_name('bad name'))

        dt = datetime(2026, 12, 29, 1, 2, 3)
        self.assertEqual(webui_api._json_safe({'t': [dt]}), {'t': ['2026-12-29 01:02:03']})

        e1 = webui_api._parse_log_entry('2026-12-29 00:34:08.587 | ERROR | GameStuckError: Wait too long', 1)
        self.assertEqual(e1['level'], 'ERROR')
        self.assertEqual(e1['time'], '00:34:08')
        self.assertIn('GameStuckError', e1['text'])

        e2 = webui_api._parse_log_entry('WARNING 12:00:01 │ Retry failed', 2)
        self.assertEqual(e2['level'], 'WARNING')
        self.assertEqual(e2['time'], '12:00:01')

        e3 = webui_api._parse_log_entry('Traceback (most recent call last):', 3)
        self.assertEqual(e3['level'], 'ERROR')

    def test_http_endpoints_auth_errors_morale_dashboard_and_cleanup(self):
        app = Starlette(routes=webui_api.get_api_routes())
        client = TestClient(app)

        with tempfile.TemporaryDirectory() as tmp:
            err_id = '1798475648589'
            err_folder = os.path.join(tmp, 'log', 'error', err_id)
            os.makedirs(err_folder)
            with open(os.path.join(err_folder, 'log.txt'), 'w', encoding='utf-8') as f:
                f.write('═══════════════════════\nOPSIOBSCURE\n═══════════════════════\n'
                        '2026-12-29 00:34:08.587 | ERROR | GameStuckError: Wait too long\n')
            with open(os.path.join(err_folder, 'shot.png'), 'wb') as f:
                f.write(b'\x89PNG\r\n\x1a\n')

            fake_cfg = {
                'Alas': {
                    'Emulator': {
                        'Serial': '127.0.0.1:16384',
                        'ScreenshotMethod': 'nemu_ipc',
                        'ControlMethod': 'MaaTouch',
                        'HighResScaling': True,
                    },
                    'EmulatorInfo': {'name': 'MuMuPlayer-12.0-0'},
                },
                'OpsiHazard1Leveling': {'OpsiHazard1Leveling': {'PermanentLeveling': True}},
                'OpsiGeneral': {'OpsiGeneral': {'DoRandomMapEvent': False, 'AkashiShopFilter': 'ActionPoint'}},
                'Main': {
                    'Scheduler': {'Enable': True},
                    'Campaign': {'Name': '12-4'},
                    'Fleet': {'Fleet1': 1, 'Fleet2': 2},
                    'Emotion': {
                        'Fleet1Value': 80,
                        'Fleet1Record': datetime(2026, 12, 29, 0, 0, 0),
                        'Fleet1Recover': 'not_in_dormitory',
                        'Fleet2Value': 90,
                        'Fleet2Record': datetime(2026, 12, 29, 0, 0, 0),
                        'Fleet2Recover': 'dormitory_floor_1',
                    },
                },
            }

            fake_updater = MagicMock()
            fake_updater.read_file.side_effect = lambda n: fake_cfg
            fake_pm = SimpleNamespace(state=1, alive=True, renderables=[])
            fake_deploy = SimpleNamespace(Password='secret123', Theme='default', Repository='fork')

            with _temp_cwd(tmp), \
                 patch.object(webui_api.State, 'deploy_config', fake_deploy), \
                 patch.object(webui_api.State, 'config_updater', fake_updater), \
                 patch.object(webui_api, 'alas_instance', return_value=['testinst']), \
                 patch.object(webui_api, '_get_git_sync_status', return_value={'branch': 'master'}), \
                 patch.object(webui_api, '_get_instance_queues', return_value=([], [], [], fake_cfg)), \
                 patch.object(webui_api.ProcessManager, 'get_manager', return_value=fake_pm):
                # 1) Auth enforced when Password is set
                self.assertEqual(client.get('/api/meta').status_code, 401)
                r_meta = client.get('/api/meta', headers={'X-Alas-Key': 'secret123'})
                self.assertEqual(r_meta.status_code, 200)
                self.assertEqual(r_meta.json()['instances'], ['testinst'])

                # 2) Dashboard exposes DoRandomMapEvent as switches.akashi_scan
                r_dash = client.get('/api/instances/testinst/dashboard?key=secret123')
                self.assertEqual(r_dash.status_code, 200)
                dash = r_dash.json()
                self.assertTrue(dash['switches']['high_res_scaling'])
                self.assertTrue(dash['switches']['permanent_cl1'])
                self.assertFalse(dash['switches']['akashi_scan'])

                # 3) Morale calibration clamps dock fleet to 119 and dorm fleet to 150
                r_m1 = client.post(
                    '/api/instances/testinst/morale',
                    headers={'X-Alas-Key': 'secret123'},
                    json={'task': 'Main', 'fleet': 1, 'value': 150},
                )
                self.assertEqual(r_m1.status_code, 200)
                self.assertEqual(r_m1.json()['value'], 119)
                self.assertEqual(r_m1.json()['max'], 119)

                r_m2 = client.post(
                    '/api/instances/testinst/morale',
                    headers={'X-Alas-Key': 'secret123'},
                    json={'task': 'Main', 'fleet': 2, 'value': 150},
                )
                self.assertEqual(r_m2.status_code, 200)
                self.assertEqual(r_m2.json()['value'], 150)
                self.assertEqual(r_m2.json()['max'], 150)

                # 4) Error listing, detail, image serving, path traversal rejection, and deletion
                r_errs = client.get('/api/errors', headers={'X-Alas-Key': 'secret123'})
                self.assertEqual(r_errs.status_code, 200)
                errs = r_errs.json()['errors']
                self.assertEqual(len(errs), 1)
                self.assertEqual(errs[0]['id'], err_id)
                self.assertEqual(errs[0]['task'], 'OPSIOBSCURE')
                self.assertEqual(errs[0]['error_type'], 'GameStuckError')

                r_det = client.get(f'/api/errors/{err_id}', headers={'X-Alas-Key': 'secret123'})
                self.assertEqual(r_det.status_code, 200)
                self.assertIn('GameStuckError', r_det.json()['log'])

                r_img = client.get(f'/api/errors/{err_id}/image/shot.png', headers={'X-Alas-Key': 'secret123'})
                self.assertEqual(r_img.status_code, 200)

                r_bad = client.get(f'/api/errors/{err_id}/image/secret.txt', headers={'X-Alas-Key': 'secret123'})
                self.assertEqual(r_bad.status_code, 400)

                r_del = client.delete(f'/api/errors/{err_id}', headers={'X-Alas-Key': 'secret123'})
                self.assertEqual(r_del.status_code, 200)
                self.assertFalse(os.path.exists(err_folder))

                # 5) Log storage & cleanup endpoints
                r_st = client.get('/api/logs/storage', headers={'X-Alas-Key': 'secret123'})
                self.assertEqual(r_st.status_code, 200)
                self.assertEqual(r_st.json()['error_dirs'], 0)

                r_cl = client.post(
                    '/api/logs/cleanup',
                    headers={'X-Alas-Key': 'secret123'},
                    json={'keep_log_days': 14, 'keep_error_count': 30},
                )
                self.assertEqual(r_cl.status_code, 200)


if __name__ == '__main__':
    unittest.main()
