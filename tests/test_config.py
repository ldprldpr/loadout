"""Config validation: malicious or malformed PC-side config must fail closed."""
from __future__ import annotations

import copy

import pytest

from loadout.config import ConfigError, default_config, validate_config


def cfg_with(**actions):
    c = default_config()
    c["actions"].update(actions)
    return c


@pytest.mark.parametrize("bad", [
    {"type": "url", "name": "x", "url": "javascript:alert(1)"},
    {"type": "url", "name": "x", "url": "file:///etc/passwd"},
    {"type": "url", "name": "x", "url": "https://a.com/\"><script>"},
    {"type": "app", "name": "x", "path": "relative/app.exe"},
    {"type": "app", "name": "x", "path": "C:\\a.exe\x00.txt"},
    {"type": "shell", "name": "x", "argv": "rm -rf /"},
    {"type": "shell", "name": "x", "argv": []},
    {"type": "hotkey", "name": "x", "keys": "ctrl+shift+$(whoami)"},
    {"type": "media", "name": "x", "cmd": "format"},
    {"type": "nope", "name": "x"},
    {"type": "url", "name": "x", "url": "https://a.com", "color": "red;x:y"},
])
def test_bad_actions_rejected(bad):
    with pytest.raises(ConfigError):
        validate_config(cfg_with(bad=bad))


def test_macro_cannot_nest_or_loop():
    c = cfg_with(m1={"type": "macro", "name": "a", "steps": [{"do": "engage"}]})
    with pytest.raises(ConfigError):
        validate_config(c)
    c = cfg_with(m2={"type": "macro", "name": "a", "steps": [{"do": "m2"}]})
    with pytest.raises(ConfigError):
        validate_config(c)


def test_macro_limits():
    c = cfg_with(m={"type": "macro", "name": "a", "steps": [{"wait": 999999}]})
    with pytest.raises(ConfigError):
        validate_config(c)
    c = cfg_with(m={"type": "macro", "name": "a", "steps": [{"wait": 1}] * 21})
    with pytest.raises(ConfigError):
        validate_config(c)


def test_lhm_must_be_localhost():
    c = default_config()
    c["integrations"]["lhm_url"] = "http://192.168.1.50:8085/data.json"
    with pytest.raises(ConfigError):
        validate_config(c)
    c["integrations"]["lhm_url"] = "http://127.0.0.1.evil.com/data.json"
    with pytest.raises(ConfigError):
        validate_config(c)


def test_trusted_subnets_must_be_private():
    c = default_config()
    c["server"]["trusted_networks"]["subnets"] = ["0.0.0.0/0"]
    with pytest.raises(ConfigError):
        validate_config(c)


def test_public_ip_provider_must_be_https():
    c = default_config()
    c["integrations"]["public_ip"]["url"] = "http://ipinfo.io/json"
    with pytest.raises(ConfigError):
        validate_config(c)


def test_names_are_stripped_of_bidi_and_control_chars():
    c = cfg_with(x={"type": "url", "name": "ok\u202egnp.exe\x07", "url": "https://a.com"})
    out = validate_config(c)
    assert out["actions"]["x"]["name"] == "okgnp.exe"


def test_shell_defaults_to_confirm():
    out = validate_config(cfg_with(s={"type": "shell", "name": "s", "argv": ["/bin/true"]}))
    assert out["actions"]["s"]["confirm"] is True


def test_default_config_is_valid_and_ships_safe_defaults():
    d = validate_config(copy.deepcopy(default_config()))
    assert d["server"]["allow_shell_actions"] is False
    assert d["server"]["require_pc_approval"] is True
    assert d["server"]["trusted_networks"]["enabled"] is True


@pytest.mark.skipif(__import__("sys").platform == "win32", reason="POSIX permission bits")
def test_group_writable_config_refused(tmp_path):
    import json as _j
    import os
    from loadout.config import ConfigStore
    p = tmp_path / "config.json"
    p.write_text(_j.dumps(default_config()))
    os.chmod(p, 0o666)
    st = ConfigStore(tmp_path)
    assert st.error and "writable by other users" in st.error
    os.chmod(p, 0o644)
    st = ConfigStore(tmp_path)
    assert st.error is None and (os.stat(p).st_mode & 0o777) == 0o600
