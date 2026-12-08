# tailscale.py
# Small helpers for keeping remote transcription on a Tailscale tailnet. The
# client uses them to refuse a server address that is not a tailnet address, and
# `--serve --serve-host tailscale` uses them to bind only to the tailnet IP.

import ipaddress
import shutil
import socket
import subprocess
from typing import List

# Tailscale hands out IPv4 addresses from the CGNAT block and IPv6 addresses
# from its own ULA prefix. Anything outside these is not on the tailnet.
TAILSCALE_NETWORKS = (
    ipaddress.ip_network('100.64.0.0/10'),
    ipaddress.ip_network('fd7a:115c:a1e0::/48'),
)


# True when the address belongs to a Tailscale range.
def is_tailscale_ip(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split('%', 1)[0])
    except ValueError:
        return False
    return any(ip in network for network in TAILSCALE_NETWORKS)


# Every address a host name resolves to. Raises OSError when it will not
# resolve, which usually means Tailscale (MagicDNS) is not running.
def resolve_addresses(host: str, port: int) -> List[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({info[4][0] for info in infos})


# Checks that a server host reaches only tailnet addresses and returns them.
# All of them must be on the tailnet: a name that also resolves to a public or
# LAN address could send audio off the tailnet.
def require_tailscale_host(host: str, port: int) -> List[str]:
    try:
        addresses = resolve_addresses(host, port)
    except OSError as e:
        raise ConnectionError(
            f"Could not resolve '{host}' ({e}). Is Tailscale running and connected?"
        ) from e
    outside = [a for a in addresses if not is_tailscale_ip(a)]
    if outside:
        raise ConnectionError(
            f"'{host}' resolves to {', '.join(outside)}, which is not a Tailscale "
            f"address. Use the server's MagicDNS name or 100.x IP."
        )
    return addresses


# This machine's own Tailscale IPv4 address, from the tailscale CLI.
def local_tailscale_ipv4() -> str:
    exe = shutil.which('tailscale')
    if not exe:
        raise RuntimeError("The tailscale CLI is not on PATH. Install Tailscale first.")
    result = subprocess.run([exe, 'ip', '-4'], capture_output=True, text=True, timeout=10)
    address = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ''
    if result.returncode != 0 or not is_tailscale_ip(address):
        detail = result.stderr.strip() or result.stdout.strip() or 'no address returned'
        raise RuntimeError(f"Could not get this machine's Tailscale IP: {detail}")
    return address
