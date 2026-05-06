from monitor.analyzer import analyze_logs, parse_error_code, parse_response_time


def test_analyze_logs_groups_by_slot_and_counts_errors():
    logs = [
        {"created_at": 100, "type": 2, "other": '{"frt": 1200}'},
        {"created_at": 101, "type": 5, "other": '{"error_code": "rate_limit", "frt": 2400}'},
        {"created_at": 299, "type": 5, "other": '{"error_code": "rate_limit"}'},
        {"created_at": 360, "type": 5, "other": '{"error_code": "timeout", "frt": 3000}'},
    ]

    result = analyze_logs(logs, 300)

    assert result[0]["total"] == 3
    assert result[0]["success"] == 1
    assert result[0]["errors"] == 2
    assert result[0]["error_codes"] == {"rate_limit": 2}
    assert result[0]["avg_response_time"] == 1800
    assert result[300]["total"] == 1
    assert result[300]["error_codes"] == {"timeout": 1}


def test_parse_invalid_other_falls_back_safely():
    log = {"other": "not-json", "code": "fallback"}

    assert parse_error_code(log) == "fallback"
    assert parse_response_time(log) is None


def test_non_success_types_are_errors():
    result = analyze_logs(
        [{"created_at": 300, "type": 1, "other": '{"error_code": "quota"}'}],
        300,
    )

    assert result[300]["errors"] == 1
    assert result[300]["error_codes"] == {"quota": 1}
