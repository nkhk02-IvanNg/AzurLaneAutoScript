"""Offline unit tests for EmulatorRestart, MuMu 15 control commands, PID guard, and offline recovery."""

import json
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from adbutils.errors import AdbError

from alas import AzurLaneAutoScript
from module.device.connection import retry as connection_retry
from module.device.platform.emulator_windows import Emulator, EmulatorInstance
from module.device.platform.platform_windows import PlatformWindows
from module.exception import EmulatorNotRunningError, RequestHumanTakeover


class TestMuMu15ControlAndPidGuard(unittest.TestCase):
    def test_single_to_console_supports_mumu12_and_mumu15(self):
        self.assertEqual(
            Emulator.single_to_console(r'D:\MuMu\nx_main\MuMuNxMain.exe'),
            r'D:\MuMu\nx_main\MuMuManager.exe',
        )
        self.assertEqual(
            Emulator.single_to_console(r'D:\MuMu\shell\MuMuPlayer.exe'),
            r'D:\MuMu\shell\MuMuManager.exe',
        )
        self.assertEqual(
            Emulator.path_to_type(r'D:\Program Files\Netease\MuMu\nx_main\MuMuNxMain.exe'),
            Emulator.MuMuPlayer12,
        )

    def test_get_mumu12_info_parses_flat_and_nested_json(self):
        flat = json.dumps({'pid': 4321, 'is_process_started': True, 'is_android_started': True}).encode('utf-8')
        nested = json.dumps({'0': {'pid': 9876, 'is_android_started': False}}).encode('utf-8')

        with patch('module.device.platform.platform_windows.subprocess.run') as mock_run:
            mock_run.return_value = SimpleNamespace(stdout=flat)
            self.assertEqual(PlatformWindows.get_mumu12_info('MuMuManager.exe', 0)['pid'], 4321)

            mock_run.return_value = SimpleNamespace(stdout=nested)
            self.assertEqual(PlatformWindows.get_mumu12_info('MuMuManager.exe', 0)['pid'], 9876)

            mock_run.return_value = SimpleNamespace(stdout=b'not-json')
            self.assertEqual(PlatformWindows.get_mumu12_info('MuMuManager.exe', 0), {})

            mock_run.side_effect = subprocess.TimeoutExpired(cmd='MuMuManager.exe', timeout=10)
            self.assertEqual(PlatformWindows.get_mumu12_info('MuMuManager.exe', 0), {})

    def test_start_mumu12_instance_uses_control_launch(self):
        with patch.object(PlatformWindows, 'execute') as mock_exec:
            PlatformWindows.start_mumu12_instance(r'D:\MuMu\nx_main\MuMuManager.exe', 0)
        mock_exec.assert_called_once_with(r'"D:\MuMu\nx_main\MuMuManager.exe" control -v 0 launch')

    def test_stop_mumu12_instance_graceful_shutdown_does_not_force_kill(self):
        info_seq = [
            {'pid': 5555, 'is_process_started': True, 'is_android_started': True},
            {'pid': 5555, 'is_process_started': False, 'is_android_started': False},
        ]
        with patch.object(PlatformWindows, 'get_mumu12_info', side_effect=info_seq), \
             patch('module.device.platform.platform_windows.subprocess.run') as mock_run, \
             patch('module.device.platform.platform_windows.time.sleep'), \
             patch('psutil.Process') as mock_proc:
            stopped = PlatformWindows.stop_mumu12_instance('MuMuManager.exe', 0, timeout=5)

        self.assertTrue(stopped)
        called_cmd = mock_run.call_args[0][0]
        self.assertEqual(called_cmd, ['MuMuManager.exe', 'control', '-v', '0', 'shutdown'])
        mock_proc.assert_not_called()

    def test_stop_mumu12_instance_force_kills_only_verified_mumu_process(self):
        # Hung MuMuNxDevice.exe PID -> allowed to kill
        fake_mumu = MagicMock()
        fake_mumu.name.return_value = 'MuMuNxDevice.exe'
        with patch.object(
            PlatformWindows, 'get_mumu12_info',
            return_value={'pid': 7777, 'is_process_started': True, 'is_android_started': True},
        ), patch('module.device.platform.platform_windows.subprocess.run'), \
           patch('module.device.platform.platform_windows.time.sleep'), \
           patch('psutil.Process', return_value=fake_mumu):
            stopped = PlatformWindows.stop_mumu12_instance('MuMuManager.exe', 0, timeout=0)

        self.assertTrue(stopped)
        fake_mumu.kill.assert_called_once()
        fake_mumu.wait.assert_called_once_with(timeout=5)

    def test_stop_mumu12_instance_refuses_to_kill_unrelated_pid(self):
        # Guard against recycled PID belonging to an unrelated process (e.g. Alas.exe / explorer.exe)
        for unsafe_name in ('Alas.exe', 'explorer.exe', 'python.exe'):
            fake_other = MagicMock()
            fake_other.name.return_value = unsafe_name
            with patch.object(
                PlatformWindows, 'get_mumu12_info',
                return_value={'pid': 8888, 'is_process_started': True, 'is_android_started': True},
            ), patch('module.device.platform.platform_windows.subprocess.run'), \
               patch('module.device.platform.platform_windows.time.sleep'), \
               patch('psutil.Process', return_value=fake_other):
                stopped = PlatformWindows.stop_mumu12_instance('MuMuManager.exe', 0, timeout=0)

            self.assertFalse(stopped, f'Must refuse to kill unrelated process {unsafe_name}')
            fake_other.kill.assert_not_called()

    def test_emulator_start_sets_and_clears_recursion_guard(self):
        plat = object.__new__(PlatformWindows)
        seen_flag = []

        def fake_wrapper(fn):
            seen_flag.append(getattr(plat, '_in_emulator_start', False))
            return True

        plat._emulator_function_wrapper = fake_wrapper
        plat._emulator_stop = MagicMock()
        plat._emulator_start = MagicMock()
        plat.emulator_start_watch = MagicMock(return_value=True)

        self.assertTrue(plat.emulator_start())
        self.assertTrue(all(seen_flag))
        self.assertFalse(plat._in_emulator_start)

        # Even if an unexpected error occurs inside, finally resets _in_emulator_start to False
        plat.emulator_start_watch = MagicMock(side_effect=RuntimeError('boom'))
        with self.assertRaises(RuntimeError):
            plat.emulator_start()
        self.assertFalse(plat._in_emulator_start)


