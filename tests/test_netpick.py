"""Interface choice: stay on the trusted Wi-Fi, never a VPN tunnel, don't hop between networks."""
from __future__ import annotations

import socket
from types import SimpleNamespace

import psutil

from loadout import security


def _fake(monkeypatch, ifaces, default):
    addrs = {n: [SimpleNamespace(family=socket.AF_INET, address=ip, netmask="255.255.255.0")] for n, ip in ifaces.items()}
    stats = {n: SimpleNamespace(isup=True) for n in ifaces}
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: addrs)
    monkeypatch.setattr(psutil, "net_if_stats", lambda: stats)
    monkeypatch.setattr(security, "primary_lan_ip", lambda: default)


def test_vpn_tunnel_never_chosen(monkeypatch):
    _fake(monkeypatch, {"en0": "192.168.1.247", "utun4": "10.8.0.2"}, default="10.8.0.2")
    assert security.choose_lan_ip(None, []) == "192.168.1.247"


def test_trusted_subnet_preferred_over_other_lan(monkeypatch):
    _fake(monkeypatch, {"en0": "192.168.1.247", "en7": "192.168.10.49"}, default="192.168.10.49")
    assert security.choose_lan_ip(None, ["192.168.1.0/24"]) == "192.168.1.247"


def test_sticky_choice_does_not_flap(monkeypatch):
    _fake(monkeypatch, {"en0": "192.168.1.247", "en7": "192.168.10.49"}, default="192.168.10.49")
    assert security.choose_lan_ip("192.168.1.247", ["192.168.1.0/24", "192.168.10.0/24"]) == "192.168.1.247"


def test_wifi_ranked_first_without_trust(monkeypatch):
    _fake(monkeypatch, {"bridge100": "192.168.64.1", "en5": "192.168.10.49", "en0": "192.168.1.247"}, default=None)
    assert security.choose_lan_ip(None, []) == "192.168.1.247"
