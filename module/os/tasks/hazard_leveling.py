from module.logger import logger
from module.os.map import OSMap


class OpsiHazard1Leveling(OSMap):
    def _handoff_to_ap_consumers(self, reason: str):
        """
        Hand off from CL1 leveling to tasks that convert overflow AP back into yellow coins
        (or refill yellow coins when below the configured preserve floor).
        """
        logger.info(f'CL1 handoff triggered (reason={reason}), scheduling AP consumer tasks')
        with self.config.multi_set():
            self.config.task_delay(server_update=True)
            if not self.is_in_opsi_explore():
                cd = self.nearest_task_cooling_down
                if cd is None:
                    for task in ['OpsiAbyssal', 'OpsiStronghold', 'OpsiObscure']:
                        if self.config.is_task_enabled(task):
                            self.config.task_call(task)
                if self.config.is_task_enabled('OpsiMeowfficerFarming'):
                    self.config.task_call('OpsiMeowfficerFarming')
        self.config.task_stop()

    def _has_enabled_ap_consumer(self) -> bool:
        return any(
            self.config.is_task_enabled(task)
            for task in ['OpsiMeowfficerFarming', 'OpsiAbyssal', 'OpsiStronghold', 'OpsiObscure']
        )

    def os_hazard1_leveling(self):
        logger.hr('OS hazard 1 leveling', level=1)
        permanent = self.is_cl1_permanent
        if permanent:
            logger.info(
                'Infinite CL1 dual-loop mode enabled: '
                f'yellow_coins_preserve={self.cl1_yellow_coins_preserve}, '
                f'ap_overflow={self.cl1_ap_overflow}, '
                f'akashi_filter={self.config.OpsiGeneral_AkashiShopFilter}'
            )
            self.config.override(
                OpsiGeneral_DoRandomMapEvent=True,
            )
        else:
            # Without these enabled, CL1 gains 0 profits
            self.config.override(
                OpsiGeneral_DoRandomMapEvent=True,
                OpsiGeneral_AkashiShopFilter='ActionPoint',
            )
            if not self.config.is_task_enabled('OpsiMeowfficerFarming'):
                self.config.cross_set(keys='OpsiMeowfficerFarming.Scheduler.Enable', value=True)
        while True:
            # Limited action point preserve of hazard 1 to 200 (0 in dual-loop permanent mode)
            self.config.OS_ACTION_POINT_PRESERVE = 0 if permanent else 200
            if not permanent and self.config.is_task_enabled('OpsiAshBeacon') \
                    and not self._ash_fully_collected \
                    and self.config.cross_get("OpsiAshBeacon.OpsiAshBeacon.EnsureFullyCollected", True):
                logger.info('Ash beacon not fully collected, ignore action point limit temporarily')
                self.config.OS_ACTION_POINT_PRESERVE = 0
            logger.attr('OS_ACTION_POINT_PRESERVE', self.config.OS_ACTION_POINT_PRESERVE)

            coins_preserve = self.cl1_yellow_coins_preserve
            if coins_preserve > 0 and self.get_yellow_coins() < coins_preserve:
                logger.info(f'Reach the limit of yellow coins, preserve={coins_preserve}')
                self._handoff_to_ap_consumers('yellow_coins')

            self.get_current_zone()

            # Preset action point to 70 (allow continuing down to 5 AP in dual-loop mode)
            # When running CL1 oil is for running CL1, not meowfficer farming
            keep_current_ap = True
            if self.config.OpsiGeneral_BuyActionPointLimit > 0:
                keep_current_ap = False
            self.action_point_set(
                cost=70,
                min_cost=(5 if permanent else None),
                keep_current_ap=keep_current_ap,
                check_rest_ap=True,
            )
            ap_overflow = self.cl1_ap_overflow
            if ap_overflow > 0 and self._action_point_total >= ap_overflow:
                if not permanent or self._has_enabled_ap_consumer():
                    logger.info(f'Total AP reached overflow cap ({self._action_point_total} >= {ap_overflow})')
                    self._handoff_to_ap_consumers('ap_overflow')
                else:
                    logger.info(
                        f'Total AP reached overflow cap ({self._action_point_total} >= {ap_overflow}), '
                        'but no AP consumer task is enabled; continuing CL1'
                    )

            if self.config.OpsiHazard1Leveling_TargetZone != 0:
                zone = self.config.OpsiHazard1Leveling_TargetZone
            else:
                zone = 22
            logger.hr(f'OS hazard 1 leveling, zone_id={zone}', level=1)
            if self.zone.zone_id != zone or not self.is_zone_name_hidden:
                self.globe_goto(self.name_to_zone(zone), types='SAFE', refresh=True)
            self.fleet_set(self.config.OpsiFleet_Fleet)
            self.run_strategic_search()

            self.handle_after_auto_search()
            self.config.check_task_switch()
