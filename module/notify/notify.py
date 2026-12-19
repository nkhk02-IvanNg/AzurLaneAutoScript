import os
import subprocess
import sys
import threading
import onepush.core
import yaml
from onepush import get_notifier
from onepush.core import Provider
from onepush.exceptions import OnePushException
from onepush.providers.custom import Custom
from requests import Response

from module.logger import logger

onepush.core.log = logger


def _send_windows_desktop_notification(title: str, content: str) -> bool:
    """
    Send a non-blocking Windows native desktop toast notification (with balloon fallback).
    Passes title/content via environment variables to avoid shell quoting issues.
    """
    if sys.platform != "win32":
        return False
    if os.environ.get("ALAS_DISABLE_DESKTOP_NOTIFY") == "1":
        return False

    safe_title = str(title or "ALAS 异常通知").strip()[:120]
    safe_content = str(content or "任务已停止，请检查日志").strip()[:300]

    ps_script = (
        "$ErrorActionPreference = 'Stop';"
        "$t = [System.Security.SecurityElement]::Escape($env:ALAS_NOTIFY_TITLE);"
        "$c = [System.Security.SecurityElement]::Escape($env:ALAS_NOTIFY_CONTENT);"
        "try {"
        "  [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
        "  [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null;"
        "  $xml = New-Object Windows.Data.Xml.Dom.XmlDocument;"
        "  $xml.LoadXml(\"<toast><visual><binding template='ToastText02'><text id='1'>$t</text><text id='2'>$c</text></binding></visual></toast>\");"
        "  $toast = New-Object Windows.UI.Notifications.ToastNotification $xml;"
        "  $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('AzurLaneAutoScript');"
        "  $notifier.Show($toast);"
        "} catch {"
        "  Add-Type -AssemblyName System.Windows.Forms;"
        "  Add-Type -AssemblyName System.Drawing;"
        "  $ni = New-Object System.Windows.Forms.NotifyIcon;"
        "  $ni.Icon = [System.Drawing.SystemIcons]::Warning;"
        "  $ni.Visible = $true;"
        "  $ni.ShowBalloonTip(8000, $env:ALAS_NOTIFY_TITLE, $env:ALAS_NOTIFY_CONTENT, [System.Windows.Forms.ToolTipIcon]::Warning);"
        "  Start-Sleep -Seconds 6;"
        "  $ni.Dispose();"
        "}"
    )

    def _run():
        try:
            env = os.environ.copy()
            env["ALAS_NOTIFY_TITLE"] = safe_title
            env["ALAS_NOTIFY_CONTENT"] = safe_content
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
        except Exception as exc:
            logger.warning(f"Windows desktop notify failed: {exc}")

    threading.Thread(target=_run, daemon=True).start()
    logger.info(f"Windows desktop notification dispatched: {safe_title}")
    return True


def handle_notify(_config: str, **kwargs) -> bool:
    # Always dispatch a local Windows desktop toast on crash/takeover alerts
    title = kwargs.get("title", "ALAS 通知")
    content = kwargs.get("content", "")
    desktop_sent = _send_windows_desktop_notification(title, content)

    try:
        config = {}
        for item in yaml.safe_load_all(_config):
            if isinstance(item, dict):
                config.update(item)
    except Exception:
        logger.error("Fail to load onepush config, skip sending")
        return desktop_sent
    try:
        provider_name: str = config.pop("provider", None)
        if provider_name is None:
            logger.info("No external OnePush provider specified, desktop notification only")
            return desktop_sent
        notifier: Provider = get_notifier(provider_name)
        required: list[str] = notifier.params["required"]
        config.update(kwargs)

        # pre check
        for key in required:
            if key not in config:
                logger.warning(
                    f"Notifier {notifier.name} require param '{key}' but not provided"
                )

        if isinstance(notifier, Custom):
            if "method" not in config or config["method"] == "post":
                config["datatype"] = "json"
            if not ("data" in config or isinstance(config["data"], dict)):
                config["data"] = {}
            if "title" in kwargs:
                config["data"]["title"] = kwargs["title"]
            if "content" in kwargs:
                config["data"]["content"] = kwargs["content"]

        if provider_name.lower() == "gocqhttp":
            access_token = config.get("access_token")
            if access_token:
                config["token"] = access_token

        resp = notifier.notify(**config)
        if isinstance(resp, Response):
            if not 200 <= resp.status_code < 300:
                logger.warning("Push notify failed!")
                logger.warning(f"HTTP Code:{resp.status_code}")
                return False
            else:
                if provider_name.lower() == "gocqhttp":
                    return_data: dict = resp.json()
                    if return_data["status"] == "failed":
                        logger.warning("Push notify failed!")
                        logger.warning(
                            f"Return message:{return_data['wording']}")
                        return False
    except OnePushException:
        logger.error("Push notify failed")
        return False
    except Exception as e:
        # don't show any exceptions because exceptions contain variable traceback
        logger.error(e)
        return False

    logger.info("Push notify success")
    return True
