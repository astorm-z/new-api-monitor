from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


DEFAULT_CONFIG_PATH = "config.yaml"


class ConfigError(ValueError):
    """Raised when the monitor configuration is invalid."""


@dataclass(frozen=True)
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 8080
    dashboard_token: str = ""


@dataclass(frozen=True)
class StorageConfig:
    database_path: str = "monitor.db"
    retention_days: int = 14


@dataclass(frozen=True)
class SchedulerConfig:
    fetch_interval_minutes: int = 5
    log_lookback_minutes: int = 60
    display_hours: int = 24
    slot_interval_minutes: int = 5


@dataclass(frozen=True)
class AlertConfig:
    window_minutes: int = 15
    min_requests: int = 10
    error_rate_threshold: float = 0.5
    error_count_threshold: int = 20
    cooldown_minutes: int = 30
    recovery_window_minutes: int = 15
    site_fetch_failures_to_alert: int = 3


@dataclass(frozen=True)
class NotifyChannelConfig:
    name: str
    type: str
    enabled: bool = True
    url: str = ""
    timeout_seconds: int = 10
    params: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    json_body: dict[str, Any] = field(default_factory=dict)
    api_key: str = ""


@dataclass(frozen=True)
class NotifyConfig:
    enabled: bool = False
    url: str = ""
    timeout_seconds: int = 10
    params: dict[str, str] = field(default_factory=dict)
    channels: tuple[NotifyChannelConfig, ...] = ()


@dataclass(frozen=True)
class ChannelSelection:
    mode: str
    ids: tuple[int, ...] = ()
    exclude_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class SiteConfig:
    id: str
    name: str
    base_url: str
    authorization: str
    new_api_user: str = "1"
    channels: ChannelSelection = field(
        default_factory=lambda: ChannelSelection(mode="enabled")
    )


@dataclass(frozen=True)
class AppConfig:
    server: ServerConfig
    storage: StorageConfig
    scheduler: SchedulerConfig
    alert: AlertConfig
    notify: NotifyConfig
    sites: tuple[SiteConfig, ...]
    source_path: str


