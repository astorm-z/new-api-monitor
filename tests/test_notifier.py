from monitor.config import NotifyChannelConfig, NotifyConfig
from monitor.notifier import Notifier


def test_build_params_uses_templates_and_missing_values_are_empty():
    notifier = Notifier(
        NotifyConfig(
            enabled=True,
            url="https://notify.example.com",
            params={
                "title": "{title}",
                "body": "{site_name}/{channel_name}/{missing}",
            },
        )
    )

    params = notifier.build_params(
        {"title": "异常", "site_name": "主站", "channel_name": "渠道A"}
    )

    assert params == {"title": "异常", "body": "主站/渠道A/"}


def test_build_push_server_body_and_headers():
    channel = NotifyChannelConfig(
        name="push",
        type="push_server",
        url="http://localhost:8000/api/v1/push",
        api_key="secret",
        json_body={
            "target": "MaZePeng",
            "type": "TEXT_CARD",
            "title": "{title}",
            "content": "{site_name}/{channel_name}",
            "url": "https://www.mazepeng.com",
        },
    )
    notifier = Notifier(
        NotifyConfig(enabled=True, channels=(channel,))
    )

    context = {"title": "异常", "site_name": "主站", "channel_name": "渠道A"}

    assert notifier.build_headers(context, channel) == {
        "Content-Type": "application/json",
        "X-API-Key": "secret",
    }
    assert notifier.build_json_body(context, channel) == {
        "target": "MaZePeng",
        "type": "TEXT_CARD",
        "title": "异常",
        "content": "主站/渠道A",
        "url": "https://www.mazepeng.com",
    }


def test_multiple_channels_send_all(monkeypatch):
    calls = []

    class Response:
        status_code = 200

        def raise_for_status(self):
            return None

    def fake_get(url, **kwargs):
        calls.append(("GET", url, kwargs))
        return Response()

    def fake_post(url, **kwargs):
        calls.append(("POST", url, kwargs))
        return Response()

    monkeypatch.setattr("monitor.notifier.requests.get", fake_get)
    monkeypatch.setattr("monitor.notifier.requests.post", fake_post)

    notifier = Notifier(
        NotifyConfig(
            enabled=True,
            channels=(
                NotifyChannelConfig(
                    name="get",
                    type="get",
                    url="https://notify.example.com",
                    params={"title": "{title}"},
                ),
                NotifyChannelConfig(
                    name="push",
                    type="push_server",
                    url="http://localhost:8000/api/v1/push",
                    api_key="secret",
                    json_body={"title": "{title}"},
                ),
            ),
        )
    )

    ok, message = notifier.send({"title": "异常"})

    assert ok is True
    assert "get: HTTP 200" in message
    assert "push: HTTP 200" in message
    assert calls[0][0] == "GET"
    assert calls[0][2]["params"] == {"title": "异常"}
    assert calls[1][0] == "POST"
    assert calls[1][2]["headers"]["X-API-Key"] == "secret"
    assert calls[1][2]["json"] == {"title": "异常"}
