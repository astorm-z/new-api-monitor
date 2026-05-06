from __future__ import annotations

import json
from collections import defaultdict
from typing import Any


SUCCESS_TYPE = 2
FAILURE_TYPE = 5


def get_time_slot(timestamp: int, slot_interval_seconds: int) -> int:
    return (int(timestamp) // slot_interval_seconds) * slot_interval_seconds


def parse_other(log_item: dict[str, Any]) -> dict[str, Any]:
    other = log_item.get("other", {})
    if isinstance(other, dict):
        return other
    if not isinstance(other, str) or not other.strip():
        return {}
    try:
        parsed = json.loads(other)
    except (json.JSONDecodeError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def parse_error_code(log_item: dict[str, Any]) -> str:
    other = parse_other(log_item)
    code = (
        other.get("error_code")
        or other.get("code")
        or log_item.get("error_code")
        or log_item.get("code")
        or "unknown"
    )
    return str(code)


def parse_response_time(log_item: dict[str, Any]) -> int | None:
    other = parse_other(log_item)
    value = other.get("frt")
    if value is None:
        value = other.get("response_time")
    if value is None:
        return None
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def is_success_log(log_item: dict[str, Any]) -> bool:
    return log_item.get("type") == SUCCESS_TYPE


def is_error_log(log_item: dict[str, Any]) -> bool:
    return not is_success_log(log_item)


def analyze_logs(
    logs: list[dict[str, Any]],
    slot_interval_seconds: int,
) -> dict[int, dict[str, Any]]:
    stats: dict[int, dict[str, Any]] = defaultdict(
        lambda: {
            "total": 0,
            "success": 0,
            "errors": 0,
            "error_codes": defaultdict(int),
            "response_time_sum": 0,
            "response_time_count": 0,
        }
    )

    for log in logs:
        created_at = int(log.get("created_at") or 0)
        if created_at <= 0:
            continue

        slot = get_time_slot(created_at, slot_interval_seconds)
        stats[slot]["total"] += 1

        if is_success_log(log):
            stats[slot]["success"] += 1
        elif is_error_log(log):
            stats[slot]["errors"] += 1
            stats[slot]["error_codes"][parse_error_code(log)] += 1

        response_time = parse_response_time(log)
        if response_time is not None:
            stats[slot]["response_time_sum"] += response_time
            stats[slot]["response_time_count"] += 1

    result: dict[int, dict[str, Any]] = {}
    for slot, data in stats.items():
        avg_response_time = None
        if data["response_time_count"] > 0:
            avg_response_time = round(
                data["response_time_sum"] / data["response_time_count"]
            )
        result[slot] = {
            "total": data["total"],
            "success": data["success"],
            "errors": data["errors"],
            "error_codes": dict(data["error_codes"]),
            "avg_response_time": avg_response_time,
            "response_time_count": data["response_time_count"],
        }
    return result


def top_error_codes(error_codes: dict[str, int], limit: int = 5) -> list[tuple[str, int]]:
    return sorted(error_codes.items(), key=lambda item: item[1], reverse=True)[:limit]
