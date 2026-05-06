from pathlib import Path

from app import create_app
from monitor.config import load_config


def test_status_api_requires_token_and_accepts_header(tmp_path):
    config_path = tmp_path / "config.yaml"
    db_path = tmp_path / "monitor.db"
    config_path.write_text(
        f"""
server:
  dashboard_token: secret
storage:
  database_path: "{db_path.as_posix()}"
sites:
  - id: main
    name: 主站
    base_url: https://newapi.example.com
    authorization: token
    channels:
      mode: explicit
      ids: [1]
""",
        encoding="utf-8",
    )
    app = create_app(load_config(config_path))
    client = app.test_client()

    assert client.get("/api/status").status_code == 401
    response = client.get("/api/status", headers={"X-Dashboard-Token": "secret"})

    assert response.status_code == 200
    data = response.get_json()
    assert data["sites"][0]["id"] == "main"


def test_index_is_available_without_token(tmp_path):
    config_path = tmp_path / "config.yaml"
    db_path = tmp_path / "monitor.db"
    config_path.write_text(
        f"""
server:
  dashboard_token: ""
storage:
  database_path: "{db_path.as_posix()}"
sites:
  - id: main
    name: 主站
    base_url: https://newapi.example.com
    authorization: token
    channels:
      mode: explicit
      ids: [1]
""",
        encoding="utf-8",
    )
    app = create_app(load_config(config_path))

    response = app.test_client().get("/")

    assert response.status_code == 200
    assert b"NewAPI Monitor" in response.data
