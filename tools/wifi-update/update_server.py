#!/usr/bin/env python3
"""Read-only HTTP service for StackChan's Wi-Fi updates: manifest.json and the .bin files of one folder, nothing else.

Standard library only. Anyone on the home network can download the files; the signature is what the robot trusts.
"""
import argparse
import os
import re
import socket
import stat
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# The whole request path must match: no folders, no percent-encoding, no hidden files.
ALLOWED = re.compile(r"/(manifest\.json|[A-Za-z0-9][A-Za-z0-9._-]*\.bin)", re.ASCII)
RANGE = re.compile(r"bytes=(\d*)-(\d*)", re.ASCII)  # a single range
CHUNK = 64 * 1024

# Linux 6.15+: longest wait before lost data is sent again. By default it doubles up to 2 minutes, but StackChan gives
# up after 10 s without data. Python has no name for it yet.
TCP_RTO_MAX_MS = 44


def parse_range(header, size):
    """(first, last) byte to send, None for the whole file, or False if the range is outside the file."""
    match = RANGE.fullmatch(header or "")
    if not match or not (match[1] or match[2]):
        return None  # no range, or one that we do not support: HTTP allows sending everything
    if not match[1]:  # the last N bytes
        first, last = max(0, size - int(match[2])), size - 1
        return (first, last) if first <= last else False
    first, last = int(match[1]), int(match[2] or size - 1)
    if match[2] and last < first:
        return None
    return (first, min(last, size - 1)) if first < size else False


class Handler(BaseHTTPRequestHandler):
    server_version = "stackchan-updates"
    sys_version = ""
    timeout = 30  # drop stalled connections
    folder = Path()

    def setup(self):
        super().setup()
        try:
            self.connection.setsockopt(socket.IPPROTO_TCP, TCP_RTO_MAX_MS, 1000)
        except OSError:
            pass  # older kernel: works without it

    def do_GET(self):
        self.answer(body=True)

    def do_HEAD(self):
        self.answer(body=False)

    def answer(self, body):
        match = ALLOWED.fullmatch(self.path)
        if not match:
            return self.send_error(404)
        try:
            fd = os.open(self.folder / match[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            return self.send_error(404)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            os.close(fd)
            return self.send_error(404)
        with open(fd, "rb") as f:
            first, last = 0, info.st_size - 1
            # If-Range asks to compare versions, which we cannot do: send everything then
            wanted = self.headers.get("Range") if body and "If-Range" not in self.headers else None
            part = parse_range(wanted, info.st_size)
            if part is False:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{info.st_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if part:
                first, last = part
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {first}-{last}/{info.st_size}")
            else:
                self.send_response(200)
            is_json = match[1].endswith(".json")
            self.send_header("Content-Type", "application/json" if is_json else "application/octet-stream")
            self.send_header("Content-Length", str(last - first + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if body:
                self.send_part(f, first, last + 1)

    def send_part(self, f, position, end):
        f.seek(position)
        try:
            while position < end and (data := f.read(min(CHUNK, end - position))):
                self.wfile.write(data)
                position += len(data)
        except (ConnectionError, TimeoutError) as e:
            self.close_connection = True
            self.log_message('"%s" connection lost near byte %d of %d (%s)', self.path, position, end, type(e).__name__)


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if isinstance(error, (ConnectionError, TimeoutError)):
            print(f"{client_address[0]} connection lost ({type(error).__name__})", file=sys.stderr, flush=True)
        else:
            super().handle_error(request, client_address)


def make_server(folder, host, port):
    handler = type("FolderHandler", (Handler,), {"folder": Path(folder)})
    return Server((host, port), handler)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dir", type=Path, default=Path.home() / "stackchan-updates", help="default: %(default)s")
    p.add_argument("--host", default="0.0.0.0", help="address to listen on (default: %(default)s)")
    p.add_argument("--port", type=int, default=8096, help="default: %(default)s")
    args = p.parse_args()
    server = make_server(args.dir, args.host, args.port)
    print(f"Serving {args.dir} on {args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
