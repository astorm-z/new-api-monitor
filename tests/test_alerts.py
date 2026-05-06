import sqlite3

from monitor.alerts import AlertManager, ChannelIdentity
from monitor.config import AlertConfig, NotifyConfig, SiteConfig, ChannelSelection
from monitor.database import Database
from monitor.notifier import Notifier


class RecordingNotifier(Notifier):
    def __init__(self):
        super().__init__(NotifyConfig(enabled=True, url="https://notify.example.com"))
        self.sent = []

    def send(self, context):
        self.sent.append(context)
        return True, "ok"


def make_db(tmp_path):
    db = Database(str(tmp_path / "monitor.db"))
    db.init()
    db.upsert_site("main", "主站", "https://newapi.example.com", 100)
    db.upsert_channel("main", 1, "渠道A", "", "explicit", 100)
    return db


def insert_record(db, slot, total, success, errors):
    db.upsert_status_record(
        site_id="main",
        channel_id=1,
        time_slot=slot,
        total_requests=total,
        success_requests=success,
        error_requests=errors,
        error_codes={"e": errors} if errors else {},
        avg_response_time=None,
        response_time_count=0,
        created_at=slot,
    )


def test_channel_alert_requires_min_samples(tmp_path):
    db = make_db(tmp_path)
    notifier = RecordingNotifier()
    manager = AlertManager(
        db,
        AlertConfig(
            window_minutes=15,
            min_requests=10,
            error_rate_threshold=0.5,
            error_count_threshold=20,
        ),
        notifier,
        300,
    )
    insert_record(db, 300, 2, 0, 2)

    manager.evaluate_channel(
        ChannelIdentity("main", "主站", 1, "渠道A"),
        now=900,
    )

    assert db.list_alerts(statuses=("active",)) == []
    assert notifier.sent == []


def test_channel_alert_triggers_by_error_rate(tmp_path):
    db = make_db(tmp_path)
    notifier = RecordingNotifier()
    manager = AlertManager(
        db,
        AlertConfig(
            window_minutes=15,
            min_requests=10,
            error_rate_threshold=0.5,
            error_count_threshold=20,
        ),
        notifier,
        300,
    )
    insert_record(db, 300, 10, 4, 6)
    insert_record(db, 600, 10, 4, 6)

    manager.evaluate_channel(
        ChannelIdentity("main", "主站", 1, "渠道A"),
        now=900,
    )

    alerts = db.list_alerts(statuses=("active",))
    assert len(alerts) == 1
    assert alerts[0]["metrics"]["error_count"] == 12
    assert notifier.sent[0]["level"] == "critical"


def test_site_fetch_alert_and_recovery(tmp_path):
    db = make_db(tmp_path)
    notifier = RecordingNotifier()
    manager = AlertManager(
        db,
        AlertConfig(site_fetch_failures_to_alert=2),
        notifier,
        300,
    )
    site = SiteConfig(
        id="main",
        name="主站",
        base_url="https://newapi.example.com",
        authorization="token",
        channels=ChannelSelection(mode="enabled"),
    )

    manager.evaluate_site_fetch(site, 1, "err", now=100)
    assert db.list_alerts(statuses=("active",)) == []

    manager.evaluate_site_fetch(site, 2, "err", now=200)
    assert len(db.list_alerts(statuses=("active",))) == 1

    manager.evaluate_site_fetch(site, 0, "", now=300)
    assert db.list_alerts(statuses=("active",)) == []
    assert len(db.list_alerts(statuses=("recovered",))) == 1
