from datetime import datetime, timedelta
from scipy import signal

from module.base.base import ModuleBase
from module.base.button import Button
from module.base.timer import Timer
from module.base.utils import *
from module.exception import GameNotRunningError, ScriptEnd
from module.handler.assets import *
from module.logger import logger
from module.os_handler.assets import CLICK_SAFE_AREA as OS_CLICK_SAFE_AREA
from module.ui_white.assets import POPUP_CANCEL_WHITE, POPUP_CONFIRM_WHITE


def info_letter_preprocess(image):
    """
    Args:
        image (np.ndarray):

    Returns:
        np.ndarray
    """
    image = image.astype(float)
    image = (image - 64) / 0.75
    image[image > 255] = 255
    image[image < 0] = 0
    image = image.astype('uint8')
    return image


class InfoHandler(ModuleBase):
    """
    Class to handle all kinds of message.
    """
    """
    Info bar
    """

    def info_bar_count(self):
        """
        Detect info bar by the blue lines on the top of it.

        Returns:
            int:
        """
        image = self.image_crop(INFO_BAR_AREA, copy=False)
        line = cv2.reduce(image, 1, cv2.REDUCE_AVG)
        line = color_similarity_2d(line, color=(107, 158, 255))[:, 0]

        parameters = {
            'height': 235,
            'prominence': 50,
            # Blue lines are in a interval of 56
            'distance': 50,
        }
        peaks, _ = signal.find_peaks(line, **parameters)
        return len(peaks)

    def wait_until_info_bar_disappear(self):
        while 1:
            self.device.screenshot()
            if not self.info_bar_count():
                break

    def handle_info_bar(self):
        if self.info_bar_count():
            self.wait_until_info_bar_disappear()
            return True
        else:
            return False

    def ensure_no_info_bar(self, timeout=0.6, skip_first_screenshot=True):
        timeout = Timer(timeout).start()
        handled = False
        while 1:
            if skip_first_screenshot:
                skip_first_screenshot = False
            else:
                self.device.screenshot()

            if self.handle_info_bar():
                handled = True

            # End
            if timeout.reached():
                break

        return handled

    """
    Popup info
    """
    _popup_offset = (3, 30)

    def handle_popup_confirm(self, name='', offset=None, interval=2):
        if offset is None:
            offset = self._popup_offset
        if self.appear(POPUP_CANCEL, offset=offset) \
                and self.appear(POPUP_CONFIRM, offset=offset, interval=interval):
            POPUP_CONFIRM.name = POPUP_CONFIRM.name + '_' + name
            self.device.click(POPUP_CONFIRM)
            POPUP_CONFIRM.name = POPUP_CONFIRM.name[:-len(name) - 1]
            return True
        if self.appear(POPUP_CONFIRM_WHITE, offset=offset, interval=interval):
            POPUP_CONFIRM_WHITE.name = POPUP_CONFIRM_WHITE.name + '_' + name
            self.device.click(POPUP_CONFIRM_WHITE)
            POPUP_CONFIRM_WHITE.name = POPUP_CONFIRM_WHITE.name[:-len(name) - 1]
            return True
        return False

    def handle_popup_cancel(self, name='', offset=None, interval=2):
        if offset is None:
            offset = self._popup_offset
        if self.appear(POPUP_CONFIRM, offset=offset) \
                and self.appear(POPUP_CANCEL, offset=offset, interval=interval):
            POPUP_CANCEL.name = POPUP_CANCEL.name + '_' + name
            self.device.click(POPUP_CANCEL)
            POPUP_CANCEL.name = POPUP_CANCEL.name[:-len(name) - 1]
            return True
        if self.appear(POPUP_CANCEL_WHITE, offset=offset, interval=interval):
            POPUP_CANCEL_WHITE.name = POPUP_CANCEL_WHITE.name + '_' + name
            self.device.click(POPUP_CANCEL_WHITE)
            POPUP_CANCEL_WHITE.name = POPUP_CANCEL_WHITE.name[:-len(name) - 1]
            return True
        return False

    def handle_popup_single(self, name='', offset=None, interval=2):
        if offset is None:
            offset = self._popup_offset
        if self.appear(GET_MISSION, offset=offset, interval=interval):
            prev_name = GET_MISSION.name
            GET_MISSION.name = POPUP_CONFIRM.name + '_' + name
            self.device.click(GET_MISSION)
            GET_MISSION.name = prev_name
            return True

        return False

    def popup_interval_clear(self):
        self.interval_clear([
            POPUP_CANCEL, POPUP_CONFIRM,
            POPUP_CANCEL_WHITE, POPUP_CONFIRM_WHITE,
        ])

    _hot_fix_check_wait = Timer(6)

    def handle_urgent_commission(self, drop=None):
        """
        Args:
            drop (DropImage):

        Returns:
            bool:
        """
        # Exclude the BuildShipRemindLayer confirm button at y offsets +27 to +30.
        appear = self.appear(GET_MISSION, offset=(-3, -30, 3, 25), interval=2)
        if appear:
            logger.info('Get urgent commission')
            if drop:
                self.handle_info_bar()
                drop.add(self.device.image)
            self.device.click(GET_MISSION)
            self._hot_fix_check_wait.reset()

        # Check game client existence after 3s to 6s
        # Hot fixes will kill AL if you clicked the confirm button
        if self._hot_fix_check_wait.reached():
            self._hot_fix_check_wait.clear()
        if self._hot_fix_check_wait.started() and 3 <= self._hot_fix_check_wait.current_time() <= 6:
            if not self.device.app_is_running():
                logger.error('Detected hot fixes from game server, game died')
                raise GameNotRunningError
            # Use template match without color match due to maintenance popup
            if self.appear(LOGIN_CHECK, offset=(30, 30)):
                logger.error('Account logged out, '
                             'probably because account kicked by server maintenance or another log in')
                # Kill game, because game patches after maintenance can only be downloaded at game startup
                self.device.app_stop()
                raise GameNotRunningError
            self._hot_fix_check_wait.clear()

        return appear

    _low_emotion_ocr_timer = Timer(2)
    _network_reconnect_ocr_timer = Timer(2)
    _item_expire_ocr_timer = Timer(2)
    _item_expired_convert_ocr_timer = Timer(2)

    def _read_popup_body_text(self, name='LOW_EMOTION_POPUP'):
        """
        OCR the text lines inside a standard game confirmation popup (x=360..920, y=260..470).
        Only invoked when both POPUP_CONFIRM and POPUP_CANCEL are visibly on screen.
        """
        from module.ocr.ocr import Ocr
        sub = self.image_crop((360, 260, 920, 470), copy=False)
        gray = cv2.cvtColor(sub, cv2.COLOR_RGB2GRAY)
        med = float(np.median(gray))
        row_diff = (np.abs(gray.astype(np.int16) - med) > 45).sum(axis=1)
        lines = []
        in_line = False
        start_y = 0
        for y, cnt in enumerate(row_diff):
            if cnt > 12 and not in_line:
                start_y = y
                in_line = True
            elif cnt <= 12 and in_line:
                if y - start_y >= 10:
                    lines.append((260 + start_y, 260 + y))
                in_line = False
        if in_line and (len(row_diff) - start_y) >= 10:
            lines.append((260 + start_y, 260 + len(row_diff)))
        if not lines:
            return ''

        letter = (230, 230, 230) if med < 128 else (80, 80, 80)
        texts = []
        for y1, y2 in lines[:3]:
            area = (360, max(260, y1 - 4), 920, min(470, y2 + 4))
            btn = Button(area=area, color=(), button=area, name=name)
            ocr = Ocr(btn, lang='cnocr', letter=letter, threshold=128, name=name)
            text = ocr.ocr(self.device.image)
            if text:
                texts.append(str(text))
        return ' '.join(texts)

    def handle_network_reconnect_popup(self, name='RECONNECT'):
        """
        Safely detect and confirm transient network disconnect/reconnect modals
        (e.g. '服务器连接失败，是否重新连接？ [111]') without blindly confirming
        other two-button popups (such as OpSi Ash popups or exit confirmations).

        Returns:
            bool: True if a reconnect popup was confirmed.
        """
        if not self._network_reconnect_ocr_timer.reached():
            return False
        if not (self.appear(POPUP_CONFIRM, offset=self._popup_offset)
                and self.appear(POPUP_CANCEL, offset=self._popup_offset)):
            return False

        self._network_reconnect_ocr_timer.reset()
        try:
            body_text = self._read_popup_body_text(name='NETWORK_RECONNECT_POPUP')
        except Exception as e:
            logger.warning(f'Network reconnect popup OCR check skipped: {e}')
            return False

        reconnect_keywords = (
            '重新连接', '连接失败', '连接中断', '网络连接', '服务器连接',
            '重新連線', '連線失敗', '連線中斷', '伺服器連線',
            'reconnect', 'connection failed', 'disconnected', 'network error',
            '再接続', '通信エラー', 'サーバーとの接続',
        )
        text_lower = body_text.lower()
        if not any(kw in text_lower for kw in reconnect_keywords):
            return False

        logger.warning(f'Network reconnect popup detected: {body_text}')
        return self.handle_popup_confirm(name, interval=0)

    def _handle_item_expiring_soon_popup(self):
        """
        Detect and close the expiring-item reminder modal ('道具即将超时' / '以下道具的有效期不足24小时')
        that can appear on login or daily reset with Cancel / Go-to-Depot buttons and a top-right red X.
        Clicking the red X dismisses the modal without navigating to the Depot.

        Returns:
            bool: True if the expiring-item popup was dismissed.
        """
        # Fast visual gate (zero OCR overhead on normal screens):
        # Match MAINTENANCE_ANNOUNCE's red [X] template in the wider modal's top-right corner
        # without mutating MAINTENANCE_ANNOUNCE's own offset state.
        MAINTENANCE_ANNOUNCE.ensure_template()
        tpl = MAINTENANCE_ANNOUNCE.image
        search_area = (945, 123, 1050, 198)
        search_img = self.image_crop(search_area, copy=False)
        if search_img.shape[0] < tpl.shape[0] or search_img.shape[1] < tpl.shape[1]:
            return False
        res = cv2.matchTemplate(search_img, tpl, cv2.TM_CCOEFF_NORMED)
        _, sim, _, max_loc = cv2.minMaxLoc(res)
        if sim < 0.85:
            return False

        # Verify modal chrome: blue header bar, grey Cancel button, blue Go-to-Depot button.
        if not color_similar(get_color(self.device.image, (550, 145, 950, 180)), (90, 122, 181), threshold=40):
            return False
        if not color_similar(get_color(self.device.image, (380, 540, 565, 582)), (189, 190, 191), threshold=35):
            return False
        if not color_similar(get_color(self.device.image, (715, 540, 900, 582)), (120, 160, 211), threshold=40):
            return False

        if not self._item_expire_ocr_timer.reached():
            return False
        self._item_expire_ocr_timer.reset()

        try:
            from module.ocr.ocr import Ocr
            texts = []
            for area, label in (
                ((240, 138, 520, 185), 'ITEM_EXPIRE_TITLE'),
                ((240, 195, 620, 232), 'ITEM_EXPIRE_SUBTITLE'),
            ):
                btn = Button(area=area, color=(), button=area, name=label)
                ocr = Ocr(btn, lang='cnocr', letter=(245, 245, 245), threshold=128, name=label)
                text = ocr.ocr(self.device.image)
                if text:
                    texts.append(str(text))
            header_text = ' '.join(texts)
        except Exception as e:
            logger.warning(f'Item expire popup OCR check skipped: {e}')
            return False

        expire_keywords = (
            '即将超时', '即将过期', '有效期',
            '即將超時', '即將過期',
            'expir', '有効期限', 'まもなく期限',
        )
        text_lower = header_text.lower()
        if not any(kw in text_lower for kw in expire_keywords):
            return False

        x1 = search_area[0] + int(max_loc[0])
        y1 = search_area[1] + int(max_loc[1])
        x2 = x1 + int(tpl.shape[1])
        y2 = y1 + int(tpl.shape[0])
        close_btn = Button(area=(x1, y1, x2, y2), color=(), button=(x1, y1, x2, y2), name='ITEM_EXPIRE_CLOSE')
        logger.warning(f'Item expire popup detected: {header_text}')
        self.device.click(close_btn)
        return True

    def _handle_item_expired_convert_popup(self):
        """
        Detect and confirm the expired-item auto-conversion modal ('超时道具已自动转化' /
        '指挥官不在的时间里，有以下道具已经过期并转换') that appears on daily/monthly reset
        with two side-by-side item panels, a yellow '>>' arrow, and a single centered blue Confirm button.

        Returns:
            bool: True if the expired-item conversion popup was confirmed.
        """
        img = self.device.image
        if img is None or img.shape[0] < 720 or img.shape[1] < 1280:
            return False

        # Fast visual gate (zero OCR overhead on normal screens):
        # 1) Centered blue Confirm button at (540, 515, 746, 567)
        btn_sub = img[515:567, 540:746]
        r, g, b = btn_sub[:, :, 0], btn_sub[:, :, 1], btn_sub[:, :, 2]
        blue_px = int(np.sum((b > 155) & (g > 105) & (g < 190) & (r < 115)))
        if blue_px < 5500:
            return False

        # 2) Yellow '>>' conversion arrow centered between left/right item panels
        arr_sub = img[325:365, 625:665]
        ar, ag, ab = arr_sub[:, :, 0], arr_sub[:, :, 1], arr_sub[:, :, 2]
        yel_px = int(np.sum((ar > 195) & (ag > 165) & (ab < 85)))
        if yel_px < 25:
            return False

        # 3) Dark scrim flanking the centered button (excludes 2-button Cancel/Confirm modals)
        #    and dark header backdrop flanking the centered title (immune to item counts inside panels).
        if max(get_color(img, (360, 520, 500, 565))) >= 155 or max(get_color(img, (780, 520, 920, 565))) >= 155:
            return False
        if max(get_color(img, (220, 145, 430, 175))) >= 140 or max(get_color(img, (850, 145, 1060, 175))) >= 140:
            return False

        if not self._item_expired_convert_ocr_timer.reached():
            return False
        self._item_expired_convert_ocr_timer.reset()

        try:
            from module.ocr.ocr import Ocr
            texts = []
            for area, label in (
                ((480, 144, 800, 178), 'ITEM_EXPIRED_CONVERT_TITLE'),
                ((400, 190, 880, 224), 'ITEM_EXPIRED_CONVERT_SUBTITLE'),
            ):
                btn = Button(area=area, color=(), button=area, name=label)
                ocr = Ocr(btn, lang='cnocr', letter=(245, 245, 245), threshold=128, name=label)
                text = ocr.ocr(img)
                if text:
                    texts.append(str(text))
            header_text = ' '.join(texts)
        except Exception as e:
            logger.warning(f'Item expired-convert popup OCR check skipped: {e}')
            return False

        convert_keywords = (
            '超时道具', '自动转化', '动转化', '已经过期', '过期并转换',
            '超時道具', '自動轉化', '已經過期',
            'expired', 'converted', '期限切れ', '自動変換',
        )
        text_lower = header_text.lower()
        if not any(kw in text_lower for kw in convert_keywords):
            return False

        confirm_btn = Button(
            area=(545, 518, 740, 564), color=(), button=(545, 518, 740, 564), name='ITEM_EXPIRED_CONVERT_CONFIRM'
        )
        logger.warning(f'Item expired-convert popup detected: {header_text}')
        self.device.click(confirm_btn)
        return True

    def handle_item_expire_popup(self):
        """
        Detect and dismiss both expiring-item modals that can appear on login or daily/monthly reset:
        1) '道具即将超时' (red X close)
        2) '超时道具已自动转化' (centered blue Confirm button)

        Returns:
            bool: True if either modal was handled.
        """
        if self._handle_item_expiring_soon_popup():
            return True
        if self._handle_item_expired_convert_popup():
            return True
        return False

    def handle_combat_low_emotion(self):
        if self.emotion.is_ignore:
            result = self.handle_popup_confirm('IGNORE_LOW_EMOTION')
            if result:
                # Avoid clicking AUTO_SEARCH_MAP_OPTION_OFF
                self.interval_reset(AUTO_SEARCH_MAP_OPTION_OFF)
            return result

        # Non-ignore (calculate) mode: detect unexpected low-emotion red-face popup,
        # click Cancel to protect affinity, calibrate morale to 0, and delay task cleanly.
        if not self._low_emotion_ocr_timer.reached():
            return False
        if not (self.appear(POPUP_CONFIRM, offset=self._popup_offset)
                and self.appear(POPUP_CANCEL, offset=self._popup_offset)):
            return False

        self._low_emotion_ocr_timer.reset()
        try:
            body_text = self._read_popup_body_text()
        except Exception as e:
            logger.warning(f'Low-emotion popup OCR check skipped: {e}')
            return False

        low_keywords = ('低心情', '心情状态', '心情低', '好感', '减半', 'morale', 'affinity', 'コンディション')
        text_lower = body_text.lower()
        if not any(kw in text_lower for kw in low_keywords):
            return False

        logger.warning(f'Unexpected low-emotion popup detected: {body_text}')
        self.handle_popup_cancel('LOW_EMOTION_STOP', interval=0)

        # Determine which fleet triggered the popup
        if any(k in text_lower for k in ('二舰队', '第二', 'fleet 2', 'fleet2')):
            target_fleets = [2]
        elif any(k in text_lower for k in ('一舰队', '第一', 'fleet 1', 'fleet1')):
            target_fleets = [1]
        else:
            target_fleets = [1]

        # Calibrate stored morale to 0 and compute recovery delay
        self.emotion.update()
        now = datetime.now()
        recovered_candidates = [now + timedelta(minutes=30)]
        for idx in target_fleets:
            fleet = self.emotion.fleets[idx - 1]
            fleet.current = 0
            try:
                rec = fleet.get_recovered(expected_reduce=self.emotion.reduce_per_battle_before_entering)
                if rec > now:
                    recovered_candidates.append(rec)
            except Exception as e:
                logger.warning(f'Unable to calculate exact recovery time for fleet {idx}: {e}')
                recovered_candidates.append(now + timedelta(minutes=60))
        self.emotion.record()
        self.emotion.show()

        delay_target = max(recovered_candidates)
        logger.warning(f'Low-emotion stop-loss triggered: calibrated fleet {target_fleets} to 0, '
                       f'delaying task until {delay_target}')
        self.config.task_delay(target=delay_target)
        raise ScriptEnd('Low emotion popup stop-loss')

    def handle_use_data_key(self):
        if not self.config.USE_DATA_KEY:
            return False

        if not self.appear(POPUP_CONFIRM, offset=self._popup_offset) \
                and not self.appear(POPUP_CANCEL, offset=self._popup_offset, interval=2):
            return False

        if self.appear(USE_DATA_KEY, offset=(20, 20)):
            # enable USE_DATA_KEY_NOTIFIED
            for _ in self.loop():
                enabled = self.image_color_count(
                    USE_DATA_KEY_NOTIFIED, color=(140, 207, 66), threshold=75, count=10)
                if enabled:
                    break
                if self.appear(USE_DATA_KEY, offset=(20, 20), interval=5):
                    self.device.click(USE_DATA_KEY_NOTIFIED)
                    continue

            self.config.USE_DATA_KEY = False  # Reset on success as task can be stopped before can be recovered

            # click confirm
            # POPUP_CONFIRM from data key page has minor differece from the standard one
            # so we just bind clicking it
            self.interval_clear(USE_DATA_KEY, interval=5)
            for _ in self.loop():
                if not self.appear(USE_DATA_KEY, offset=(20, 20)):
                    break
                if self.appear(USE_DATA_KEY, offset=(20, 20), interval=5):
                    self.device.click(POPUP_CONFIRM)
                    continue

            return True

        return False

    def handle_vote_popup(self):
        """
        Dismiss vote pop-ups.

        Returns:
            bool:
        """
        # Vote popups are removed in 2023
        # return self.appear_then_click(VOTE_CANCEL, offset=(20, 20), interval=2)
        return False

    def handle_get_skin(self):
        """
        Returns:
            bool:
        """
        return self.appear_then_click(GET_SKIN, offset=(20, 20), interval=2)

    def handle_get_items_ship(self, drop=None):
        """
        2026.06.12 added different GET_ITEMS popup when getting ship

        Args:
            drop (DropImage):

        Returns:
            bool:
        """
        if self.appear(GET_ITEMS_SHIP_1, offset=5, interval=2):
            if drop:
                drop.handle_add(self)
            self.device.click(GET_ITEMS_SHIP_1)
            return True

        return False

    """
    Guild popup info
    """

    def handle_guild_popup_confirm(self):
        if self.appear(GUILD_POPUP_CANCEL, offset=self._popup_offset) \
                and self.appear(GUILD_POPUP_CONFIRM, offset=self._popup_offset, interval=2):
            self.device.click(GUILD_POPUP_CONFIRM)
            return True

        return False

    def handle_guild_popup_cancel(self):
        if self.appear(GUILD_POPUP_CONFIRM, offset=self._popup_offset) \
                and self.appear(GUILD_POPUP_CANCEL, offset=self._popup_offset, interval=2):
            self.device.click(GUILD_POPUP_CANCEL)
            return True

        return False

    """
    Mission popup info
    """

    def handle_mission_popup_go(self):
        if self.appear(MISSION_POPUP_ACK, offset=self._popup_offset) \
                and self.appear(MISSION_POPUP_GO, offset=self._popup_offset, interval=2):
            self.device.click(MISSION_POPUP_GO)
            return True

        return False

    def handle_mission_popup_ack(self):
        if self.appear(MISSION_POPUP_GO, offset=self._popup_offset) \
                and self.appear(MISSION_POPUP_ACK, offset=self._popup_offset, interval=2):
            self.device.click(MISSION_POPUP_ACK)
            return True

        return False

    """
    Story
    """
    story_popup_timeout = Timer(10, count=20)
    map_has_clear_mode = False  # Will be override in fast_forward.py
    map_is_threat_safe = False

    _story_confirm = Timer(0.5, count=1)
    _story_option_timer = Timer(2)
    _story_option_record = 0
    _story_option_confirm = Timer(0.3, count=0)

    def _story_option_buttons(self):
        """
        Returns:
            list[Button]: List of story options, from upper to bottom. If no option found, return an empty list.
        """
        # Area to detect the options, should include at least 3 options.
        story_option_area = (730, 188, 1140, 480)
        # Background color of the left part of the option.
        story_option_color = (99, 121, 156)
        image = color_similarity_2d(self.image_crop(story_option_area, copy=False), color=story_option_color) > 225
        x_count = np.where(np.sum(image, axis=0) > 40)[0]
        if not len(x_count):
            return []
        x_min, x_max = np.min(x_count), np.max(x_count)

        parameters = {
            # Option is 300`320px x 50~52px.
            'height': 280,
            'width': 45,
            'distance': 50,
            # Chooses the relative height at which the peak width is measured as a percentage of its prominence.
            # 1.0 calculates the width of the peak at its lowest contour line,
            # while 0.5 evaluates at half the prominence height.
            # Must be at least 0.
            'rel_height': 5,
        }
        y_count = np.sum(image, axis=1)
        peaks, properties = signal.find_peaks(y_count, **parameters)
        buttons = []
        total = len(peaks)
        if not total:
            return []
        for n, bases in enumerate(zip(properties['left_bases'], properties['right_bases'])):
            area = (x_min, bases[0], x_max, bases[1])
            area = area_pad(area_offset(area, offset=story_option_area[:2]), pad=5)
            buttons.append(
                Button(area=area, color=story_option_color, button=area, name=f'STORY_OPTION_{n + 1}_OF_{total}'))

        return buttons

    def _story_option_buttons_2(self):
        """
        Returns:
            list[Button]: List of story options, from upper to bottom. If no option found, return an empty list.
        """
        # Area to detect the options, should include at least 3 options.
        story_option_area = (330, 135, 980, 555)
        story_detect_area = (330, 135, 355, 555)
        story_option_color = (247, 247, 247)

        image = color_similarity_2d(self.image_crop(story_detect_area, copy=False), color=story_option_color)
        cv2.morphologyEx(image, cv2.MORPH_CLOSE, kernel=np.ones((5, 5), dtype=np.uint8), dst=image)
        line = cv2.reduce(image, 1, cv2.REDUCE_AVG).flatten()
        line[line < 200] = 0
        line[line >= 200] = 255

        parameters = {
            # Option is 300`320px x 50~52px.
            'height': 200,
            'width': 40,
            'distance': 40,
            # Chooses the relative height at which the peak width is measured as a percentage of its prominence.
            # 1.0 calculates the width of the peak at its lowest contour line,
            # while 0.5 evaluates at half the prominence height.
            # Must be at least 0.
            # rel_height is about 240 / 48
            'rel_height': 4,
        }
        peaks, properties = signal.find_peaks(line, **parameters)
        buttons = []
        total = len(peaks)
        if not total:
            return []
        for n, bases in enumerate(zip(properties['left_bases'], properties['right_bases'])):
            area = (
                story_option_area[0], story_option_area[1] + bases[0],
                story_option_area[2], story_option_area[1] + bases[1],
            )
            area = area_pad(area, pad=5)
            buttons.append(
                Button(area=area, color=story_option_color, button=area, name=f'STORY_OPTION_{n + 1}_OF_{total}'))

        return buttons

    def _is_story_black(self):
        color = get_color(self.device.image, area=STORY_LETTER_BLACK.area)
        # Story with dark background and a few rows of letters
        # STORY_LETTER_BLACK.color is (16, 20, 16)
        if color_similar(color, STORY_LETTER_BLACK.color, threshold=10):
            return True
        # Story with black and a few rows of letters
        if color_similar(color, (0, 0, 0), threshold=10):
            return True

        return False

    def _continuous_story_skip(self):
        """
        Check if the last two clicks were both STORY_SKIP.

        Consecutive STORY_SKIP clicks mean the story did not disappear after
        being skipped once, which usually happens when several stories are
        played one after another.

        Returns:
            bool:
        """
        history = tuple(self.device.click_record)
        name = str(STORY_SKIP)
        if len(history) < 2:
            return False
        return history[-1] == name and history[-2] == name

    def _handle_story_variant_click(self, cause=None):
        """
        If clicking too many STORY_SKIP but story did not get skipped, click STORY_SKIP_CENTER instead
        which is usually because a mandatory story that cannot be skipped
        """
        if self._continuous_story_skip():
            if cause is not None:
                logger.info(f'Story variant click {cause} -> {STORY_SKIP_CENTER}')
            else:
                logger.info(f'Story variant click -> {STORY_SKIP_CENTER}')
            self.device.click(STORY_SKIP_CENTER)
            return True
        return False

    _story_multi_clear_count = 0
    _story_multi_clear_timer = Timer(60)

    def story_skip(self, drop=None):
        """
        2023.09.14 Story options changed with big white options in the middle,
            Check STORY_SKIP_3 but click the original STORY_SKIP.
        """
        if self.story_popup_timeout.started() and not self.story_popup_timeout.reached():
            if self.handle_popup_confirm('STORY_SKIP'):
                self.story_popup_timeout = Timer(10)
                self.interval_reset(STORY_SKIP_3)
                self.interval_reset(STORY_LETTERS_ONLY)
                return True
        if self._is_story_black():
            if self.appear_then_click(STORY_LETTERS_ONLY, offset=(20, 20), interval=2):
                self.story_popup_timeout.reset()
                return True
        if self._story_option_timer.reached() and self.appear(STORY_SKIP_3, offset=(20, 20), interval=0):
            options = self._story_option_buttons_2()
            options_count = len(options)
            logger.attr('Story_options', options_count)
            if not options_count:
                self._story_option_record = 0
                self._story_option_confirm.reset()
            elif options_count == self._story_option_record:
                if self._story_option_confirm.reached():
                    try:
                        select = options[self.config.STORY_OPTION]
                    except IndexError:
                        select = options[0]
                    # OpSi scanning devices can spawn 6-15 sequential TB "了解" prompts
                    # alternating CLICK_SAFE_AREA and STORY_OPTION_1_OF_1; allow bounded clearing
                    # so legitimate chains don't trip the 6x2 anti-loop threshold.
                    if not self.config.STORY_ALLOW_SKIP and options_count == 1:
                        rec = list(getattr(self.device, 'click_record', []))
                        if rec.count(str(select)) >= 4 and rec.count(str(OS_CLICK_SAFE_AREA)) >= 4:
                            if self._story_multi_clear_timer.reached():
                                self._story_multi_clear_count = 0
                                self._story_multi_clear_timer.reset()
                            if self._story_multi_clear_count < 2:
                                self._story_multi_clear_count += 1
                                self.device.click_record_remove(select)
                                self.device.click_record_remove(OS_CLICK_SAFE_AREA)
                                logger.info(f'OpSi sequential TB dialog guard: cleared click_record '
                                            f'({self._story_multi_clear_count}/2)')
                    self.device.click(select)
                    self._story_option_timer.reset()
                    self.story_popup_timeout.reset()
                    self.interval_reset(STORY_SKIP_3)
                    self.interval_reset(STORY_LETTERS_ONLY)
                    self._story_option_record = 0
                    self._story_option_confirm.reset()
                    return True
            else:
                self._story_option_record = options_count
                self._story_option_confirm.reset()
        if self.appear(STORY_SKIP_3, offset=(20, 20), interval=2):
            # Confirm it's story
            # When story play speed is Very Fast, Alas clicked story skip but story disappeared
            # This click will interrupt auto search
            self.interval_reset([STORY_SKIP_3])
            if self._story_confirm.reached():
                if drop:
                    drop.handle_add(self, before=2)
                if self.config.STORY_ALLOW_SKIP:
                    if self._handle_story_variant_click(cause=STORY_SKIP_3):
                        pass
                    else:
                        logger.info(f'{STORY_SKIP_3} -> {STORY_SKIP}')
                        self.device.click(STORY_SKIP)
                else:
                    if self._handle_story_variant_click(cause=STORY_SKIP_3):
                        pass
                    else:
                        logger.info(f'{STORY_SKIP_3} -> {OS_CLICK_SAFE_AREA}')
                        self.device.click(OS_CLICK_SAFE_AREA)
                self._story_confirm.reset()
                self.story_popup_timeout.reset()
                return True
            else:
                self.interval_clear(STORY_SKIP_3)
        else:
            self._story_confirm.reset()
        if self.appear_then_click(STORY_CLOSE, offset=(10, 10), interval=2):
            self.story_popup_timeout.reset()
            return True

        return False

    def story_skip_interval_clear(self):
        self.interval_clear(STORY_SKIP_3)
        self.interval_clear(STORY_LETTERS_ONLY)

    def handle_story_skip(self, drop=None):
        # Rerun events in clear mode but still have stories.
        # No stories in clear mode
        # but B3/D3 still have stories til threat safe
        # No more stories at threat safe
        if self.map_is_threat_safe and self.config.Campaign_Event != 'event_20201012_cn':
            return False

        return self.story_skip(drop=drop)

    def ensure_no_story(self, skip_first_screenshot=True):
        logger.info('Ensure no story')
        story_timer = Timer(3, count=6).start()
        while 1:
            if skip_first_screenshot:
                skip_first_screenshot = False
            else:
                self.device.screenshot()

            if self.story_skip():
                story_timer.reset()

            if story_timer.reached():
                break

    def handle_map_after_combat_story(self):
        if not self.config.MAP_HAS_MAP_STORY:
            return False

        self.ensure_no_story()

    """
    Game tips
    """

    def handle_game_tips(self):
        """
        Returns:
            bool: If handled
        """
        if self.appear(GAME_TIPS, offset=(20, 20), interval=2) and self.image_color_count(
                GAME_TIPS.button, color=(40, 40, 40), threshold=15, count=50):
            self.device.click(GAME_TIPS)
            return True
        if self.appear(GAME_TIPS3, offset=(20, 20), interval=2) and self.image_color_count(
                GAME_TIPS3.button, color=(40, 40, 40), threshold=15, count=50):
            self.device.click(GAME_TIPS)
            return True
        if self.appear(GAME_TIPS4, offset=(20, 20), interval=2) and self.image_color_count(
                GAME_TIPS4.button, color=(40, 40, 40), threshold=15, count=50):
            self.device.click(GAME_TIPS)
            return True

        return False

    """
    Manjuu loading
    """

    def manjuu_count(self):
        """
        detect manjuu count by template matching
        Returns:
            int: Number of manjuu
        """
        image = self.image_crop(MANJUU_AREA, copy=False)
        # Default 0.85 will not work for manjuu, because the face will be stretched
        # and shrinked, so the template will not match.
        # Use 0.8 to match the deformed face.
        buttons = TEMPLATE_MANJUU.match_multi(image, similarity=0.8, name='INFO_MANJUU')
        return len(buttons)

    def wait_until_manjuu_disappear(self):
        """
        Wait until manjuu loading disappear.
        """
        # Abuse of notation. Template do not have readable name, so add string here.
        self.device.stuck_record_add('TEMPLATE_MANJUU')
        timer = Timer(1.5, count=3).start()
        while 1:
            self.device.screenshot()
            if self.manjuu_count():
                timer.reset()
            else:
                if timer.reached():
                    logger.info(f'Manjuu disappeared')
                    break
    
    def handle_manjuu(self):
        """
        Handle manjuu loading.
        Returns:
            bool: If handled
        """
        count = self.manjuu_count()
        if count > 2:
            logger.info(f'Manjuu count: {count}, waiting for manjuu to disappear')
            self.wait_until_manjuu_disappear()
            return True
        else:
            return False
