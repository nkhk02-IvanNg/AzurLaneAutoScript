from module.config.utils import get_os_reset_remain
from module.logger import logger
from module.os.config import OSConfig
from module.os.map_operation import OSMapOperation
from module.os.operation_siren import OperationSiren
from module.os_handler.action_point import ActionPointLimit


class OSCampaignRun(OSMapOperation):
    def load_campaign(self, cls=OperationSiren):
        config = self.config.merge(OSConfig())
        campaign = cls(config=config, device=self.device)
        campaign.os_init()
        return campaign

    def opsi_explore(self):
        try:
            campaign = self.load_campaign()
            campaign.os_explore()
        except ActionPointLimit:
            self.config.opsi_task_delay(ap_limit=True)

    def opsi_shop(self):
        try:
            campaign = self.load_campaign()
            campaign.os_shop()
        except ActionPointLimit:
            self.config.opsi_task_delay(ap_limit=True)

    def opsi_voucher(self):
        try:
            campaign = self.load_campaign()
            campaign.os_voucher()
        except ActionPointLimit:
            self.config.opsi_task_delay(ap_limit=True)

    def opsi_daily(self):
        try:
            campaign = self.load_campaign()
            campaign.os_daily()
        except ActionPointLimit:
            self.config.opsi_task_delay(ap_limit=True)

    def _should_call_cl1(self, campaign=None):
        if not self.config.is_task_enabled('OpsiHazard1Leveling'):
            return False
        checker = campaign if campaign is not None else self
        if checker.is_cl1_permanent:
            coins_preserve = checker.cl1_yellow_coins_preserve
            if coins_preserve <= 0:
                return True
            return checker.get_yellow_coins() >= coins_preserve
        return checker.get_yellow_coins() > checker.yellow_coins_preserve

    def opsi_meowfficer_farming(self):
        campaign = None
        try:
            campaign = self.load_campaign()
            campaign.os_meowfficer_farming()
        except ActionPointLimit:
            if get_os_reset_remain() > 0:
                self.config.task_delay(server_update=True)
                self.config.task_call('Reward')
                if self._should_call_cl1(campaign):
                    self.config.task_call('OpsiHazard1Leveling')
            else:
                logger.info('Just less than 1 day to OpSi reset, delay 2.5 hours')
                self.config.task_delay(minute=150, server_update=True)

    def opsi_hazard1_leveling(self):
        campaign = None
        try:
            campaign = self.load_campaign()
            campaign.os_hazard1_leveling()
        except ActionPointLimit:
            checker = campaign if campaign is not None else self
            if checker.is_cl1_permanent:
                logger.info('Infinite CL1 depleted AP below 5; delay 120 min for natural recovery')
                self.config.task_delay(minute=120, server_update=True)
            else:
                self.config.task_delay(server_update=True)

    def opsi_obscure(self):
        campaign = None
        try:
            campaign = self.load_campaign()
            campaign.os_obscure()
        except ActionPointLimit:
            self.config.opsi_task_delay(ap_limit=True)
            if self._should_call_cl1(campaign):
                self.config.task_call('OpsiHazard1Leveling')

    def opsi_month_boss(self):
        try:
            campaign = self.load_campaign()
            campaign.clear_month_boss()
        except ActionPointLimit:
            self.config.opsi_task_delay(ap_limit=True)

    def opsi_abyssal(self):
        campaign = None
        try:
            campaign = self.load_campaign()
            campaign.os_abyssal()
        except ActionPointLimit:
            self.config.opsi_task_delay(ap_limit=True)
            if self._should_call_cl1(campaign):
                self.config.task_call('OpsiHazard1Leveling')

    def opsi_archive(self):
        try:
            campaign = self.load_campaign()
            campaign.os_archive()
        except ActionPointLimit:
            self.config.opsi_task_delay(ap_limit=True)

    def opsi_stronghold(self):
        campaign = None
        try:
            campaign = self.load_campaign()
            campaign.os_stronghold()
        except ActionPointLimit:
            self.config.opsi_task_delay(ap_limit=True)
            if self._should_call_cl1(campaign):
                self.config.task_call('OpsiHazard1Leveling')

    def opsi_cross_month(self):
        campaign = self.load_campaign()
        try:
            campaign.os_cross_month()
        except ActionPointLimit:
            campaign.os_cross_month_end()
