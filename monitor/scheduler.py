from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler

from .config import AppConfig
from .service import MonitorService

logger = logging.getLogger(__name__)


class MonitorScheduler:
    def __init__(self, config: AppConfig, service: MonitorService):
        self.config = config
        self.service = service
        self.scheduler = BackgroundScheduler()

    def start(self) -> None:
        self.scheduler.add_job(
            self.service.run_once,
            "interval",
            minutes=self.config.scheduler.fetch_interval_minutes,
            id="monitor_sync",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        self.scheduler.start()
        logger.info(
            "定时任务已启动，每 %s 分钟执行一次",
            self.config.scheduler.fetch_interval_minutes,
        )

    def stop(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown()
            logger.info("定时任务已停止")
