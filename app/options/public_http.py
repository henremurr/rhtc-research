"""Connect to the exact public address validated for each request."""
import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit


def resolve_public_source(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Only public HTTP(S) source URLs are allowed.")
    if parsed.port not in {None, 80, 443}:
        raise ValueError("Nonstandard source URL port is not allowed.")
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost"} or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("Local and internal source hosts are not allowed.")
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError("Source host could not be resolved.") from exc
        addresses = [ipaddress.ip_address(record[4][0]) for record in records]
    if not addresses or any(not address.is_global or address.is_multicast for address in addresses):
        raise ValueError("Source host did not resolve exclusively to public IP addresses.")
    return str(addresses[0])



async def pinned_public_request(url: str, timeout: float = 4.5) -> tuple[str, dict[str, str], dict[str, str | None]]:
    address = await asyncio.wait_for(asyncio.to_thread(resolve_public_source, url), timeout)
    parsed = urlsplit(url)
    ip_host = f"[{address}]" if ":" in address else address
    if parsed.port is not None:
        ip_host += f":{parsed.port}"
    return parsed._replace(netloc=ip_host).geturl(), {"Host": parsed.netloc}, {"sni_hostname": parsed.hostname}
