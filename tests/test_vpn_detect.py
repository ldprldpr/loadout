"""Automatic VPN detection: real tunnels count, macOS idle utuns and Tailscale don't."""
from __future__ import annotations

import socket
from types import SimpleNamespace

import psutil

from loadout.platforms.base import Platform


def _fake(monkeypatch, ifaces):
    addrs = {n: [SimpleNamespace(family=fam, address=a) for fam, a in lst] for n, lst in ifaces.items()}
    stats = {n: SimpleNamespace(isup=True) for n in ifaces}
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: addrs)
    monkeypatch.setattr(psutil, "net_if_stats", lambda: stats)


V4, V6 = socket.AF_INET, socket.AF_INET6


def test_macos_idle_utuns_are_not_a_vpn(monkeypatch):
    _fake(monkeypatch, {"en0": [(V4, "192.168.1.247")], "utun0": [(V6, "fe80::1")], "utun1": [(V6, "fe80::2")]})
    assert Platform().vpn_auto() == (False, None)


def test_viscosity_openvpn_tunnel_detected(monkeypatch):
    _fake(monkeypatch, {"en0": [(V4, "192.168.1.247")], "utun0": [(V6, "fe80::1")], "utun4": [(V4, "192.168.10.49")]})
    assert Platform().vpn_auto() == (True, "utun4")


def test_wireguard_and_windows_names(monkeypatch):
    _fake(monkeypatch, {"Ethernet": [(V4, "192.168.1.5")], "WireGuard Tunnel": [(V4, "10.66.0.2")]})
    assert Platform().vpn_auto()[0] is True


def test_tailscale_ignored(monkeypatch):
    _fake(monkeypatch, {"en0": [(V4, "192.168.1.247")], "tailscale0": [(V4, "100.101.102.103")]})
    assert Platform().vpn_auto() == (False, None)


def test_proxy_fake_ip_tunnel_is_not_a_vpn(monkeypatch):
    """The user's Mac: utun40 198.19.254.2 (proxy/filter app) must not count; utun10 (Viscosity) must."""
    _fake(monkeypatch, {"en0": [(V4, "192.168.1.247")], "utun40": [(V4, "198.19.254.2")]})
    assert Platform().vpn_auto() == (False, None)
    _fake(monkeypatch, {"en0": [(V4, "192.168.1.247")], "utun40": [(V4, "198.19.254.2")],
                        "utun10": [(V4, "192.168.10.49")]})
    assert Platform().vpn_auto() == (True, "utun10")
