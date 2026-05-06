from monitor.config import ChannelSelection, SiteConfig
from monitor.newapi import NewApiClient


class FakeLogClient(NewApiClient):
    def __init__(self, pages):
        site = SiteConfig(
            id="main",
            name="主站",
            base_url="https://newapi.example.com",
            authorization="token",
            channels=ChannelSelection(mode="enabled"),
        )
        super().__init__(site)
        self.pages = pages
        self.requested = []

    def _request_json(self, path, params=None):
        self.requested.append(dict(params or {}))
        page = int((params or {}).get("p", 1))
        return self.pages[page]


def test_fetch_logs_uses_response_total_when_server_caps_page_size():
    client = FakeLogClient(
        {
            1: {
                "success": True,
                "data": {
                    "page": 1,
                    "page_size": 100,
                    "total": 250,
                    "items": [{"id": i} for i in range(100)],
                },
            },
            2: {
                "success": True,
                "data": {
                    "page": 2,
                    "page_size": 100,
                    "total": 250,
                    "items": [{"id": i} for i in range(100, 200)],
                },
            },
            3: {
                "success": True,
                "data": {
                    "page": 3,
                    "page_size": 100,
                    "total": 250,
                    "items": [{"id": i} for i in range(200, 250)],
                },
            },
        }
    )

    logs = client.fetch_all_logs(7, 100, 200)

    assert len(logs) == 250
    assert [request["p"] for request in client.requested] == [1, 2, 3]
