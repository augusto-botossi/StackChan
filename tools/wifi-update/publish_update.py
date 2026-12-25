#!/usr/bin/env python3
"""Publish a signed StackChan firmware build, so that the robot can install it over Wi-Fi.

Checks build/stack-chan.bin (StackChan firmware, signed, fits the slot), then writes the .bin and after it the manifest
to ~/stackchan-updates. Both writes are atomic: the robot never sees half a file. Standard library only.
"""
import argparse
import csv
import hashlib
import json
import os
import struct
import sys
import tempfile
import zlib
from pathlib import Path

FIRMWARE = Path(__file__).resolve().parents[2] / "firmware"
PROJECT = "stack-chan"
SECTOR = 4096           # the signature block fills the last flash sector of a signed file
RSA_BLOCK_BYTES = 1216  # ESP-IDF Secure Boot v2 signature block, RSA-3072
APP_DESC_OFFSET = 32    # image header (24) + first segment header (8)


class PublishError(Exception):
    pass


def slot_size(partitions_csv):
    """Size of the smaller OTA slot."""
    sizes = []
    with open(partitions_csv, encoding="utf-8") as f:
        for row in csv.reader(line for line in f if not line.startswith("#")):
            if len(row) > 4 and row[2].strip().startswith("ota_"):
                sizes.append(int(row[4].strip(), 0))
    if len(sizes) < 2:
        raise PublishError(f"{partitions_csv} does not have two OTA slots")
    return min(sizes)


def c_string(raw):
    return raw.split(b"\0", 1)[0].decode("ascii", "replace")


def read_app_info(data):
    desc = data[APP_DESC_OFFSET:APP_DESC_OFFSET + 256]
    if len(desc) < 256 or data[0] != 0xE9 or struct.unpack_from("<I", desc)[0] != 0xABCD5432:
        raise PublishError("this is not an ESP32 application image")
    project = c_string(desc[48:80])
    if project != PROJECT:
        raise PublishError(f"the project is '{project}', expected '{PROJECT}'")
    return {"project": project, "built": f"{c_string(desc[96:112])} {c_string(desc[80:96])}",
            "elf_sha256": desc[144:176].hex()}


def check_signature(data):
    """Check the signature block and that it belongs to this image. Returns the SHA-256 of the public key.

    The RSA signature itself is checked by the build (espsecure) and by the robot, not here.
    """
    block = data[-SECTOR:][:RSA_BLOCK_BYTES]
    if len(data) % SECTOR or len(data) <= SECTOR or block[:2] != b"\xe7\x02":
        raise PublishError("the file is not signed with an RSA key (see README.md, step 2)")
    if struct.unpack_from("<I", block, 1196)[0] != zlib.crc32(block[:1196]):
        raise PublishError("the signature block is damaged")
    if block[4:36] != hashlib.sha256(data[:-SECTOR]).digest():
        raise PublishError("the signature is for another image")
    return hashlib.sha256(block[36:812]).hexdigest()


def write_atomic(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def publish(image, out, max_size, assets=None, allow_new_key=False):
    """Returns (manifest, warnings)."""
    data = Path(image).read_bytes()
    info = read_app_info(data)
    key = check_signature(data)
    if len(data) > max_size:
        raise PublishError(f"{len(data)} bytes do not fit the slot of {max_size} bytes")

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    previous = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    if previous.get("key_sha256", key) != key and not allow_new_key:
        raise PublishError("signed with another key than the last update: the robot would reject it. After flashing "
                           "a build with the new key by USB, use --allow-new-key")

    warnings = []
    assets_sha256 = hashlib.sha256(Path(assets).read_bytes()).hexdigest() if assets and Path(assets).exists() else ""
    if previous.get("assets_sha256", assets_sha256) != assets_sha256:
        warnings.append("generated_assets.bin changed since the last update. Wi-Fi updates do not include it: "
                        "flash this build by USB to install the new assets.")

    manifest = {
        "project": info["project"],
        "file": f"{PROJECT}-{info['elf_sha256'][:16]}.bin",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "elf_sha256": info["elf_sha256"],
        "built": info["built"],
        "key_sha256": key,
        "assets_sha256": assets_sha256,
    }
    write_atomic(out / manifest["file"], data)
    write_atomic(manifest_path, json.dumps(manifest, indent=2).encode() + b"\n")
    return manifest, warnings


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--build", type=Path, default=FIRMWARE / "build", help="build folder (default: %(default)s)")
    p.add_argument("--out", type=Path, default=Path.home() / "stackchan-updates", help="default: %(default)s")
    p.add_argument("--partitions", type=Path, default=FIRMWARE / "partitions.csv", help="default: %(default)s")
    p.add_argument("--allow-new-key", action="store_true", help="accept another signing key than the last update")
    args = p.parse_args()
    try:
        manifest, warnings = publish(args.build / f"{PROJECT}.bin", args.out, slot_size(args.partitions),
                                     args.build / "generated_assets.bin", args.allow_new_key)
    except (PublishError, OSError, ValueError) as e:
        sys.exit(f"NOT published: {e}")
    print(f"Published {manifest['file']} ({manifest['size']} bytes, built {manifest['built']}) to {args.out}")
    for warning in warnings:
        print(f"WARNING: {warning}")


if __name__ == "__main__":
    main()
