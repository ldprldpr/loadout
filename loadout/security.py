"""TLS (per-install local CA with name constraints), pairing, device tokens, rate limiting."""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import ssl
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .config import atomic_write

PRIVATE_NETS = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
CODE_TTL = 60
PENDING_TTL = 90
MAX_DEVICES = 10


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


# =========================================================================== network helpers

def primary_lan_ip() -> str | None:
    """IPv4 of the interface holding the default route, if it is RFC 1918. No packets are sent."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # TEST-NET-1; UDP connect only selects a route
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    return ip if any(addr in n for n in PRIVATE_NETS) else None


TUNNEL_PREFIXES = ("utun", "tun", "tap", "wg", "ppp", "ipsec", "gif", "stf", "bridge", "vmnet", "vboxnet",
                   "docker", "veth", "llw", "awdl", "anpi", "zt", "tailscale", "nordlynx", "proton")


def lan_candidates() -> list[str]:
    """Private IPv4 addresses on physical, up interfaces (Wi-Fi/Ethernet first). Tunnels/VPNs excluded."""
    try:
        import psutil
        stats = psutil.net_if_stats()
        addrs = psutil.net_if_addrs()
    except Exception:  # noqa: BLE001
        return []
    out: list[tuple[int, str]] = []
    for name, entries in addrs.items():
        low = name.lower()
        st = stats.get(name)
        if not st or not st.isup or low.startswith(TUNNEL_PREFIXES) or "vpn" in low or "virtual" in low:
            continue
        for a in entries:
            if a.family != socket.AF_INET:
                continue
            try:
                ip = ipaddress.ip_address(a.address)
            except ValueError:
                continue
            if any(ip in n for n in PRIVATE_NETS) and not ip.is_loopback:
                rank = 0 if low in ("en0", "wi-fi", "wlan0", "wifi") or "wi-fi" in low or "wlan" in low else \
                    1 if low.startswith(("en", "eth", "ethernet")) else 2
                out.append((rank, str(ip)))
    return [ip for _, ip in sorted(out)]


def choose_lan_ip(current: str | None, trusted_subnets: list[str]) -> str | None:
    """Stable choice: keep the current address while it's still valid; prefer trusted subnets; never a tunnel."""
    cands = lan_candidates()
    if not cands:
        r = primary_lan_ip()
        return r
    nets = []
    for s_ in trusted_subnets:
        try:
            nets.append(ipaddress.ip_network(s_))
        except ValueError:
            continue
    in_trusted = [c for c in cands if any(ipaddress.ip_address(c) in n for n in nets)]
    pool = in_trusted or cands
    if current in pool:
        return current  # sticky: don't hop between interfaces
    default = primary_lan_ip()
    if default in pool:
        return default
    return pool[0]


def subnet_of(ip: str) -> str | None:
    """/24 fallback if the real mask is unknown; psutil gives the real one when available."""
    try:
        import psutil
        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family == socket.AF_INET and a.address == ip and a.netmask:
                    return str(ipaddress.ip_network(f"{ip}/{a.netmask}", strict=False))
    except Exception:  # noqa: BLE001 - psutil edge cases on exotic adapters
        pass
    return str(ipaddress.ip_network(f"{ip}/24", strict=False))


def hostname_local() -> str:
    h = socket.gethostname().split(".")[0].lower()
    h = "".join(c for c in h if c.isalnum() or c == "-")[:63] or "loadout"
    return f"{h}.local"


def allowed_hosts(ip: str, port: int) -> set[str]:
    return {f"{ip}:{port}", f"{hostname_local()}:{port}"}


def allowed_origins(ip: str, port: int) -> set[str]:
    return {f"https://{h}" for h in allowed_hosts(ip, port)}


# =========================================================================== TLS