def _as_dict(value: Any, name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{name} 必须是对象")
    return value


def _int_list(value: Any, name: str) -> tuple[int, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ConfigError(f"{name} 必须是整数数组")
    result: list[int] = []
    for item in value:
        try:
            result.append(int(item))
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{name} 包含非整数值: {item!r}") from exc
    return tuple(result)


def _positive_int(value: Any, name: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} 必须是正整数") from exc
    if parsed <= 0:
        raise ConfigError(f"{name} 必须是正整数")
    return parsed


def _non_negative_int(value: Any, name: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} 必须是非负整数") from exc
    if parsed < 0:
        raise ConfigError(f"{name} 必须是非负整数")
    return parsed


def _ratio(value: Any, name: str) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} 必须是 0 到 1 之间的小数") from exc
    if parsed < 0 or parsed > 1:
        raise ConfigError(f"{name} 必须是 0 到 1 之间的小数")
    return parsed


def _parse_channel_selection(raw: Any, site_id: str) -> ChannelSelection:
    data = _as_dict(raw, f"sites[{site_id}].channels")
    mode = str(data.get("mode", "enabled")).strip().lower()
    if mode not in {"enabled", "explicit"}:
        raise ConfigError(f"站点 {site_id} 的 channels.mode 只能是 enabled 或 explicit")

    ids = _int_list(data.get("ids"), f"sites[{site_id}].channels.ids")
    exclude_ids = _int_list(
        data.get("exclude_ids"), f"sites[{site_id}].channels.exclude_ids"
    )

    if mode == "explicit" and not ids:
        raise ConfigError(f"站点 {site_id} 使用 explicit 模式时必须配置 channels.ids")

    return ChannelSelection(mode=mode, ids=ids, exclude_ids=exclude_ids)


def _parse_sites(raw: Any) -> tuple[SiteConfig, ...]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError("sites 必须至少配置一个站点")

    sites: list[SiteConfig] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(raw):
        data = _as_dict(item, f"sites[{index}]")
        site_id = str(data.get("id", "")).strip()
        name = str(data.get("name", site_id)).strip()
        base_url = str(data.get("base_url", "")).strip().rstrip("/")
        authorization = str(data.get("authorization", "")).strip()
        new_api_user = str(data.get("new_api_user", "1")).strip()

        if not site_id:
            raise ConfigError(f"sites[{index}].id 不能为空")
        if site_id in seen_ids:
            raise ConfigError(f"站点 id 重复: {site_id}")
        if not base_url:
            raise ConfigError(f"站点 {site_id} 的 base_url 不能为空")
        if not authorization:
            raise ConfigError(f"站点 {site_id} 的 authorization 不能为空")

        seen_ids.add(site_id)
        sites.append(
            SiteConfig(
                id=site_id,
                name=name or site_id,
                base_url=base_url,
                authorization=authorization,
                new_api_user=new_api_user or "1",
                channels=_parse_channel_selection(data.get("channels"), site_id),
            )
        )

    return tuple(sites)


def _string_dict(value: Any, name: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{name} 必须是对象")
    return {str(key): str(item) for key, item in value.items()}


def _parse_notify_channels(raw: Any, default_timeout: int) -> tuple[NotifyChannelConfig, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ConfigError("notify.channels 必须是数组")

    channels: list[NotifyChannelConfig] = []
    for index, item in enumerate(raw):
        data = _as_dict(item, f"notify.channels[{index}]")
        channel_type = str(data.get("type", "")).strip().lower()
        if channel_type not in {"get", "push_server"}:
            raise ConfigError(
                f"notify.channels[{index}].type 只能是 get 或 push_server"
            )

        name = str(data.get("name") or f"notify_{index + 1}").strip()
        url = str(data.get("url", "")).strip()
        if not url:
            raise ConfigError(f"notify.channels[{index}].url 不能为空")

        json_body = data.get("json", data.get("body", {}))
        if json_body is None:
            json_body = {}
        if not isinstance(json_body, dict):
            raise ConfigError(f"notify.channels[{index}].json 必须是对象")

        channels.append(
            NotifyChannelConfig(
                name=name,
                type=channel_type,
                enabled=bool(data.get("enabled", True)),
                url=url,
                timeout_seconds=_positive_int(
                    data.get("timeout_seconds", default_timeout),
                    f"notify.channels[{index}].timeout_seconds",
                ),
                params=_string_dict(
                    data.get("params"), f"notify.channels[{index}].params"
                ),
                headers=_string_dict(
                    data.get("headers"), f"notify.channels[{index}].headers"
                ),
                json_body={str(key): value for key, value in json_body.items()},
                api_key=str(data.get("api_key", "")).strip(),
            )
        )

    return tuple(channels)


def load_config(path: str | os.PathLike[str] | None = None) -> AppConfig:
    load_dotenv()
    config_path = Path(path or os.getenv("MONITOR_CONFIG", DEFAULT_CONFIG_PATH))
    if not config_path.exists():
        example = Path("config.yaml.example")
        suffix = f"，可先复制 {example} 为 {config_path}" if example.exists() else ""
        raise ConfigError(f"配置文件不存在: {config_path}{suffix}")

    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    data = _as_dict(raw, "config")

    server_data = _as_dict(data.get("server"), "server")
    storage_data = _as_dict(data.get("storage"), "storage")
    scheduler_data = _as_dict(data.get("scheduler"), "scheduler")
    alert_data = _as_dict(data.get("alert"), "alert")
    notify_data = _as_dict(data.get("notify"), "notify")

    scheduler = SchedulerConfig(
        fetch_interval_minutes=_positive_int(
            scheduler_data.get("fetch_interval_minutes", 5),
            "scheduler.fetch_interval_minutes",
        ),
        log_lookback_minutes=_positive_int(
            scheduler_data.get("log_lookback_minutes", 60),
            "scheduler.log_lookback_minutes",
        ),
        display_hours=_positive_int(
            scheduler_data.get("display_hours", 24), "scheduler.display_hours"
        ),
        slot_interval_minutes=_positive_int(
            scheduler_data.get("slot_interval_minutes", 5),
            "scheduler.slot_interval_minutes",
        ),
    )

    notify_params = _string_dict(notify_data.get("params"), "notify.params")
    notify_timeout = _positive_int(
        notify_data.get("timeout_seconds", 10), "notify.timeout_seconds"
    )

    return AppConfig(
        server=ServerConfig(
            host=str(server_data.get("host", "0.0.0.0")),
            port=_positive_int(server_data.get("port", 8080), "server.port"),
            dashboard_token=str(server_data.get("dashboard_token", "")),
        ),
        storage=StorageConfig(
            database_path=str(storage_data.get("database_path", "monitor.db")),
            retention_days=_positive_int(
                storage_data.get("retention_days", 14), "storage.retention_days"
            ),
        ),
        scheduler=scheduler,
        alert=AlertConfig(
            window_minutes=_positive_int(
                alert_data.get("window_minutes", 15), "alert.window_minutes"
            ),
            min_requests=_non_negative_int(
                alert_data.get("min_requests", 10), "alert.min_requests"
            ),
            error_rate_threshold=_ratio(
                alert_data.get("error_rate_threshold", 0.5),
                "alert.error_rate_threshold",
            ),
            error_count_threshold=_non_negative_int(
                alert_data.get("error_count_threshold", 20),
                "alert.error_count_threshold",
            ),
            cooldown_minutes=_positive_int(
                alert_data.get("cooldown_minutes", 30), "alert.cooldown_minutes"
            ),
            recovery_window_minutes=_positive_int(
                alert_data.get("recovery_window_minutes", 15),
                "alert.recovery_window_minutes",
            ),
            site_fetch_failures_to_alert=_positive_int(
                alert_data.get("site_fetch_failures_to_alert", 3),
                "alert.site_fetch_failures_to_alert",
            ),
        ),
        notify=NotifyConfig(
            enabled=bool(notify_data.get("enabled", False)),
            url=str(notify_data.get("url", "")).strip(),
            timeout_seconds=notify_timeout,
            params=notify_params,
            channels=_parse_notify_channels(
                notify_data.get("channels"), notify_timeout
            ),
        ),
        sites=_parse_sites(data.get("sites")),
        source_path=str(config_path),
    )
