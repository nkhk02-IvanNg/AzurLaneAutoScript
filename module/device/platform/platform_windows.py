import ctypes
import json
import re
import subprocess
import time

from deploy.Windows.utils import DataProcessInfo
from module.base.decorator import run_once
from module.base.timer import Timer
from module.device.connection import AdbDeviceWithStatus
from module.device.platform.platform_base import PlatformBase
from module.device.platform.emulator_windows import Emulator, EmulatorInstance, EmulatorManager
from module.logger import logger


class EmulatorUnknown(Exception):
    pass


def get_focused_window():
    return ctypes.windll.user32.GetForegroundWindow()


def set_focus_window(hwnd):
    ctypes.windll.user32.SetForegroundWindow(hwnd)


def minimize_window(hwnd):
    ctypes.windll.user32.ShowWindow(hwnd, 6)


def get_window_title(hwnd):
    """Returns the window title as a string."""
    text_len_in_characters = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    string_buffer = ctypes.create_unicode_buffer(
        text_len_in_characters + 1)  # +1 for the \0 at the end of the null-terminated string.
    ctypes.windll.user32.GetWindowTextW(hwnd, string_buffer, text_len_in_characters + 1)
    return string_buffer.value


def flash_window(hwnd, flash=True):
    ctypes.windll.user32.FlashWindow(hwnd, flash)


