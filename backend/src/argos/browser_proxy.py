"""The only way out of the agent browser: a loopback proxy that connects to public
addresses alone. Chromium sends every request here (redirects, WebSockets and
subresources too), and the address that was checked is the one connected to, so neither
a redirect nor a DNS answer that changes can reach this Mac or the local network."""

import asyncio
import contextlib
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

MAX_HEAD = 64 * 1024

Resolve = Callable[[str, int], Awaitable[list[str]]]


async def resolve(host: str, port: int) -> list[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in found]


def public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    mapped = getattr(ip, "ipv4_mapped", None)
    ip = mapped or ip
    return ip.is_global and not ip.is_multicast


class PublicProxy:
    def __init__(self, resolve: Resolve = resolve, allowed: Callable[[str], bool] = public) -> None:
        self.resolve = resolve
        self.allowed = allowed
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    async def start(self) -> str:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0, limit=MAX_HEAD)
        return f"http://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            for task in list(self._tasks):
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._server = None

    async def _open(
        self, host: str, port: int
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        addresses = await self.resolve(host, port)
        if not addresses or not all(self.allowed(a) for a in addresses):
            raise PermissionError(host)
        return await asyncio.open_connection(addresses[0], port)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._tasks.add(task)
        upstream: asyncio.StreamWriter | None = None
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            line, _, rest = head.partition(b"\r\n")
            method, target, version = line.decode("latin-1").split(" ", 2)
            tunnel = method == "CONNECT"
            url = urlsplit(f"//{target}" if tunnel else target)
            if not url.hostname or (not tunnel and url.scheme != "http"):
                raise ValueError(target)
            answer, upstream = await self._open(url.hostname, url.port or (443 if tunnel else 80))
            if tunnel:
                writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            else:  # one request per connection: the next one is checked again
                path = (url.path or "/") + (f"?{url.query}" if url.query else "")
                headers = [
                    h
                    for h in rest.split(b"\r\n")
                    if h and not h.lower().startswith((b"connection:", b"proxy-"))
                ]
                lines = [f"{method} {path} {version}".encode("latin-1"), *headers]
                upstream.write(b"\r\n".join([*lines, b"Connection: close", b"", b""]))
            await asyncio.gather(_pipe(reader, upstream), _pipe(answer, writer))
        except PermissionError:
            why = b"Argos blocked this address: only public websites can be opened."
            head = b"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain\r\nContent-Length: %d"
            writer.write(head % len(why) + b"\r\nConnection: close\r\n\r\n" + why)
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
        finally:
            self._tasks.discard(task)
            for w in (writer, upstream):
                if w is not None:
                    w.close()


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    # uvloop raises RuntimeError when the other side already closed the connection.
    with contextlib.suppress(OSError, RuntimeError):
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    with contextlib.suppress(OSError, RuntimeError):
        writer.write_eof()