class TLS:
    """Per-install CA (name-constrained to private IPs and *.local) + short-lived leaf cert.

    The phone trusts the CA once. Because of the NameConstraints extension, a stolen CA key
    can only mint certificates for RFC 1918 addresses and .local names, never public sites.
    """

    def __init__(self, directory: Path) -> None:
        self.dir = directory
        self.ca_key_p = directory / "ca.key"
        self.ca_crt_p = directory / "ca.crt"
        self.leaf_key_p = directory / "server.key"
        self.leaf_crt_p = directory / "server.crt"

    # -- CA
    def ensure_ca(self) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
        if self.ca_key_p.exists() and self.ca_crt_p.exists():
            key = serialization.load_pem_private_key(self.ca_key_p.read_bytes(), password=None)
            crt = x509.load_pem_x509_certificate(self.ca_crt_p.read_bytes())
            if crt.not_valid_after_utc > utcnow() + dt.timedelta(days=30):
                return key, crt  # type: ignore[return-value]
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Loadout Local CA ({hostname_local()})"),
                          x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Loadout (this PC only)")])
        now = utcnow()
        permitted = [x509.IPAddress(n) for n in PRIVATE_NETS] + [x509.DNSName("local"), x509.DNSName("localhost")]
        crt = (x509.CertificateBuilder()
               .subject_name(name).issuer_name(name).public_key(key.public_key())
               .serial_number(x509.random_serial_number())
               .not_valid_before(now - dt.timedelta(minutes=5))
               .not_valid_after(now + dt.timedelta(days=3650))
               .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
               .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                            data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                            crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
               .add_extension(x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None), critical=True)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
               .sign(key, hashes.SHA256()))
        atomic_write(self.ca_key_p, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                       serialization.NoEncryption()))
        atomic_write(self.ca_crt_p, crt.public_bytes(serialization.Encoding.PEM), mode=0o644)
        for p in (self.leaf_crt_p, self.leaf_key_p):  # old leaf was signed by a previous CA
            p.unlink(missing_ok=True)
        return key, crt

    def ca_fingerprint(self) -> str:
        crt = x509.load_pem_x509_certificate(self.ca_crt_p.read_bytes())
        h = crt.fingerprint(hashes.SHA256()).hex().upper()
        return ":".join(h[i:i + 2] for i in range(0, len(h), 2))

    def ca_der(self) -> bytes:
        return x509.load_pem_x509_certificate(self.ca_crt_p.read_bytes()).public_bytes(serialization.Encoding.DER)

    # -- leaf
    def ensure_leaf(self, ip: str) -> None:
        ca_key, ca_crt = self.ensure_ca()
        host = hostname_local()
        if self.leaf_crt_p.exists() and self.leaf_key_p.exists():
            crt = x509.load_pem_x509_certificate(self.leaf_crt_p.read_bytes())
            try:
                san = crt.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
                ips = {str(i) for i in san.get_values_for_type(x509.IPAddress)}
                dns = set(san.get_values_for_type(x509.DNSName))
            except x509.ExtensionNotFound:
                ips, dns = set(), set()
            cn = crt.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
            if (ip in ips and host in dns and crt.issuer == ca_crt.subject and cn and cn[0].value == host
                    and crt.not_valid_after_utc > utcnow() + dt.timedelta(days=30)):
                return
        key = ec.generate_private_key(ec.SECP256R1())
        now = utcnow()
        crt = (x509.CertificateBuilder()
               .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)]))
               .issuer_name(ca_crt.subject).public_key(key.public_key())
               .serial_number(x509.random_serial_number())
               .not_valid_before(now - dt.timedelta(minutes=5))
               .not_valid_after(now + dt.timedelta(days=397))  # within Apple's TLS server cert limits
               .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip)), x509.DNSName(host)]),
                              critical=False)
               .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
               .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                            data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                            crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
               .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
               .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
               .sign(ca_key, hashes.SHA256()))
        atomic_write(self.leaf_key_p, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                         serialization.NoEncryption()))
        atomic_write(self.leaf_crt_p, crt.public_bytes(serialization.Encoding.PEM)
                     + ca_crt.public_bytes(serialization.Encoding.PEM), mode=0o644)

    def server_context(self, ip: str) -> ssl.SSLContext:
        self.ensure_leaf(ip)
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.options |= ssl.OP_NO_COMPRESSION
        ctx.load_cert_chain(str(self.leaf_crt_p), str(self.leaf_key_p))
        return ctx