class PlatformWindows(PlatformBase, EmulatorManager):
    @classmethod
    def execute(cls, command):
        """
        Args:
            command (str):

        Returns:
            subprocess.Popen:
        """
        command = command.replace(r"\\", "/").replace("\\", "/").replace('"', '"')
        logger.info(f'Execute: {command}')
        # `close_fds` only work on Windows
        # `start_new_session` to avoid emulator getting tree-killed when Alas gets killed
        return subprocess.Popen(command, close_fds=True, start_new_session=True)

    @classmethod
    def kill_process_by_regex(cls, regex: str) -> int:
        """
        Kill processes with cmdline match the given regex.

        Args:
            regex:

        Returns:
            int: Number of processes killed
        """
        # Import psutil on demand, it costs about 11ms and is only used here,
        # keeping it out of the startup path of the device stack
        import psutil

        count = 0

        for proc in psutil.process_iter():
            cmdline = DataProcessInfo(proc=proc, pid=proc.pid).cmdline
            if re.search(regex, cmdline):
                logger.info(f'Kill emulator: {cmdline}')
                proc.kill()
                count += 1

        return count

    @classmethod
    def get_mumu12_info(cls, console_path: str, instance_id: int) -> dict:
        """Query MuMuManager.exe info -v <id> safely with timeout."""
        try:
            res = subprocess.run(
                [console_path, 'info', '-v', str(instance_id)],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            text = res.stdout.decode('utf-8', errors='replace').strip()
            if not text:
                return {}
            data = json.loads(text)
            if isinstance(data, dict):
                if str(instance_id) in data and isinstance(data[str(instance_id)], dict):
                    return data[str(instance_id)]
                return data
        except Exception as e:
            logger.warning(f'Failed to query MuMu info for instance {instance_id}: {e}')
        return {}

    @classmethod
    def stop_mumu12_instance(cls, console_path: str, instance_id: int, timeout: int = 15) -> bool:
        """Gracefully shut down a single MuMu 12/15 instance; force-kill ONLY its PID if hung."""
        info = cls.get_mumu12_info(console_path, instance_id)
        target_pid = None
        if info:
            try:
                raw_pid = info.get('pid')
                if raw_pid:
                    target_pid = int(raw_pid)
            except (TypeError, ValueError):
                target_pid = None

        cmd = [console_path, 'control', '-v', str(instance_id), 'shutdown']
        logger.info(f'Execute: {" ".join(cmd)}')
        try:
            subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except subprocess.TimeoutExpired:
            logger.warning(f'MuMu instance {instance_id} shutdown command timed out after {timeout}s')
        except OSError:
            raise
        except Exception as e:
            logger.warning(f'MuMu instance {instance_id} shutdown command error: {e}')

        # Poll until this specific instance stops
        deadline = time.time() + timeout
        stopped = False
        while time.time() < deadline:
            cur = cls.get_mumu12_info(console_path, instance_id)
            if cur and not cur.get('is_process_started') and not cur.get('is_android_started'):
                stopped = True
                break
            if target_pid is not None:
                import psutil
                if not psutil.pid_exists(target_pid):
                    stopped = True
                    break
            time.sleep(1)

        if not stopped:
            import psutil
            cur = cls.get_mumu12_info(console_path, instance_id)
            pid_to_kill = target_pid
            if cur and cur.get('pid'):
                try:
                    pid_to_kill = int(cur.get('pid'))
                except (TypeError, ValueError):
                    pass
            if pid_to_kill:
                try:
                    proc = psutil.Process(pid_to_kill)
                    pname = proc.name().lower()
                    if any(k in pname for k in ('mumunxdevice', 'mumuplayer', 'nemuh', 'nemu')):
                        logger.warning(f'Force killing hung MuMu instance {instance_id} PID={pid_to_kill} ({proc.name()})')
                        proc.kill()
                        proc.wait(timeout=5)
                        stopped = True
                    else:
                        logger.warning(f'Refusing to kill PID {pid_to_kill}: unexpected name {proc.name()}')
                except psutil.NoSuchProcess:
                    stopped = True
                except Exception as e:
                    logger.warning(f'Failed to force kill MuMu instance {instance_id} PID={pid_to_kill}: {e}')
            else:
                killed = cls.kill_process_by_regex(
                    rf'(MuMuNxDevice|MuMuPlayer).*(-v\s+{instance_id}(?:\s|$)|MuMuPlayer-[0-9.]+-{instance_id}(?:\s|$))'
                )
                stopped = killed > 0

        if stopped:
            time.sleep(2)
            logger.info(f'MuMu instance {instance_id} stopped cleanly')
        else:
            logger.warning(f'MuMu instance {instance_id} may still be running after stop attempt')
        return stopped

    @classmethod
    def start_mumu12_instance(cls, console_path: str, instance_id: int):
        """Launch a single MuMu 12/15 instance via official control subcommand."""
        cls.execute(f'"{console_path}" control -v {instance_id} launch')

    @classmethod
    def wait_mumu12_started(cls, console_path: str, instance_id: int, timeout: int = 180) -> bool:
        """Wait until MuMuManager reports is_android_started=True for a specific instance."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            info = cls.get_mumu12_info(console_path, instance_id)
            if info.get('is_android_started'):
                logger.info(f'MuMu instance {instance_id} Android started')
                return True
            time.sleep(2)
        logger.warning(f'MuMu instance {instance_id} did not report Android started within {timeout}s')
        return False

    def _emulator_start(self, instance: EmulatorInstance):
        """
        Start a emulator without error handling
        """
        exe: str = instance.emulator.path
        if instance == Emulator.MuMuPlayer:
            # NemuPlayer.exe
            self.execute(exe)
        elif instance == Emulator.MuMuPlayerX:
            # NemuPlayer.exe -m nemu-12.0-x64-default
            self.execute(f'"{exe}" -m {instance.name}')
        elif instance == Emulator.MuMuPlayer12:
            # MuMuManager.exe control -v 0 launch
            # Launch via MuMuManager instead of MuMuPlayer.exe/MuMuNxMain.exe.
            # MuMuNxMain.exe is a GUI singleton, if two instances get launched at the same time,
            # the second launch request is handed over to a MuMuNxMain.exe that is still initializing
            # and gets silently dropped, while MuMuManager queues requests in backend service.
            if instance.MuMuPlayer12_id is None:
                logger.warning(f'Cannot get MuMu instance index from name {instance.name}')
                return
            self.start_mumu12_instance(Emulator.single_to_console(exe), instance.MuMuPlayer12_id)
        elif instance == Emulator.LDPlayer14 or instance == Emulator.LDPlayer9:
            # ldconsole.exe launch --index 0 --mini
            # LDPlayer above 9 has `--mini` to start as minimized window, `--hide` to start with no frontend window
            self.execute(f'"{Emulator.single_to_console(exe)}" launch --index {instance.LDPlayer_id} --mini')
        elif instance == Emulator.LDPlayerFamily:
            # ldconsole.exe launch --index 0
            self.execute(f'"{Emulator.single_to_console(exe)}" launch --index {instance.LDPlayer_id}')
        elif instance == Emulator.NoxPlayerFamily:
            # Nox.exe -clone:Nox_1
            self.execute(f'"{exe}" -clone:{instance.name}')
        elif instance == Emulator.BlueStacks5:
            # HD-Player.exe --instance Pie64
            self.execute(f'"{exe}" --instance {instance.name}')
        elif instance == Emulator.BlueStacks4:
            # Bluestacks.exe -vmname Android_1
            self.execute(f'"{exe}" -vmname {instance.name}')
        elif instance == Emulator.MEmuPlayer:
            # MEmu.exe MEmu_0
            self.execute(f'"{exe}" {instance.name}')
        else:
            raise EmulatorUnknown(f'Cannot start an unknown emulator instance: {instance}')

    def _emulator_stop(self, instance: EmulatorInstance):
        """
        Stop a emulator without error handling
        """
        exe: str = instance.emulator.path
        if instance == Emulator.MuMuPlayer:
            # MuMu6 does not have multi instance, kill one means kill all
            # Has 4 processes
            # "C:\Program Files\NemuVbox\Hypervisor\NemuHeadless.exe" --comment nemu-6.0-x64-default --startvm
            # "E:\ProgramFiles\MuMu\emulator\nemu\EmulatorShell\NemuPlayer.exe"
            # E:\ProgramFiles\MuMu\emulator\nemu\EmulatorShell\NemuService.exe
            # "C:\Program Files\NemuVbox\Hypervisor\NemuSVC.exe" -Embedding
            self.kill_process_by_regex(
                rf'('
                rf'NemuHeadless.exe'
                rf'|NemuPlayer.exe\"'
                rf'|NemuPlayer.exe$'
                rf'|NemuService.exe'
                rf'|NemuSVC.exe'
                rf')'
            )
        elif instance == Emulator.MuMuPlayerX:
            # MuMu X has 3 processes
            # "E:\ProgramFiles\MuMu9\emulator\nemu9\EmulatorShell\NemuPlayer.exe" -m nemu-12.0-x64-default -s 0 -l
            # "C:\Program Files\Muvm6Vbox\Hypervisor\Muvm6Headless.exe" --comment nemu-12.0-x64-default --startvm xxx
            # "C:\Program Files\Muvm6Vbox\Hypervisor\Muvm6SVC.exe" --Embedding
            self.kill_process_by_regex(
                rf'('
                rf'NemuPlayer.exe.*-m {instance.name}'
                rf'|Muvm6Headless.exe'
                rf'|Muvm6SVC.exe'
                rf')'
            )
        elif instance == Emulator.MuMuPlayer12:
            # MuMuManager.exe control -v 0 shutdown (with single-PID fallback if hung)
            if instance.MuMuPlayer12_id is None:
                logger.warning(f'Cannot get MuMu instance index from name {instance.name}')
                return
            self.stop_mumu12_instance(Emulator.single_to_console(exe), instance.MuMuPlayer12_id)
        elif instance == Emulator.LDPlayerFamily:
            # ldconsole.exe quit --index 0
            self.execute(f'"{Emulator.single_to_console(exe)}" quit --index {instance.LDPlayer_id}')
        elif instance == Emulator.NoxPlayerFamily:
            # Nox.exe -clone:Nox_1 -quit
            self.execute(f'"{exe}" -clone:{instance.name} -quit')
        elif instance == Emulator.BlueStacks5:
            # BlueStack has 2 processes
            # C:\Program Files\BlueStacks_nxt_cn\HD-Player.exe --instance Pie64
            # C:\Program Files\BlueStacks_nxt_cn\BstkSVC.exe -Embedding
            self.kill_process_by_regex(
                rf'('
                rf'HD-Player.exe.*"--instance" "{instance.name}"'
                rf')'
            )
        elif instance == Emulator.BlueStacks4:
            # E:\Program Files (x86)\BluestacksCN\bsconsole.exe quit --name Android
            self.execute(f'"{Emulator.single_to_console(exe)}" quit --name {instance.name}')
        elif instance == Emulator.MEmuPlayer:
            # F:\Program Files\Microvirt\MEmu\memuc.exe stop -n MEmu_0
            self.execute(f'"{Emulator.single_to_console(exe)}" stop -n {instance.name}')
        else:
            raise EmulatorUnknown(f'Cannot stop an unknown emulator instance: {instance}')

    def _emulator_function_wrapper(self, func: callable):
        """
        Args:
            func (callable): _emulator_start or _emulator_stop

        Returns:
            bool: If success
        """
        try:
            func(self.emulator_instance)
            return True
        except OSError as e:
            msg = str(e)
            # OSError: [WinError 740] 请求的操作需要提升。
            if 'WinError 740' in msg:
                logger.error('To start/stop MumuAppPlayer, ALAS needs to be run as administrator')
        except EmulatorUnknown as e:
            logger.error(e)
        except Exception as e:
            logger.exception(e)

        logger.error(f'Emulator function {func.__name__}() failed')
        return False

    def emulator_start_watch(self):
        """
        Returns:
            bool: True if startup completed
                False if timeout
        """
        logger.hr('Emulator start', level=2)
        current_window = get_focused_window()
        serial = self.emulator_instance.serial
        logger.info(f'Current window: {current_window}')

        def adb_connect():
            m = self.adb_client.connect(self.serial)
            if 'connected' in m:
                # Connected to 127.0.0.1:59865
                # Already connected to 127.0.0.1:59865
                return False
            elif '(10061)' in m:
                # cannot connect to 127.0.0.1:55555:
                # No connection could be made because the target machine actively refused it. (10061)
                return False
            else:
                return True

        @run_once
        def show_online(m):
            logger.info(f'Emulator online: {m}')

        @run_once
        def show_ping(m):
            logger.info(f'Command ping: {m}')

        @run_once
        def show_package(m):
            logger.info(f'Found azurlane packages: {m}')

        interval = Timer(0.5).start()
        timeout = Timer(180).start()
        new_window = 0
        while 1:
            interval.wait()
            interval.reset()
            if timeout.reached():
                logger.warning(f'Emulator start timeout')
                return False

            # Check emulator window showing up
            # logger.info([get_focused_window(), get_window_title(get_focused_window())])
            if current_window != 0 and new_window == 0:
                new_window = get_focused_window()
                if current_window != new_window:
                    logger.info(f'New window showing up: {new_window}, focus back')
                    set_focus_window(current_window)
                else:
                    new_window = 0

            # Check device connection
            devices = self.list_device().select(serial=serial)
            # logger.info(devices)
            if devices:
                device: AdbDeviceWithStatus = devices.first_or_none()
                if device.status == 'device':
                    # Emulator online
                    pass
                if device.status == 'offline':
                    self.adb_client.disconnect(serial)
                    adb_connect()
                    continue
            else:
                # Try to connect
                adb_connect()
                continue
            show_online(devices.first_or_none())

            # Check command availability
            try:
                pong = self.adb_shell(['echo', 'pong'])
            except Exception as e:
                logger.info(e)
                continue
            show_ping(pong)

            # Check azuelane package
            packages = self.list_known_packages(show_log=False)
            if len(packages):
                pass
            else:
                continue
            show_package(packages)

            # All check passed
            break

        if new_window != 0 and new_window != current_window:
            logger.info(f'Minimize new window: {new_window}')
            minimize_window(new_window)
        if current_window:
            logger.info(f'De-flash current window: {current_window}')
            flash_window(current_window, flash=False)
        if new_window:
            logger.info(f'Flash new window: {new_window}')
            flash_window(new_window, flash=True)
        logger.info('Emulator start completed')
        return True

    def emulator_start(self):
        logger.hr('Emulator start', level=1)
        self._in_emulator_start = True
        try:
            for _ in range(3):
                # Stop
                if not self._emulator_function_wrapper(self._emulator_stop):
                    return False
                # Start
                if self._emulator_function_wrapper(self._emulator_start):
                    if self.emulator_start_watch():
                        # Success
                        return True
                    else:
                        # Start command was sent but emulator didn't come online, stop and start again
                        continue
                else:
                    # Failed to start, stop and start again
                    if self._emulator_function_wrapper(self._emulator_stop):
                        continue
                    else:
                        return False

            logger.error('Failed to start emulator 3 times, stopped')
            return False
        finally:
            self._in_emulator_start = False

    def emulator_stop(self):
        logger.hr('Emulator stop', level=1)
        for _ in range(3):
            # Stop
            if self._emulator_function_wrapper(self._emulator_stop):
                # Success
                return True
            else:
                # Failed to stop, start and stop again
                if self._emulator_function_wrapper(self._emulator_start):
                    continue
                else:
                    return False

        logger.error('Failed to stop emulator 3 times, stopped')
        return False
    
if __name__ == '__main__':
    self = PlatformWindows('alas')
    d = self.emulator_instance
    print(d)