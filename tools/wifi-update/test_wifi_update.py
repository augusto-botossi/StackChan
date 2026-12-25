"""Run: python3 -m unittest -v test_wifi_update (in this folder)."""
import hashlib
import http.client
import json
import os
import socket
import struct
import tempfile
import threading
import time
import unittest
import zlib
from pathlib import Path

import publish_update as pub
import update_server

SLOT = 0x4F0000


def make_image(project=b"stack-chan", elf=b"\x11" * 32, key=b"\x22" * 776):
    """A fake signed image: right structure, but no real RSA signature."""
    desc = struct.pack("<II8s32s32s16s16s32s32s80s", 0xABCD5432, 0, b"", b"1.6.2", project, b"12:34:56",
                       b"Dec 25 2026", b"v6.1.1", elf, b"")
    image = (b"\xe9" + bytes(31) + desc).ljust(2 * 4096, b"\xff")
    block = b"\xe7\x02\0\0" + hashlib.sha256(image).digest() + key + bytes(384)
    block += struct.pack("<I", zlib.crc32(block)) + bytes(16)
    return image + block.ljust(4096, b"\xff")


class PublishTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.out = self.dir / "out"

    def publish(self, data, **kwargs):
        image = self.dir / "stack-chan.bin"
        image.write_bytes(data)
        return pub.publish(image, self.out, kwargs.pop("max_size", SLOT), **kwargs)

    def assert_rejected(self, text, data, **kwargs):
        with self.assertRaisesRegex(pub.PublishError, text):
            self.publish(data, **kwargs)

    def test_good_image(self):
        data = make_image()
        self.publish(data)
        manifest = json.loads((self.out / "manifest.json").read_text())
        self.assertEqual(manifest["file"], "stack-chan-1111111111111111.bin")
        self.assertEqual((self.out / manifest["file"]).read_bytes(), data)
        self.assertEqual(manifest["size"], len(data))
        self.assertEqual(manifest["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(manifest["elf_sha256"], "11" * 32)
        self.assertEqual(manifest["built"], "Dec 25 2026 12:34:56")
        self.assertEqual(len(list(self.out.iterdir())), 2)  # no temporary files left

    def test_rejected_images(self):
        good = make_image()
        self.assert_rejected("not signed", good[:-4096])
        self.assert_rejected("another image", good[:5000] + b"\0" + good[5001:])
        self.assert_rejected("block is damaged", good[:-4096 + 100] + b"\0" + good[-4096 + 101:])
        self.assert_rejected("the project is", make_image(project=b"other"))
        self.assert_rejected("not an ESP32", b"hello")
        self.assert_rejected("do not fit", good, max_size=len(good) - 1)
        self.assertFalse(self.out.exists())

    def test_failure_keeps_last_update(self):
        self.publish(make_image())
        before = (self.out / "manifest.json").read_bytes()
        self.assert_rejected("another key", make_image(elf=b"\x33" * 32, key=b"\x44" * 776))
        self.assertEqual((self.out / "manifest.json").read_bytes(), before)
        self.publish(make_image(elf=b"\x33" * 32, key=b"\x44" * 776), allow_new_key=True)

    def test_changed_assets_warn(self):
        assets = self.dir / "generated_assets.bin"
        assets.write_bytes(b"1")
        self.assertEqual(self.publish(make_image(), assets=assets)[1], [])
        assets.write_bytes(b"2")
        self.assertIn("USB", self.publish(make_image(), assets=assets)[1][0])

    def test_slot_size_of_this_repo(self):
        self.assertEqual(pub.slot_size(pub.FIRMWARE / "partitions.csv"), SLOT)


class ServerTest(unittest.TestCase):
    data = b"".join(i.to_bytes(4, "big") for i in range(25000))  # 100000 bytes, every position different

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        (Path(tmp.name) / "secret.bin").write_bytes(b"secret")
        self.dir = Path(tmp.name) / "updates"
        self.dir.mkdir()
        (self.dir / "manifest.json").write_text("{}")
        (self.dir / "fw-1.bin").write_bytes(self.data)
        (self.dir / "notes.txt").write_text("no")
        (self.dir / ".tmp-1.bin").write_text("no")
        (self.dir / "folder.bin").mkdir()
        os.symlink("../secret.bin", self.dir / "link.bin")
        os.mkfifo(self.dir / "pipe.bin")
        self.log = []
        original_log = update_server.Handler.log_message
        self.addCleanup(setattr, update_server.Handler, "log_message", original_log)
        update_server.Handler.log_message = lambda handler, text, *args: self.log.append(text % args)
        self.server = update_server.make_server(self.dir, "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, method="GET", **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(conn.close)
        conn.request(method, path, headers={k.replace("_", "-"): v for k, v in headers.items()})
        response = conn.getresponse()
        return response.status, response.read(), response

    def test_served_files(self):
        self.assertEqual(self.request("/manifest.json")[:2], (200, b"{}"))
        status, body, response = self.request("/fw-1.bin")
        self.assertEqual((status, len(body), response.headers["Content-Length"]), (200, 100000, "100000"))
        self.assertEqual(self.request("/fw-1.bin", "HEAD")[:2], (200, b""))

    def test_everything_else_is_404(self):
        for path in ("/", "/missing.bin", "/notes.txt", "/.tmp-1.bin", "/folder.bin", "/link.bin", "/pipe.bin",
                     "/../secret.bin", "/..%2fsecret.bin", "/%2e%2e/secret.bin", "//etc/passwd", "/..\\secret.bin",
                     "/manifest.json?x=1", "/updates/../../secret.bin"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 404)

    def test_ranges(self):
        for header, first, last in (("bytes=0-", 0, 99999), ("bytes=40960-", 40960, 99999), ("bytes=5-9", 5, 9),
                                    ("bytes=99999-", 99999, 99999), ("bytes=90000-999999", 90000, 99999),
                                    ("bytes=-100", 99900, 99999)):
            with self.subTest(header=header):
                status, body, response = self.request("/fw-1.bin", Range=header)
                self.assertEqual((status, body), (206, self.data[first:last + 1]))
                self.assertEqual(response.headers["Content-Range"], f"bytes {first}-{last}/100000")
                self.assertEqual(response.headers["Content-Length"], str(last - first + 1))

    def test_ranges_outside_the_file(self):
        for header in ("bytes=100000-", "bytes=200000-200001", "bytes=-0"):
            with self.subTest(header=header):
                status, body, response = self.request("/fw-1.bin", Range=header)
                self.assertEqual((status, body, response.headers["Content-Range"]), (416, b"", "bytes */100000"))

    def test_unsupported_ranges_send_everything(self):
        for header in ("bytes=0-1,5-6", "bytes=-", "bytes=9-5", "bytes=a-b", "lines=1-2", "bytes= 5-", ""):
            with self.subTest(header=header):
                status, body, response = self.request("/fw-1.bin", Range=header)
                self.assertEqual((status, len(body), response.headers["Content-Range"]), (200, 100000, None))
        self.assertEqual(self.request("/fw-1.bin", Range="bytes=5-", If_Range='"x"')[0], 200)
        self.assertEqual(self.request("/fw-1.bin", "HEAD", Range="bytes=5-")[0], 200)

    def raw_get(self, path, count):
        """Read count bytes of the body, then hang up while the server is still sending."""
        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        sock.connect(("127.0.0.1", self.server.server_port))
        sock.sendall(f"GET {path} HTTP/1.0\r\n\r\n".encode())
        with sock, sock.makefile("rb") as f:
            while f.readline().strip():
                pass
            return f.read(count)

    def test_resume_after_a_cut_and_a_new_build(self):
        old, new = os.urandom(8_000_000), os.urandom(8_000_000)
        (self.dir / "fw-old.bin").write_bytes(old)
        got = self.raw_get("/fw-old.bin", 40960)
        # another build is published in the meantime: the old file stays, so the download can still be completed
        pub.write_atomic(self.dir / "fw-new.bin", new)
        pub.write_atomic(self.dir / "manifest.json", b'{"file": "fw-new.bin"}')
        status, rest, _ = self.request("/fw-old.bin", Range=f"bytes={len(got)}-")
        self.assertEqual(status, 206)
        self.assertEqual(hashlib.sha256(got + rest).digest(), hashlib.sha256(old).digest())
        self.assertIn(b"fw-new", self.request("/manifest.json")[1])

        deadline = time.monotonic() + 5
        while not (lost := [line for line in self.log if "connection lost" in line]) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(len(lost), 1)
        self.assertNotIn("\n", lost[0])

    def test_file_replaced_during_a_download(self):
        """The open download keeps the old bytes; only a resume would see the new file (the robot's sha256 rejects it)."""
        old = os.urandom(8_000_000)
        (self.dir / "fw-2.bin").write_bytes(old)
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("GET", "/fw-2.bin")
        response = conn.getresponse()
        start = response.read(4096)
        pub.write_atomic(self.dir / "fw-2.bin", os.urandom(8_000_000))
        self.assertEqual(start + response.read(), old)

    def test_no_writing(self):
        for method in ("POST", "PUT", "DELETE"):
            self.assertEqual(self.request("/manifest.json", method)[0], 501)


if __name__ == "__main__":
    unittest.main()