# =========================================================================== rate limiting

class TokenBucket:
    def __init__(self, rate: float, burst: float) -> None:
        self.rate, self.burst = rate, burst
        self.tokens, self.t = burst, time.monotonic()

    def take(self, n: float = 1.0) -> bool:
        now = time.monotonic()
        self.tokens = min(self.burst, self.tokens + (now - self.t) * self.rate)
        self.t = now
        if self.tokens >= n:
            self.tokens -= n
            return True
        return False


class FailureWindow:
    """Counts failures in a sliding window; used for per-IP and global pairing lockouts."""

    def __init__(self, limit: int, window_s: float) -> None:
        self.limit, self.window = limit, window_s
        self.events: list[float] = []

    def add(self) -> None:
        self.events.append(time.monotonic())

    def blocked(self) -> float:
        now = time.monotonic()
        self.events = [t for t in self.events if now - t < self.window]
        if len(self.events) >= self.limit:
            return self.window - (now - self.events[0])
        return 0.0


# =========================================================================== devices

def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii", "ignore")).hexdigest()


class DeviceStore:
    """Paired devices. Only SHA-256 hashes of the 256-bit bearer tokens are stored on disk."""

    def __init__(self, directory: Path, idle_days: int = 90) -> None:
        self.path = directory / "devices.json"
        self.idle = dt.timedelta(days=idle_days)
        self._lock = threading.RLock()
        self._dirty_seen = 0.0
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.devices: list[dict[str, Any]] = [d for d in raw if isinstance(d, dict) and len(d.get("h", "")) == 64]
        except (OSError, json.JSONDecodeError, TypeError):
            self.devices = []

    def _save(self) -> None:
        atomic_write(self.path, json.dumps(self.devices, indent=1))

    def add(self, name: str, ip: str, ua: str) -> tuple[str, str]:
        with self._lock:
            if len(self.devices) >= MAX_DEVICES:
                self.devices.sort(key=lambda d: d.get("seen", ""))
                self.devices.pop(0)  # evict least-recently-used
            token = secrets.token_urlsafe(32)
            did = secrets.token_hex(6)
            now = utcnow().isoformat(timespec="seconds")
            self.devices.append({"id": did, "name": name, "h": _hash_token(token), "created": now,
                                 "seen": now, "ip": ip, "ua": ua[:120]})
            self._save()
            return did, token

    def lookup(self, token: str | None) -> dict[str, Any] | None:
        if not token or len(token) > 100:
            return None
        h = _hash_token(token)
        with self._lock:
            match = next((d for d in self.devices if hmac.compare_digest(d["h"], h)), None)
            if match is None:
                return None
            if utcnow() - dt.datetime.fromisoformat(match["seen"]) > self.idle:
                self.devices = [d for d in self.devices if d is not match]  # idle-expired
                self._save()
                return None
            return dict(match)

    def touch(self, did: str, ip: str) -> None:
        with self._lock:
            for d in self.devices:
                if d["id"] == did:
                    d["seen"], d["ip"] = utcnow().isoformat(timespec="seconds"), ip
            if time.monotonic() - self._dirty_seen > 60:  # don't rewrite the file on every message
                self._dirty_seen = time.monotonic()
                self._save()

    def revoke(self, did: str) -> bool:
        with self._lock:
            n = len(self.devices)
            self.devices = [d for d in self.devices if d["id"] != did]
            if len(self.devices) != n:
                self._save()
                return True
            return False

    def revoke_all(self) -> None:
        with self._lock:
            self.devices = []
            self._save()

    def public_list(self) -> list[dict[str, str]]:
        with self._lock:
            return [{"id": d["id"], "name": d["name"], "seen": d["seen"], "ip": d.get("ip", "")} for d in self.devices]


