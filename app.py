from __future__ import annotations

import atexit
import logging
import time
from functools import wraps
from typing import Any, Callable

from flask import Flask, jsonify, redirect, render_template, request, session, url_for

from monitor.alerts import AlertManager
from monitor.analyzer import top_error_codes
from monitor.config import AppConfig, ConfigError, load_config
from monitor.database import Database
from monitor.notifier import Notifier
from monitor.scheduler import MonitorScheduler
from monitor.service import MonitorService


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


def create_app(config: AppConfig | None = None) -> Flask:
    config = config or load_config()
    db = Database(config.storage.database_path)
    db.init()

    notifier = Notifier(config.notify)
    alerts = AlertManager(
        db,
        config.alert,
        notifier,
        config.scheduler.slot_interval_minutes * 60,
    )
    service = MonitorService(config, db, alerts)
    service.init_sites()

    app = Flask(__name__)
    app.secret_key = config.server.dashboard_token or "new-api-monitor-dev"
    app.config["MONITOR_CONFIG"] = config
    app.config["MONITOR_DB"] = db
    app.config["MONITOR_SERVICE"] = service

    def token_enabled() -> bool:
        return bool(config.server.dashboard_token)

    def is_authorized() -> bool:
        if not token_enabled():
            return True
        header_token = request.headers.get("X-Dashboard-Token", "")
        if header_token and header_token == config.server.dashboard_token:
            return True
        return bool(session.get("authorized"))

    def require_auth(view: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            if is_authorized():
                return view(*args, **kwargs)
            if request.path.startswith("/api/"):
                return jsonify({"success": False, "message": "未授权"}), 401
            return redirect(url_for("login", next=request.path))

        return wrapper

    @app.get("/login")
    def login() -> Any:
        if not token_enabled() or session.get("authorized"):
            return redirect(url_for("index"))
        return render_template("login.html", error="", next_url=request.args.get("next", "/"))

    @app.post("/login")
    def do_login() -> Any:
        token = request.form.get("token", "")
        next_url = request.form.get("next", "/") or "/"
        if token == config.server.dashboard_token:
            session["authorized"] = True
            return redirect(next_url)
        return render_template("login.html", error="访问口令不正确", next_url=next_url), 401

    @app.post("/logout")
    def logout() -> Any:
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    @require_auth
    def index() -> Any:
        return render_template(
            "index.html",
            auth_enabled=token_enabled(),
            display_hours=config.scheduler.display_hours,
        )

    @app.get("/api/status")
    @require_auth
    def api_status() -> Any:
        return jsonify(build_status_payload(config, db))

    @app.get("/api/alerts")
    @require_auth
    def api_alerts() -> Any:
        return jsonify(
            {
                "active": db.list_alerts(statuses=("active",), limit=100),
                "recent_recovered": db.list_alerts(statuses=("recovered",), limit=50),
            }
        )

    @app.post("/api/refresh")
    @require_auth
    def api_refresh() -> Any:
        try:
            service.run_once()
        except Exception as exc:
            logger.exception("手动刷新失败")
            return jsonify({"success": False, "message": str(exc)}), 500
        return jsonify({"success": True, "message": "刷新完成"})

    return app


def _slot_payload(record: dict[str, Any] | None, slot_start: int, slot_interval: int) -> dict[str, Any]:
    if not record:
        return {
            "start": slot_start,
            "end": slot_start + slot_interval,
            "total": 0,
            "success": 0,
            "errors": 0,
            "success_rate": 100.0,
            "error_rate": 0.0,
            "avg_response_time": None,
            "response_time_count": 0,
            "has_timing_data": False,
            "top_errors": [],
            "has_data": False,
        }

    total = int(record["total_requests"])
    success = int(record["success_requests"])
    errors = int(record["error_requests"])
    success_rate = (success / total * 100) if total else 100.0
    error_rate = (errors / total * 100) if total else 0.0
    avg_response_time = record.get("avg_response_time")
    response_time_count = int(record.get("response_time_count") or 0)

    return {
        "start": slot_start,
        "end": slot_start + slot_interval,
        "total": total,
        "success": success,
        "errors": errors,
        "success_rate": round(success_rate, 2),
        "error_rate": round(error_rate, 2),
        "avg_response_time": avg_response_time,
        "response_time_count": response_time_count,
        "has_timing_data": avg_response_time is not None,
        "top_errors": top_error_codes(record.get("error_codes", {}), 5),
        "has_data": True,
    }


def build_status_payload(config: AppConfig, db: Database) -> dict[str, Any]:
    now = int(time.time())
    slot_interval = config.scheduler.slot_interval_minutes * 60
    slots_count = config.scheduler.display_hours * 3600 // slot_interval
    end_slot = (now // slot_interval) * slot_interval
    start_slot = end_slot - (slots_count - 1) * slot_interval

    sites_by_id = {site["site_id"]: site for site in db.get_sites()}
    channels = db.get_channels()
    records = db.get_status_records(start_slot, end_slot)
    active_alerts = db.list_alerts(statuses=("active",), limit=500)

    active_by_channel: dict[tuple[str, int], list[dict[str, Any]]] = {}
    active_by_site: dict[str, list[dict[str, Any]]] = {}
    for alert in active_alerts:
        active_by_site.setdefault(alert["site_id"], []).append(alert)
        if alert.get("channel_id") is not None:
            active_by_channel.setdefault(
                (alert["site_id"], int(alert["channel_id"])), []
            ).append(alert)

    records_by_key: dict[tuple[str, int, int], dict[str, Any]] = {}
    for record in records:
        records_by_key[
            (record["site_id"], int(record["channel_id"]), int(record["time_slot"]))
        ] = record

    channels_by_site: dict[str, list[dict[str, Any]]] = {}
    for channel in channels:
        channels_by_site.setdefault(channel["site_id"], []).append(channel)

    configured_order = [site.id for site in config.sites]
    site_ids = configured_order + [
        site_id for site_id in sites_by_id if site_id not in configured_order
    ]

    result_sites: list[dict[str, Any]] = []
    for site_id in site_ids:
        site_record = sites_by_id.get(site_id)
        configured = next((site for site in config.sites if site.id == site_id), None)
        site_name = configured.name if configured else (site_record or {}).get("name", site_id)
        base_url = configured.base_url if configured else (site_record or {}).get("base_url", "")
        site_channels = channels_by_site.get(site_id, [])
        site_payload = {
            "id": site_id,
            "name": site_name,
            "base_url": base_url,
            "last_sync_at": (site_record or {}).get("last_sync_at", 0),
            "last_sync_ok": bool((site_record or {}).get("last_sync_ok", 0)),
            "last_error": (site_record or {}).get("last_error", ""),
            "consecutive_failures": (site_record or {}).get("consecutive_failures", 0),
            "active_alert_count": len(active_by_site.get(site_id, [])),
            "channels": [],
        }

        for channel in site_channels:
            channel_id = int(channel["channel_id"])
            channel_slots = []
            totals = {"total": 0, "success": 0, "errors": 0}
            for index in range(slots_count):
                slot_start = start_slot + index * slot_interval
                record = records_by_key.get((site_id, channel_id, slot_start))
                slot = _slot_payload(record, slot_start, slot_interval)
                channel_slots.append(slot)
                totals["total"] += slot["total"]
                totals["success"] += slot["success"]
                totals["errors"] += slot["errors"]

            total = totals["total"]
            error_rate = (totals["errors"] / total * 100) if total else 0.0
            success_rate = (totals["success"] / total * 100) if total else 100.0
            site_payload["channels"].append(
                {
                    "id": channel_id,
                    "name": channel["name"],
                    "status": channel.get("status", ""),
                    "source": channel.get("source", ""),
                    "active_alerts": active_by_channel.get((site_id, channel_id), []),
                    "summary": {
                        "total": total,
                        "success": totals["success"],
                        "errors": totals["errors"],
                        "success_rate": round(success_rate, 2),
                        "error_rate": round(error_rate, 2),
                    },
                    "slots": channel_slots,
                }
            )

        result_sites.append(site_payload)

    return {
        "sites": result_sites,
        "alerts": active_alerts,
        "time_range": {
            "start": start_slot,
            "end": end_slot,
            "slot_interval": slot_interval,
            "slots_count": slots_count,
            "display_hours": config.scheduler.display_hours,
        },
        "generated_at": now,
    }


def main() -> None:
    try:
        config = load_config()
    except ConfigError as exc:
        logger.error("配置错误: %s", exc)
        raise SystemExit(1) from exc

    app = create_app(config)
    service: MonitorService = app.config["MONITOR_SERVICE"]
    scheduler = MonitorScheduler(config, service)

    logger.info("启动时执行首次同步")
    try:
        service.run_once()
    except Exception:
        logger.exception("首次同步失败")

    scheduler.start()
    atexit.register(scheduler.stop)

    logger.info("Web 服务启动: %s:%s", config.server.host, config.server.port)
    app.run(host=config.server.host, port=config.server.port, debug=False)


if __name__ == "__main__":
    main()
