"""Recording HTTP forward proxy (KI-011 verification fixture).

A minimal forward proxy: Chromium is pointed at it via the launch ``proxy``
option. Plain-HTTP requests arrive in absolute-form; the proxy rewrites the
request line to origin-form, relays the exchange to the real origin, and pipes
the response back. Every relayed request-target is recorded so a test can
assert that browser traffic actually traversed the configured upstream (the
property a real Burp upstream needs from ``browser.proxy``). HTTPS arrives as
CONNECT tunnels and is piped through opaquely (no TLS interception).

Out of scope (not needed for the verification): TLS interception, proxy
authentication, keep-alive connection reuse (each relayed exchange uses its own
origin connection).
"""

from __future__ import annotations

import asyncio
from urllib.parse import urlsplit


class RecordingForwardProxy:
    """asyncio forward proxy that records every relayed request-target."""

    def __init__(self) -> None:
        self.relayed: list[str] = []
        self._server: asyncio.Server | None = None
        self.port = 0

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    @property
    def server_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = await reader.read(4096)
                if not chunk:
                    return
                head += chunk
            head_part, _, body_part = head.partition(b"\r\n\r\n")
            lines = head_part.split(b"\r\n")
            method, target, version = lines[0].split(b" ", 2)

            if method == b"CONNECT":
                # TLS tunnel: relay opaquely to the authority
                hostname, _, port_s = target.decode().rpartition(":")
                self.relayed.append(f"CONNECT {hostname}:{port_s}")
                upstream_r, upstream_w = await asyncio.open_connection(hostname, int(port_s))
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
                await asyncio.gather(self._pipe(reader, upstream_w),
                                     self._pipe(upstream_r, writer))
                return

            if target.startswith(b"http://") or target.startswith(b"https://"):
                # absolute-form (forward proxy): rewrite to origin-form
                parts = urlsplit(target.decode())
                host = parts.hostname or "127.0.0.1"
                port = parts.port or (443 if parts.scheme == "https" else 80)
                origin_target = parts.path or "/"
                if parts.query:
                    origin_target += f"?{parts.query}"
                lines[0] = b" ".join([method, origin_target.encode(), version])
                # force connection-close semantics: every request is relayed on
                # its own origin connection and the client connection is closed
                # after the response, so each subsequent browser request arrives
                # as a fresh head and is recorded individually (no opaque
                # keep-alive piping)
                rewritten = [lines[0], b"Connection: close"]
                for line in lines[1:]:
                    name = line.split(b":", 1)[0].strip().lower()
                    if name not in (b"connection", b"proxy-connection", b"keep-alive"):
                        rewritten.append(line)
                lines = rewritten
                self.relayed.append(f"{method.decode()} http://{host}:{port}{origin_target}")
                upstream_r, upstream_w = await asyncio.open_connection(host, port)
            else:
                return  # origin-form is not a forward-proxy request: refuse

            upstream_w.write(b"\r\n".join(lines) + b"\r\n\r\n" + body_part)
            await upstream_w.drain()
            await asyncio.gather(self._pipe(reader, upstream_w),
                                 self._pipe(upstream_r, writer))
        except (ConnectionError, asyncio.IncompleteReadError, ValueError, OSError):
            pass  # browser aborted the exchange; nothing to verify
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except (ConnectionError, RuntimeError):
                pass

    async def _pipe(self, src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
        try:
            while chunk := await src.read(65536):
                dst.write(chunk)
                await dst.drain()
        except (ConnectionError, RuntimeError):
            pass
        finally:
            if dst.can_write_eof():
                try:
                    dst.write_eof()
                except (ConnectionError, RuntimeError, NotImplementedError):
                    pass