class TestDeviceOfflineRecoveryAndRecursionGuard(unittest.TestCase):
    def _make_conn(self, handle_error=True, has_emulator=True, in_emulator_start=False):
        class DummyConn:
            def __init__(self):
                self.config = SimpleNamespace(Error_HandleError=handle_error)
                self.emulator_instance = object() if has_emulator else None
                self._in_emulator_start = in_emulator_start
                self.reconnect_calls = 0

            def adb_reconnect(self):
                self.reconnect_calls += 1

            def adb_start_server(self):
                pass

            @connection_retry
            def failing_offline(self):
                raise AdbError("device '127.0.0.1:16384' is offline")

            @connection_retry
            def failing_non_offline(self):
                raise AdbError("some fatal protocol error")

        return DummyConn()

    def test_offline_error_triggers_emulator_not_running_error(self):
        conn = self._make_conn(handle_error=True, has_emulator=True, in_emulator_start=False)
        with patch('module.device.connection.time.sleep'), \
             patch('module.device.connection.RETRY_TRIES', 2):
            with self.assertRaises(EmulatorNotRunningError):
                conn.failing_offline()
        self.assertGreaterEqual(conn.reconnect_calls, 1)

    def test_recursion_guard_blocks_nested_emulator_restart(self):
        conn = self._make_conn(handle_error=True, has_emulator=True, in_emulator_start=True)
        with patch('module.device.connection.time.sleep'), \
             patch('module.device.connection.RETRY_TRIES', 2):
            with self.assertRaises(RequestHumanTakeover):
                conn.failing_offline()

    def test_offline_without_handle_error_or_emulator_raises_human_takeover(self):
        conn1 = self._make_conn(handle_error=False, has_emulator=True)
        conn2 = self._make_conn(handle_error=True, has_emulator=False)
        with patch('module.device.connection.time.sleep'), \
             patch('module.device.connection.RETRY_TRIES', 2):
            with self.assertRaises(RequestHumanTakeover):
                conn1.failing_offline()
            with self.assertRaises(RequestHumanTakeover):
                conn2.failing_offline()
            with self.assertRaises(RequestHumanTakeover):
                conn1.failing_non_offline()


