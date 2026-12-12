import ipaddress

from fastapi import Request


def client_ip(request: Request, trusted_hops: int) -> str:
    """The client's IP address as seen by the outermost proxy we control.

    Proxies append the address they received a request from to X-Forwarded-For, so trusted
    entries are on the right. Everything further left came from the client and is spoofable.
    Note: Next.js only *fills* X-Forwarded-For when the header is absent (it doesn't append), so
    without a load balancer in front of it (local Compose) a client can choose this value. With
    the ingress or ALB of Phases 9-10 in front, the rightmost entry is real.
    """
    forwarded = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",")]
    forwarded = [part for part in forwarded if part]
    if trusted_hops > 0 and len(forwarded) >= trusted_hops:
        return forwarded[-trusted_hops]
    return request.client.host if request.client else "unknown"


def stored_client_ip(request: Request, trusted_hops: int) -> str | None:
    """The client IP for an INET column, or None when it isn't one (e.g. the test client)."""
    try:
        return str(ipaddress.ip_address(client_ip(request, trusted_hops)))
    except ValueError:
        return None
