from __future__ import annotations

import logging
from string import Formatter
from typing import Any

import requests

from .config import NotifyChannelConfig, NotifyConfig

logger = logging.getLogger(__name__)


DEFAULT_PARAMS = {
    "title": "{title}",
    "content": "{content}",
    "level": "{level}",
    "site": "{site_name}",
    "channel": "{channel_name}",
    "channel_id": "{channel_id}",
}

DEFAULT_PUSH_SERVER_JSON = {
    "target": "{target}",
    "type": "TEXT_CARD",
    "title": "{title}",
    "content": "{content}",
    "url": "{url}",
}


class SafeMapping(dict):
    def __missing__(self, key: str) -> str:
        return ""


class SafeFormatter(Formatter):
    def get_value(self, key: Any, args: Any, kwargs: Any) -> Any:
        if isinstance(key, str):
            return kwargs.get(key, "")
        return Formatter.get_value(self, key, args, kwargs)


class Notifier:
    def __init__(self, config: NotifyConfig):
        self.config = config
        self.formatter = SafeFormatter()

    def enabled(self) -> bool:
        return self.config.enabled and bool(self._channels())

    def _channels(self) -> tuple[NotifyChannelConfig, ...]:
        if self.config.channels:
            return self.config.channels
        if self.config.url:
            return (
                NotifyChannelConfig(
                    name="default",
                    type="get",
                    enabled=True,
                    url=self.config.url,
                    timeout_seconds=self.config.timeout_seconds,
                    params=self.config.params,
                ),
            )
        return ()

    def render_value(self, value: Any, context: dict[str, Any]) -> Any:
        if isinstance(value, str):
            safe_context = SafeMapping(
                {key: "" if item is None else item for key, item in context.items()}
            )
            return self.formatter.format(value, **safe_context)
        if isinstance(value, dict):
            return {
                str(key): self.render_value(item, context)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [self.render_value(item, context) for item in value]
        return value

    def build_params(
        self,
        context: dict[str, Any],
        channel: NotifyChannelConfig | None = None,
    ) -> dict[str, str]:
        templates = (channel.params if channel else self.config.params) or DEFAULT_PARAMS
        result: dict[str, str] = {}
        for key, template in templates.items():
            result[key] = str(self.render_value(str(template), context))
        return result

    def build_headers(
        self, context: dict[str, Any], channel: NotifyChannelConfig
    ) -> dict[str, str]:
        headers = {
            str(key): str(self.render_value(value, context))
            for key, value in channel.headers.items()
        }
        if channel.type == "push_server":
            headers.setdefault("Content-Type", "application/json")
            if channel.api_key:
                headers.setdefault("X-API-Key", channel.api_key)
        return headers

    def build_json_body(
        self, context: dict[str, Any], channel: NotifyChannelConfig
    ) -> dict[str, Any]:
        templates = channel.json_body or DEFAULT_PUSH_SERVER_JSON
        return {
            str(key): self.render_value(value, context)
            for key, value in templates.items()
        }

    def _send_channel(
        self, channel: NotifyChannelConfig, context: dict[str, Any]
    ) -> tuple[bool, str]:
        if not channel.enabled:
            return False, f"{channel.name}: 已禁用"

        try:
            if channel.type == "get":
                response = requests.get(
                    channel.url,
                    params=self.build_params(context, channel),
                    headers=self.build_headers(context, channel),
                    timeout=channel.timeout_seconds,
                )
            elif channel.type == "push_server":
                response = requests.post(
                    channel.url,
                    headers=self.build_headers(context, channel),
                    json=self.build_json_body(context, channel),
                    timeout=channel.timeout_seconds,
                )
            else:
                return False, f"{channel.name}: 不支持的通知类型 {channel.type}"

            response.raise_for_status()
        except requests.RequestException as exc:
            logger.error("发送通知失败: channel=%s error=%s", channel.name, exc)
            return False, f"{channel.name}: {exc}"

        return True, f"{channel.name}: HTTP {response.status_code}"

    def send(self, context: dict[str, Any]) -> tuple[bool, str]:
        if not self.enabled():
            return False, "通知未启用"

        results = [self._send_channel(channel, context) for channel in self._channels()]
        success_count = sum(1 for ok, _ in results if ok)
        messages = "; ".join(message for _, message in results)
        return success_count > 0, messages
