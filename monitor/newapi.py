from __future__ import annotations

import logging
from collections.abc import Generator
from typing import Any

import requests

from .config import SiteConfig

logger = logging.getLogger(__name__)


class NewApiError(RuntimeError):
    pass


class NewApiClient:
    def __init__(self, site: SiteConfig, timeout: int = 30):
        self.site = site
        self.timeout = timeout
        self.session = requests.Session()

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json, text/plain, */*",
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
            "New-API-User": self.site.new_api_user,
            "New-Api-User": self.site.new_api_user,
            "Authorization": self.site.authorization,
            "User-Agent": "new-api-monitor/1.0",
        }

    def _request_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.site.base_url}{path}"
        try:
            response = self.session.get(
                url, headers=self._headers(), params=params, timeout=self.timeout
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            detail = ""
            if getattr(exc, "response", None) is not None:
                try:
                    detail = exc.response.text[:500]
                except Exception:
                    detail = ""
            raise NewApiError(f"请求失败: {url}, {exc}, {detail}") from exc

        try:
            data = response.json()
        except ValueError as exc:
            raise NewApiError(f"响应不是 JSON: {url}") from exc

        if isinstance(data, dict) and data.get("success") is False:
            raise NewApiError(f"接口返回失败: {url}, {data.get('message') or data}")
        if not isinstance(data, dict):
            raise NewApiError(f"响应结构异常: {url}")
        return data

    @staticmethod
    def _items_from_response(data: dict[str, Any]) -> list[dict[str, Any]]:
        body = data.get("data", data)
        if isinstance(body, dict):
            items = body.get("items")
            if isinstance(items, list):
                return [item for item in items if isinstance(item, dict)]
            if isinstance(body.get("channels"), list):
                return [item for item in body["channels"] if isinstance(item, dict)]
            if isinstance(body.get("rows"), list):
                return [item for item in body["rows"] if isinstance(item, dict)]
        if isinstance(body, list):
            return [item for item in body if isinstance(item, dict)]
        return []

    @staticmethod
    def _pagination_from_response(data: dict[str, Any]) -> tuple[int | None, int | None, int | None]:
        body = data.get("data", data)
        if not isinstance(body, dict):
            return None, None, None

        def as_int(value: Any) -> int | None:
            try:
                return int(value)
            except (TypeError, ValueError):
                return None

        return as_int(body.get("page")), as_int(body.get("page_size")), as_int(body.get("total"))

    @staticmethod
    def _normalize_channel(item: dict[str, Any], source: str) -> dict[str, Any] | None:
        raw_id = item.get("id", item.get("channel_id"))
        try:
            channel_id = int(raw_id)
        except (TypeError, ValueError):
            return None

        name = (
            item.get("name")
            or item.get("channel_name")
            or item.get("display_name")
            or f"Channel {channel_id}"
        )
        return {
            "id": channel_id,
            "name": str(name),
            "status": str(item.get("status", "")),
            "source": source,
        }

    def fetch_enabled_channels(self, page_size: int = 100) -> list[dict[str, Any]]:
        channels: list[dict[str, Any]] = []
        page = 1
        while True:
            data = self._request_json(
                "/api/channel/",
                {"p": page, "page_size": page_size, "status": "enabled"},
            )
            items = self._items_from_response(data)
            for item in items:
                channel = self._normalize_channel(item, "enabled")
                if channel:
                    channels.append(channel)

            current_page, actual_page_size, total = self._pagination_from_response(data)
            effective_page_size = actual_page_size or page_size
            if total is not None and current_page is not None:
                if current_page * effective_page_size >= total:
                    break
            elif len(items) < page_size:
                break
            page += 1
        return channels

    def fetch_channel_detail(self, channel_id: int) -> dict[str, Any]:
        candidate_paths = (f"/api/channel/{channel_id}", f"/api/channel/{channel_id}/")
        last_error: Exception | None = None
        for path in candidate_paths:
            try:
                data = self._request_json(path)
            except NewApiError as exc:
                last_error = exc
                continue

            body = data.get("data", data)
            if isinstance(body, dict):
                item = body.get("channel") if isinstance(body.get("channel"), dict) else body
                if isinstance(item, dict):
                    channel = self._normalize_channel(item, "explicit")
                    if channel:
                        return channel

        if last_error:
            logger.warning("获取渠道详情失败: site=%s channel=%s error=%s", self.site.id, channel_id, last_error)
        return {
            "id": channel_id,
            "name": f"Channel {channel_id}",
            "status": "",
            "source": "explicit",
        }

    def fetch_logs(
        self,
        channel_id: int,
        start_timestamp: int,
        end_timestamp: int,
        page_size: int = 1000,
    ) -> Generator[list[dict[str, Any]], None, None]:
        page = 1
        while True:
            params = {
                "p": page,
                "page_size": page_size,
                "type": 0,
                "username": "",
                "token_name": "",
                "model_name": "",
                "start_timestamp": start_timestamp,
                "end_timestamp": end_timestamp,
                "channel": channel_id,
                "group": "",
            }
            data = self._request_json("/api/log/", params)
            items = self._items_from_response(data)
            if not items:
                break

            yield items

            current_page, actual_page_size, total = self._pagination_from_response(data)
            effective_page_size = actual_page_size or page_size
            if total is not None and current_page is not None:
                if current_page * effective_page_size >= total:
                    break
            elif len(items) < page_size:
                break
            page += 1

    def fetch_all_logs(
        self,
        channel_id: int,
        start_timestamp: int,
        end_timestamp: int,
    ) -> list[dict[str, Any]]:
        logs: list[dict[str, Any]] = []
        for page in self.fetch_logs(channel_id, start_timestamp, end_timestamp):
            logs.extend(page)
        return logs
