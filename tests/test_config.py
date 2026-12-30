from careeros.config import load_config


def test_load_config_uses_railway_port_and_public_bind(monkeypatch, tmp_path):
    monkeypatch.setenv("CAREEROS_HOME", str(tmp_path))
    monkeypatch.setenv("PORT", "3210")
    monkeypatch.delenv("CAREEROS_PORT", raising=False)
    monkeypatch.delenv("CAREEROS_HOST", raising=False)

    config = load_config()

    assert config.port == 3210
    assert config.host == "0.0.0.0"
    assert config.home == tmp_path


def test_careeros_port_and_host_override_platform_defaults(monkeypatch, tmp_path):
    monkeypatch.setenv("CAREEROS_HOME", str(tmp_path))
    monkeypatch.setenv("PORT", "3210")
    monkeypatch.setenv("CAREEROS_PORT", "4321")
    monkeypatch.setenv("CAREEROS_HOST", "127.0.0.1")

    config = load_config()

    assert config.port == 4321
    assert config.host == "127.0.0.1"
