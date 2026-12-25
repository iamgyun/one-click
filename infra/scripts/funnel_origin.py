"""Validate the HTTPS origin assigned to this device by Tailscale Funnel."""

from __future__ import annotations

import re
from urllib.parse import urlsplit


LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def funnel_host(origin: str) -> str:
    """Return a canonical machine.tailnet.ts.net host or reject the origin."""
    try:
        parsed = urlsplit(origin)
        host = parsed.hostname
        port = parsed.port
    except ValueError as error:
        raise ValueError("Invalid Funnel origin") from error
    if (
        parsed.scheme != "https"
        or not host
        or port is not None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.netloc != host
        or origin != f"https://{host}"
    ):
        raise ValueError("Funnel origin must be canonical HTTPS without a port or path")
    labels = host.split(".")
    if len(labels) != 4 or labels[-2:] != ["ts", "net"] or not all(LABEL.fullmatch(label) for label in labels):
        raise ValueError("Funnel origin must be a machine.tailnet.ts.net name")
    return host


def public_https_origin(origin: str) -> str:
    """Return a canonical public HTTPS origin for the browser-facing Pages site."""
    try:
        parsed = urlsplit(origin)
        host = parsed.hostname
        port = parsed.port
    except ValueError as error:
        raise ValueError("Invalid public origin") from error
    if (
        parsed.scheme != "https"
        or not host
        or port is not None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.netloc != host
        or origin != f"https://{host}"
    ):
        raise ValueError("Public origin must be canonical HTTPS without a port or path")
    labels = host.split(".")
    if len(labels) < 2 or not all(LABEL.fullmatch(label) for label in labels):
        raise ValueError("Public origin must use a DNS hostname")
    return origin
