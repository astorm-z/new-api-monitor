from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from .analyzer import top_error_codes
from .config import AlertConfig, SiteConfig
from .database import Database
from .notifier import Notifier


@dataclass(frozen=True)
class ChannelIdentity:
    site_id: str
    site_name: str
    channel_id: int
    channel_name: str


class AlertManager:
    def __init__(
        self,
        db: Database,
        config: AlertConfig,
        notifier: Notifier,
        slot_interval_seconds: int,
    ):
        self.db = db
        self.config = config
        self.notifier = notifier
        self.slot_interval_seconds = slot_interval_seconds

    def _should_notify(self, existing: dict[str, Any] | None, now: int) -> bool:
        if not existing:
            return True
        last_notified = int(existing.get("last_notified_at") or 0)
        return now - last_notified >= self.config.cooldown_minutes * 60

    def _notify(
        self,
        *,
        title: str,
        message: str,
        level: str,
        site_id: str,
        site_name: str,
        channel_id: int | None,
        channel_name: str,
        metrics: dict[str, Any],
        now: int,
    ) -> int:
        context = {
            "title": title,
            "content": message,
            "level": level,
            "site_id": site_id,
            "site_name": site_name,
            "channel_id": channel_id or "",
            "channel_name": channel_name,
            "error_rate": f"{float(metrics.get('error_rate', 0)) * 100:.2f}%",
            "error_count": metrics.get("error_count", ""),
            "total": metrics.get("total", ""),
            "window_minutes": metrics.get("window_minutes", ""),
            "top_errors": metrics.get("top_errors_text", ""),
            "started_at": metrics.get("started_at", ""),
        }
        ok, _ = self.notifier.send(context)
        return now if ok else 0

    def evaluate_channel(self, identity: ChannelIdentity, now: int | None = None) -> None:
        now = now or int(time.time())
        end_slot = (now // self.slot_interval_seconds) * self.slot_interval_seconds
        start_time = end_slot - self.config.window_minutes * 60 + self.slot_interval_seconds
        metrics = self.db.aggregate_channel_window(
            identity.site_id, identity.channel_id, start_time, end_slot
        )

        top_errors = top_error_codes(metrics["error_codes"])
        metrics_payload = {
            "total": metrics["total"],
            "success": metrics["success"],
            "error_count": metrics["errors"],
            "error_rate": metrics["error_rate"],
            "avg_response_time": metrics["avg_response_time"],
            "response_time_count": metrics["response_time_count"],
            "window_minutes": self.config.window_minutes,
            "top_errors": top_errors,
            "top_errors_text": ", ".join(f"{code}:{count}" for code, count in top_errors),
            "start_time": start_time,
            "end_time": end_slot,
        }

        alert_key = f"channel_error:{identity.site_id}:{identity.channel_id}"
        existing = self.db.get_alert(alert_key)
        has_samples = metrics["total"] >= self.config.min_requests
        abnormal = has_samples and (
            metrics["error_rate"] >= self.config.error_rate_threshold
            or metrics["errors"] >= self.config.error_count_threshold
        )

        if abnormal:
            title = f"NewAPI 渠道异常: {identity.site_name} / {identity.channel_name}"
            message = (
                f"{identity.site_name} 的渠道 {identity.channel_name}({identity.channel_id}) "
                f"最近 {self.config.window_minutes} 分钟请求 {metrics['total']} 次，"
                f"错误 {metrics['errors']} 次，错误率 {metrics['error_rate'] * 100:.2f}%"
            )
            if top_errors:
                message += "，主要错误码：" + "、".join(f"{code}({count})" for code, count in top_errors)

            first_triggered_at = (
                int(existing["first_triggered_at"])
                if existing and existing.get("status") == "active"
                else now
            )
            last_notified_at = int(existing.get("last_notified_at") or 0) if existing else 0
            if self._should_notify(existing, now):
                sent_at = self._notify(
                    title=title,
                    message=message,
                    level="critical",
                    site_id=identity.site_id,
                    site_name=identity.site_name,
                    channel_id=identity.channel_id,
                    channel_name=identity.channel_name,
                    metrics={**metrics_payload, "started_at": first_triggered_at},
                    now=now,
                )
                if sent_at:
                    last_notified_at = sent_at

            self.db.upsert_alert(
                alert_key=alert_key,
                alert_type="channel_error",
                site_id=identity.site_id,
                channel_id=identity.channel_id,
                level="critical",
                status="active",
                title=title,
                message=message,
                metrics=metrics_payload,
                first_triggered_at=first_triggered_at,
                last_triggered_at=now,
                last_notified_at=last_notified_at,
                recovered_at=0,
                updated_at=now,
            )
            return

        if existing and existing.get("status") == "active":
            last_triggered_at = int(existing.get("last_triggered_at") or now)
            can_recover = has_samples and (
                now - last_triggered_at >= self.config.recovery_window_minutes * 60
            )
            if can_recover:
                title = f"NewAPI 渠道恢复: {identity.site_name} / {identity.channel_name}"
                message = (
                    f"{identity.site_name} 的渠道 {identity.channel_name}({identity.channel_id}) "
                    f"最近 {self.config.window_minutes} 分钟已恢复，"
                    f"请求 {metrics['total']} 次，错误 {metrics['errors']} 次，"
                    f"错误率 {metrics['error_rate'] * 100:.2f}%"
                )
                sent_at = self._notify(
                    title=title,
                    message=message,
                    level="recovery",
                    site_id=identity.site_id,
                    site_name=identity.site_name,
                    channel_id=identity.channel_id,
                    channel_name=identity.channel_name,
                    metrics={**metrics_payload, "started_at": existing.get("first_triggered_at", "")},
                    now=now,
                )
                self.db.upsert_alert(
                    alert_key=alert_key,
                    alert_type="channel_error",
                    site_id=identity.site_id,
                    channel_id=identity.channel_id,
                    level="recovery",
                    status="recovered",
                    title=title,
                    message=message,
                    metrics=metrics_payload,
                    first_triggered_at=int(existing["first_triggered_at"]),
                    last_triggered_at=last_triggered_at,
                    last_notified_at=sent_at or int(existing.get("last_notified_at") or 0),
                    recovered_at=now,
                    updated_at=now,
                )

    def evaluate_site_fetch(
        self,
        site: SiteConfig,
        consecutive_failures: int,
        message: str,
        now: int | None = None,
    ) -> None:
        now = now or int(time.time())
        alert_key = f"site_fetch:{site.id}"
        existing = self.db.get_alert(alert_key)
        abnormal = consecutive_failures >= self.config.site_fetch_failures_to_alert
        metrics = {
            "consecutive_failures": consecutive_failures,
            "threshold": self.config.site_fetch_failures_to_alert,
            "message": message,
        }

        if abnormal:
            title = f"NewAPI 站点抓取失败: {site.name}"
            body = f"{site.name} 连续 {consecutive_failures} 次抓取失败：{message}"
            first_triggered_at = (
                int(existing["first_triggered_at"])
                if existing and existing.get("status") == "active"
                else now
            )
            last_notified_at = int(existing.get("last_notified_at") or 0) if existing else 0
            if self._should_notify(existing, now):
                sent_at = self._notify(
                    title=title,
                    message=body,
                    level="critical",
                    site_id=site.id,
                    site_name=site.name,
                    channel_id=None,
                    channel_name="",
                    metrics=metrics,
                    now=now,
                )
                if sent_at:
                    last_notified_at = sent_at

            self.db.upsert_alert(
                alert_key=alert_key,
                alert_type="site_fetch",
                site_id=site.id,
                channel_id=None,
                level="critical",
                status="active",
                title=title,
                message=body,
                metrics=metrics,
                first_triggered_at=first_triggered_at,
                last_triggered_at=now,
                last_notified_at=last_notified_at,
                recovered_at=0,
                updated_at=now,
            )
            return

        if existing and existing.get("status") == "active":
            title = f"NewAPI 站点抓取恢复: {site.name}"
            body = f"{site.name} 抓取已恢复。"
            sent_at = self._notify(
                title=title,
                message=body,
                level="recovery",
                site_id=site.id,
                site_name=site.name,
                channel_id=None,
                channel_name="",
                metrics=metrics,
                now=now,
            )
            self.db.upsert_alert(
                alert_key=alert_key,
                alert_type="site_fetch",
                site_id=site.id,
                channel_id=None,
                level="recovery",
                status="recovered",
                title=title,
                message=body,
                metrics=metrics,
                first_triggered_at=int(existing["first_triggered_at"]),
                last_triggered_at=int(existing["last_triggered_at"]),
                last_notified_at=sent_at or int(existing.get("last_notified_at") or 0),
                recovered_at=now,
                updated_at=now,
            )
