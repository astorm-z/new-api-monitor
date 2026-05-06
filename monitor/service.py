from __future__ import annotations

import logging
import time
from typing import Any

from .alerts import AlertManager, ChannelIdentity
from .analyzer import analyze_logs
from .config import AppConfig, SiteConfig
from .database import Database
from .newapi import NewApiClient, NewApiError

logger = logging.getLogger(__name__)


class MonitorService:
    def __init__(self, config: AppConfig, db: Database, alerts: AlertManager):
        self.config = config
        self.db = db
        self.alerts = alerts
        self.slot_interval_seconds = config.scheduler.slot_interval_minutes * 60

    def init_sites(self) -> None:
        now = int(time.time())
        for site in self.config.sites:
            self.db.upsert_site(site.id, site.name, site.base_url, now)
            if site.channels.mode == "explicit":
                for channel_id in site.channels.ids:
                    self.db.upsert_channel(
                        site.id,
                        channel_id,
                        f"Channel {channel_id}",
                        "",
                        "explicit",
                        now,
                    )

    def resolve_channels(self, site: SiteConfig, client: NewApiClient) -> list[dict[str, Any]]:
        selection = site.channels
        if selection.mode == "enabled":
            channels = client.fetch_enabled_channels()
            excluded = set(selection.exclude_ids)
            return [channel for channel in channels if int(channel["id"]) not in excluded]

        channels = []
        for channel_id in selection.ids:
            channels.append(client.fetch_channel_detail(channel_id))
        return channels

    def get_log_fetch_window(
        self, site_id: str, channel_id: int, end_timestamp: int
    ) -> tuple[int, str]:
        display_seconds = self.config.scheduler.display_hours * 3600
        lookback_seconds = self.config.scheduler.log_lookback_minutes * 60
        alert_seconds = self.config.alert.window_minutes * 60
        history_start = end_timestamp - max(display_seconds, lookback_seconds, alert_seconds)
        regular_start = end_timestamp - lookback_seconds

        if not self.db.has_successful_fetch_run(site_id, channel_id, "logs_history"):
            return history_start, "logs_history"

        latest_slot = self.db.get_latest_status_slot(site_id, channel_id)
        if latest_slot is None:
            return history_start, "logs_history"

        # Re-read the latest known slot so partially-filled recent slots are corrected.
        return max(history_start, min(regular_start, latest_slot)), "logs"

    def sync_site(self, site: SiteConfig, now: int | None = None) -> None:
        now = now or int(time.time())
        started_at = now
        client = NewApiClient(site)
        self.db.upsert_site(site.id, site.name, site.base_url, now)

        try:
            channels = self.resolve_channels(site, client)
            self.db.replace_site_channels(site.id, channels, now)
            self.db.record_fetch_run(
                site.id,
                None,
                "channels",
                True,
                f"{len(channels)} channels",
                started_at,
                int(time.time()),
            )
        except Exception as exc:
            message = str(exc)
            finished_at = int(time.time())
            failures = self.db.mark_site_sync(site.id, finished_at, False, message)
            self.db.record_fetch_run(
                site.id, None, "channels", False, message, started_at, finished_at
            )
            self.alerts.evaluate_site_fetch(site, failures, message, finished_at)
            logger.exception("站点渠道同步失败: %s", site.id)
            return

        channel_errors: list[str] = []
        end_timestamp = int(time.time())

        for channel in channels:
            channel_id = int(channel["id"])
            start_timestamp, fetch_target = self.get_log_fetch_window(
                site.id, channel_id, end_timestamp
            )
            fetch_started_at = int(time.time())
            try:
                logs = client.fetch_all_logs(channel_id, start_timestamp, end_timestamp)
                stats = analyze_logs(logs, self.slot_interval_seconds)
                record_time = int(time.time())
                for slot, data in stats.items():
                    self.db.upsert_status_record(
                        site_id=site.id,
                        channel_id=channel_id,
                        time_slot=slot,
                        total_requests=int(data["total"]),
                        success_requests=int(data["success"]),
                        error_requests=int(data["errors"]),
                        error_codes=data["error_codes"],
                        avg_response_time=data["avg_response_time"],
                        response_time_count=int(data["response_time_count"]),
                        created_at=record_time,
                    )
                self.db.record_fetch_run(
                    site.id,
                    channel_id,
                    fetch_target,
                    True,
                    f"{len(logs)} logs",
                    fetch_started_at,
                    int(time.time()),
                )
            except NewApiError as exc:
                message = str(exc)
                channel_errors.append(f"channel {channel_id}: {message}")
                self.db.record_fetch_run(
                    site.id,
                    channel_id,
                    fetch_target,
                    False,
                    message,
                    fetch_started_at,
                    int(time.time()),
                )
                logger.warning("渠道日志同步失败: site=%s channel=%s error=%s", site.id, channel_id, message)
                continue

            identity = ChannelIdentity(
                site_id=site.id,
                site_name=site.name,
                channel_id=channel_id,
                channel_name=str(channel.get("name") or f"Channel {channel_id}"),
            )
            self.alerts.evaluate_channel(identity, int(time.time()))

        finished_at = int(time.time())
        if channel_errors and len(channel_errors) == len(channels):
            message = "; ".join(channel_errors[:3])
            failures = self.db.mark_site_sync(site.id, finished_at, False, message)
            self.alerts.evaluate_site_fetch(site, failures, message, finished_at)
        else:
            failures = self.db.mark_site_sync(site.id, finished_at, True, "")
            self.alerts.evaluate_site_fetch(site, failures, "", finished_at)

    def run_once(self) -> None:
        self.init_sites()
        for site in self.config.sites:
            self.sync_site(site)

        now = int(time.time())
        before = now - self.config.storage.retention_days * 24 * 3600
        self.db.cleanup_old_data(before)
