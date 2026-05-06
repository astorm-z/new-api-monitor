from pathlib import Path

import pytest

from monitor.config import ConfigError, load_config


def write_config(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    return path


def test_load_enabled_and_explicit_sites(tmp_path):
    config_path = write_config(
        tmp_path / "config.yaml",
        """
server:
  dashboard_token: abc
sites:
  - id: main
    name: 主站
    base_url: https://newapi.example.com/
    authorization: token
    channels:
      mode: enabled
      exclude_ids: [3]
  - id: backup
    name: 备用站
    base_url: https://backup.example.com
    authorization: Bearer token
    channels:
      mode: explicit
      ids: [1, "2"]
""",
    )

    config = load_config(config_path)

    assert config.server.dashboard_token == "abc"
    assert len(config.sites) == 2
    assert config.sites[0].base_url == "https://newapi.example.com"
    assert config.sites[0].channels.mode == "enabled"
    assert config.sites[0].channels.exclude_ids == (3,)
    assert config.sites[1].channels.mode == "explicit"
    assert config.sites[1].channels.ids == (1, 2)


def test_explicit_channels_require_ids(tmp_path):
    config_path = write_config(
        tmp_path / "config.yaml",
        """
sites:
  - id: main
    base_url: https://newapi.example.com
    authorization: token
    channels:
      mode: explicit
""",
    )

    with pytest.raises(ConfigError, match="explicit"):
        load_config(config_path)


def test_reject_duplicate_site_ids(tmp_path):
    config_path = write_config(
        tmp_path / "config.yaml",
        """
sites:
  - id: main
    base_url: https://a.example.com
    authorization: token
  - id: main
    base_url: https://b.example.com
    authorization: token
""",
    )

    with pytest.raises(ConfigError, match="重复"):
        load_config(config_path)


def test_load_notify_channels(tmp_path):
    config_path = write_config(
        tmp_path / "config.yaml",
        """
notify:
  enabled: true
  channels:
    - name: push
      type: push_server
      url: http://localhost:8000/api/v1/push
      api_key: secret
      json:
        target: MaZePeng
        type: TEXT_CARD
        title: "{title}"
    - name: get
      type: get
      url: https://notify.example.com
      params:
        title: "{title}"
sites:
  - id: main
    base_url: https://newapi.example.com
    authorization: token
""",
    )

    config = load_config(config_path)

    assert config.notify.enabled is True
    assert len(config.notify.channels) == 2
    assert config.notify.channels[0].type == "push_server"
    assert config.notify.channels[0].api_key == "secret"
    assert config.notify.channels[0].json_body["target"] == "MaZePeng"
    assert config.notify.channels[1].params == {"title": "{title}"}


def test_reject_invalid_notify_channel_type(tmp_path):
    config_path = write_config(
        tmp_path / "config.yaml",
        """
notify:
  enabled: true
  channels:
    - type: unknown
      url: https://notify.example.com
sites:
  - id: main
    base_url: https://newapi.example.com
    authorization: token
""",
    )

    with pytest.raises(ConfigError, match="notify.channels"):
        load_config(config_path)
