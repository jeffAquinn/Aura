"""The Developer container's only way out: a transparent HTTPS allowlist.

Runs inside its own small container (stdlib only; never imported by Aura). Inside the engine's
container, each allowed hostname resolves to this proxy and nothing else resolves at all. The proxy
reads the hostname from the TLS ClientHello (SNI) and, if it is on the list, pipes the still-encrypted
stream to the real host. It never decrypts anything, so certificates stay end-to-end; every other
destination is refused. Each decision is printed (one line) for Aura's audit log.

With PUBLIC_ONLY=1 (the Web Reader's runs) the proxy also resolves each host itself and connects
only when every address is public, to the very address it checked: a host that names the LAN, this
Mac, or a cloud-metadata address is refused, even one the user approved.
"""

import asyncio
import ipaddress
import os
import socket

ALLOW = {h.strip().lower() for h in os.environ.get("ALLOW_HOSTS", "").split(",") if h.strip()}
MAX_HELLO = 64 * 1024
MAX_CONNECTIONS = 64
PUBLIC_ONLY = os.environ.get("PUBLIC_ONLY") == "1"


def public_addresses(addresses: list) -> list[str]:
    """The addresses to try, in order, or none when any answer isn't public (a mixed answer is
    refused whole, so a rebinding host can't slip a private address in)."""
    for address in addresses:
        mapped = getattr(address, "ipv4_mapped", None)
        if not (mapped or address).is_global:
            return []
    return list(dict.fromkeys(str(a) for a in addresses))


def public_address(addresses: list) -> str | None:
    found = public_addresses(addresses)
    return found[0] if found else None


async def resolve(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return public_addresses([ipaddress.ip_address(info[4][0]) for info in infos])


async def connect(targets: list[str]):
    """The first of the checked addresses that answers (as open_connection(host) tried each)."""
    error: Exception = OSError("no address")
    for target in targets:
        try:
            return await asyncio.wait_for(asyncio.open_connection(target, 443), 15)
        except (TimeoutError, OSError) as e:
            error = e
    raise error


def sni(hello: bytes) -> str | None:
    """The server name in a TLS ClientHello, or None if it isn't one (or has none)."""
    try:
        if len(hello) < 5 or hello[0] != 0x16:
            return None
        p = 5 + 4 + 2 + 32  # record header, handshake header, version, random
        p += 1 + hello[p]  # session id
        p += 2 + int.from_bytes(hello[p : p + 2], "big")  # cipher suites
        p += 1 + hello[p]  # compression methods
        end = p + 2 + int.from_bytes(hello[p : p + 2], "big")
        p += 2
        while p + 4 <= min(end, len(hello)):
            kind = int.from_bytes(hello[p : p + 2], "big")
            size = int.from_bytes(hello[p + 2 : p + 4], "big")
            if kind == 0:  # server_name: list length (2), type (1), name length (2), name
                n = int.from_bytes(hello[p + 7 : p + 9], "big")
                return hello[p + 9 : p + 9 + n].decode("ascii").lower()
            p += 4 + size
    except (IndexError, UnicodeDecodeError):
        return None
    return None


async def read_hello(reader: asyncio.StreamReader) -> bytes:
    """A whole TLS record (a large ClientHello can arrive in several reads)."""
    head = await reader.readexactly(5)
    size = int.from_bytes(head[3:5], "big")
    if head[0] != 0x16 or size > MAX_HELLO:
        return head
    return head + await reader.readexactly(size)


async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        writer.close()


slots = asyncio.Semaphore(MAX_CONNECTIONS)


async def handle(client_r: asyncio.StreamReader, client_w: asyncio.StreamWriter) -> None:
    async with slots:
        try:
            hello = await asyncio.wait_for(read_hello(client_r), 10)
            host = sni(hello)
            if host is None or host not in ALLOW:
                print(f"DENY {host}", flush=True)
                client_w.close()
                return
            targets = [host]
            if PUBLIC_ONLY:
                targets = await asyncio.wait_for(resolve(host), 10)
                if not targets:
                    print(f"DENY {host} (not a public address)", flush=True)
                    client_w.close()
                    return
            print(f"ALLOW {host}", flush=True)
            up_r, up_w = await connect(targets)
            up_w.write(hello)
            await up_w.drain()
            await asyncio.gather(pipe(client_r, up_w), pipe(up_r, client_w))
        except (TimeoutError, asyncio.IncompleteReadError, ConnectionError, OSError) as e:
            print(f"ERROR {type(e).__name__}", flush=True)
            client_w.close()


async def main() -> None:
    server = await asyncio.start_server(handle, "0.0.0.0", 443)
    print(f"READY {','.join(sorted(ALLOW))}", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