# =========================================================================== pairing

@dataclass
class Pending:
    id: str
    name: str
    ip: str
    ua: str
    created: float = field(default_factory=time.monotonic)
    state: str = "pending"  # pending | approved | denied | collected
    token: str | None = None
    device_id: str | None = None


class Pairing:
    def __init__(self, devices: DeviceStore, require_approval: bool = True) -> None:
        self.devices = devices
        self.require_approval = require_approval
        self._lock = threading.RLock()
        self._code = ""
        self._issued = 0.0
        self.enabled = True
        self.per_ip: dict[str, FailureWindow] = {}
        self.global_fail = FailureWindow(limit=20, window_s=600)
        self.pending: dict[str, Pending] = {}
        self.rotate()

    def rotate(self) -> None:
        with self._lock:
            self._code = f"{secrets.randbelow(1_000_000):06d}"
            self._issued = time.monotonic()

    def current(self) -> tuple[str, int]:
        with self._lock:
            left = CODE_TTL - int(time.monotonic() - self._issued)
            if left <= 0:
                self.rotate()
                left = CODE_TTL
            return self._code, left

    def attempt(self, code: str, name: str, ip: str, ua: str) -> dict[str, Any]:
        """Returns {'ok':..} | {'pending': id} | {'error':.., 'retry_after': s}."""
        with self._lock:
            if not self.enabled:
                return {"error": "Pairing is turned off on the PC", "retry_after": 60}
            g = self.global_fail.blocked()
            if g > 0:
                self.enabled = False  # requires a click on the PC to re-enable
                return {"error": "Too many failed attempts. Re-enable pairing on the PC.", "retry_after": int(g) + 1}
            w = self.per_ip.setdefault(ip, FailureWindow(limit=5, window_s=300))
            b = w.blocked()
            if b > 0:
                return {"error": "Too many tries from this device", "retry_after": int(b) + 1}
            cur, _ = self.current()
            if not (isinstance(code, str) and len(code) == 6 and code.isdigit()
                    and hmac.compare_digest(code.encode(), cur.encode())):
                w.add()
                self.global_fail.add()
                left = max(0, w.limit - len([t for t in w.events]))
                return {"error": "Code doesn't match", "tries_left": left}
            self.rotate()  # single-use
            self._gc()
            p = Pending(id=secrets.token_urlsafe(16), name=name, ip=ip, ua=ua)
            self.pending[p.id] = p
            if not self.require_approval:
                self._approve_locked(p)
            return {"pending": p.id}

    def _approve_locked(self, p: Pending) -> None:
        p.device_id, p.token = self.devices.add(p.name, p.ip, p.ua)
        p.state = "approved"

    def decide(self, pid: str, approve: bool) -> None:
        with self._lock:
            p = self.pending.get(pid)
            if not p or p.state != "pending":
                return
            if approve:
                self._approve_locked(p)
            else:
                p.state = "denied"

    def poll(self, pid: str, ip: str) -> dict[str, Any]:
        with self._lock:
            self._gc()
            p = self.pending.get(pid)
            if not p or p.ip != ip:  # bound to the requesting IP
                return {"state": "expired"}
            if p.state == "approved" and p.token:
                tok, p.token, p.state = p.token, None, "collected"  # token handed out exactly once
                return {"state": "approved", "token": tok}
            return {"state": p.state}

    def waiting(self) -> list[Pending]:
        with self._lock:
            self._gc()
            return [p for p in self.pending.values() if p.state == "pending"]

    def _gc(self) -> None:
        now = time.monotonic()
        for k in [k for k, p in self.pending.items() if now - p.created > PENDING_TTL or p.state == "collected"]:
            p = self.pending.pop(k)
            if p.token and p.device_id:  # approved but never collected: don't leave a live orphan token
                self.devices.revoke(p.device_id)