class TestAlasEmulatorRestartScheduling(unittest.TestCase):
    def test_emulator_restart_with_cached_device_releases_and_schedules_restart(self):
        alas = object.__new__(AzurLaneAutoScript)
        alas.config_name = 'test'
        cfg = SimpleNamespace(
            task_delay=MagicMock(),
            task_call=MagicMock(),
            Error_HandleError=True,
        )
        alas.__dict__['config'] = cfg
        fake_device = MagicMock()
        fake_device.emulator_start.return_value = True
        alas.__dict__['device'] = fake_device

        alas.emulator_restart()

        fake_device.nemu_ipc_release.assert_called_once()
        fake_device.emulator_start.assert_called_once()
        self.assertNotIn('device', alas.__dict__)
        cfg.task_delay.assert_called_once_with(server_update=True)
        cfg.task_call.assert_called_once_with('Restart')

    def test_emulator_restart_without_cached_device_uses_mumu_control_directly(self):
        alas = object.__new__(AzurLaneAutoScript)
        alas.config_name = 'test'
        cfg = SimpleNamespace(
            EmulatorInfo_Emulator='MuMuPlayer12',
            EmulatorInfo_path=r'D:\MuMu\nx_main\MuMuNxMain.exe',
            EmulatorInfo_name='MuMuPlayer-12.0-0',
            Emulator_Serial='127.0.0.1:16384',
            task_delay=MagicMock(),
            task_call=MagicMock(),
        )
        alas.__dict__['config'] = cfg

        with patch('alas.os.name', 'nt'), \
             patch.object(PlatformWindows, 'stop_mumu12_instance', return_value=True) as mock_stop, \
             patch.object(PlatformWindows, 'start_mumu12_instance') as mock_start, \
             patch.object(PlatformWindows, 'wait_mumu12_started', return_value=True) as mock_wait:
            alas.emulator_restart()

        mock_stop.assert_called_once_with('D:/MuMu/nx_main/MuMuManager.exe', 0)
        mock_start.assert_called_once_with('D:/MuMu/nx_main/MuMuManager.exe', 0)
        mock_wait.assert_called_once_with('D:/MuMu/nx_main/MuMuManager.exe', 0, timeout=180)
        self.assertNotIn('device', alas.__dict__)
        cfg.task_delay.assert_called_once_with(server_update=True)
        cfg.task_call.assert_called_once_with('Restart')

    def test_run_auto_restarts_emulator_on_emulator_not_running_error(self):
        alas = object.__new__(AzurLaneAutoScript)
        alas.config_name = 'test'
        cfg = SimpleNamespace(
            Error_HandleError=True,
            Error_SaveError=False,
            Error_OnePushConfig='',
            task_call=MagicMock(),
        )
        alas.__dict__['config'] = cfg
        fake_device = MagicMock()
        fake_device.emulator_instance = object()
        fake_device.emulator_start.return_value = True
        alas.__dict__['device'] = fake_device
        alas.save_error_log = MagicMock()
        alas.dummy_task = MagicMock(side_effect=EmulatorNotRunningError('device offline'))

        result = alas.run('dummy_task', skip_first_screenshot=True)

        self.assertFalse(result)
        fake_device.nemu_ipc_release.assert_called_once()
        fake_device.emulator_start.assert_called_once()
        self.assertNotIn('device', alas.__dict__)
        cfg.task_call.assert_called_once_with('Restart')

    def test_run_does_not_recurse_when_emulator_restart_itself_fails(self):
        alas = object.__new__(AzurLaneAutoScript)
        alas.config_name = 'test'
        cfg = SimpleNamespace(
            Error_HandleError=True,
            Error_SaveError=False,
            Error_OnePushConfig='',
            task_call=MagicMock(),
        )
        alas.__dict__['config'] = cfg
        fake_device = MagicMock()
        fake_device.emulator_instance = object()
        alas.__dict__['device'] = fake_device
        alas.save_error_log = MagicMock()
        alas.emulator_restart = MagicMock(side_effect=EmulatorNotRunningError('failed'))

        with patch('alas.handle_notify') as mock_notify:
            with self.assertRaises(SystemExit) as ctx:
                alas.run('emulator_restart', skip_first_screenshot=True)

        self.assertEqual(ctx.exception.code, 1)
        fake_device.emulator_start.assert_not_called()
        mock_notify.assert_called_once()


if __name__ == '__main__':
    unittest.main()
