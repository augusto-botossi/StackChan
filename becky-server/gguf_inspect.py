#!/usr/bin/env python3
"""
gguf_inspect.py - look inside a GGUF model file and estimate how many bytes the
model has to read from memory for every generated token.

Why: on a CPU, generation speed is limited by memory bandwidth:
        tokens/second  ~  effective bandwidth  /  bytes read per token
A mixture-of-experts model reads only some of its weights per token, but not
all of them: attention, the router, shared experts and the output head are read
every time, while only a few of the routed experts are. If those always-read
parts are stored with more bits, the model is slower than its "3B active"
label suggests. This tool measures that from the file.

Pure Python 3, standard library only. Reads the header, not the weights, so it
is fast and uses almost no memory.

Usage:
    python3 gguf_inspect.py MODEL.gguf [MORE.gguf ...] [--bw 34] [--measured 15.6 7.0 ...]

    --bw        effective memory bandwidth in GB/s (default 34, measured on the Dell)
    --measured  tokens/second you measured, one number per file, in the same order
    --layer N   also list every tensor of block N (shape, format, size). Use it on a
                few blocks, e.g. --layer 0 3, to see how a hybrid model is built
    --achieved  (always printed) the bandwidth the measured speed implies, in GB/s
"""
import argparse
import os
import re
import struct
import sys
from collections import OrderedDict, defaultdict

GGML_TYPE_NAMES = {
    0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 6: "Q5_0", 7: "Q5_1", 8: "Q8_0", 9: "Q8_1",
    10: "Q2_K", 11: "Q3_K", 12: "Q4_K", 13: "Q5_K", 14: "Q6_K", 15: "Q8_K",
    16: "IQ2_XXS", 17: "IQ2_XS", 18: "IQ3_XXS", 19: "IQ1_S", 20: "IQ4_NL", 21: "IQ3_S",
    22: "IQ2_S", 23: "IQ4_XS", 24: "I8", 25: "I16", 26: "I32", 27: "I64", 28: "F64",
    29: "IQ1_M", 30: "BF16", 34: "TQ1_0", 35: "TQ2_0", 39: "MXFP4",
}
SCALAR_FMT = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?",
              10: "<Q", 11: "<q", 12: "<d"}
GIB = 1024 ** 3
MIB = 1024 ** 2


def fmt(nbytes):
    """GiB for big numbers, MiB for small ones."""
    if nbytes >= 0.1 * GIB:
        return "%.2f GiB" % (nbytes / GIB)
    return "%.1f MiB" % (nbytes / MIB)


# ----------------------------------------------------------------------------
# GGUF header parser
# ----------------------------------------------------------------------------
def _read(f, n):
    b = f.read(n)
    if len(b) != n:
        raise EOFError("unexpected end of file")
    return b


def _u32(f):
    return struct.unpack("<I", _read(f, 4))[0]


def _u64(f):
    return struct.unpack("<Q", _read(f, 8))[0]


def _string(f):
    return _read(f, _u64(f)).decode("utf-8", "replace")


def _value(f, vtype):
    if vtype in SCALAR_FMT:
        fmt = SCALAR_FMT[vtype]
        return struct.unpack(fmt, _read(f, struct.calcsize(fmt)))[0]
    if vtype == 8:
        return _string(f)
    if vtype == 9:  # array: element type, count, elements
        etype = _u32(f)
        count = _u64(f)
        if etype in SCALAR_FMT:
            f.seek(struct.calcsize(SCALAR_FMT[etype]) * count, 1)
        else:
            for _ in range(count):
                _value(f, etype)
        return ("array", count)
    raise ValueError("unknown GGUF value type %d" % vtype)


def parse_gguf(path):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if _read(f, 4) != b"GGUF":
            raise ValueError("not a GGUF file (wrong magic)")
        version = _u32(f)
        if version < 2:
            raise ValueError("GGUF version %d is not supported" % version)
        n_tensors = _u64(f)
        n_kv = _u64(f)
        kv = OrderedDict()
        for _ in range(n_kv):
            key = _string(f)
            vtype = _u32(f)
            kv[key] = _value(f, vtype)
        infos = []
        for _ in range(n_tensors):
            name = _string(f)
            n_dims = _u32(f)
            dims = [_u64(f) for _ in range(n_dims)]
            ttype = _u32(f)
            offset = _u64(f)
            infos.append((name, dims, ttype, offset))
        align = int(kv.get("general.alignment", 32)) or 32
        pos = f.tell()
        data_start = (pos + align - 1) // align * align

    # tensor size = distance to the next tensor (includes tiny alignment padding)
    order = sorted(range(len(infos)), key=lambda i: infos[i][3])
    sizes = {}
    for k, i in enumerate(order):
        start = infos[i][3]
        end = infos[order[k + 1]][3] if k + 1 < len(order) else size - data_start
        sizes[i] = end - start
    tensors = [{"name": infos[i][0], "dims": infos[i][1],
                "type": GGML_TYPE_NAMES.get(infos[i][2], "type%d" % infos[i][2]),
                "bytes": sizes[i]} for i in range(len(infos))]
    return {"version": version, "kv": kv, "tensors": tensors, "file_size": size}


# ----------------------------------------------------------------------------
# Analysis
# ----------------------------------------------------------------------------
def category(name):
    if name == "token_embd.weight":
        return "embedding table"
    if name == "output.weight":
        return "output head"
    if "_exps" in name:
        return "routed experts"
    if "_shexp" in name:
        return "shared expert"
    if "ffn_gate_inp" in name:
        return "router"
    if re.search(r"\.(attn_|ssm_|linear_attn)", name):
        return "attention / state-space"
    if re.search(r"\.ffn_", name):
        return "dense feed-forward"
    return "norms / other"


def find_kv(kv, suffix):
    for k, v in kv.items():
        if k.endswith(suffix) and isinstance(v, int):
            return v
    return None


def analyze(path):
    info = parse_gguf(path)
    kv, tensors = info["kv"], info["tensors"]
    total_experts = find_kv(kv, ".expert_count") or 0
    used_experts = find_kv(kv, ".expert_used_count") or 0
    names = {t["name"] for t in tensors}
    tied = "output.weight" not in names  # the embedding table doubles as the output head

    groups = OrderedDict()
    for cat in ["attention / state-space", "dense feed-forward", "router", "shared expert",
                "routed experts", "output head", "embedding table", "norms / other"]:
        groups[cat] = {"n": 0, "bytes": 0, "counted": 0.0, "types": defaultdict(int)}

    for t in tensors:
        cat = category(t["name"])
        g = groups[cat]
        g["n"] += 1
        g["bytes"] += t["bytes"]
        g["types"][t["type"]] += t["bytes"]
        if cat == "embedding table":
            counted = t["bytes"] if tied else 0          # only one row is read per token
        elif cat == "routed experts" and total_experts and used_experts:
            counted = t["bytes"] * used_experts / total_experts
        else:
            counted = t["bytes"]
        g["counted"] += counted

    per_token = sum(g["counted"] for g in groups.values())
    return {"path": path, "info": info, "groups": groups, "per_token": per_token,
            "experts": (used_experts, total_experts), "tied": tied}


def report(res, bw_gbs, measured=None):
    info, kv = res["info"], res["info"]["kv"]
    arch = kv.get("general.architecture", "?")
    name = kv.get("general.name", os.path.basename(res["path"]))
    print("=" * 78)
    print("%s" % os.path.basename(res["path"]))
    print("  name: %s   architecture: %s   file: %.2f GiB   tensors: %d" %
          (name, arch, info["file_size"] / GIB, len(info["tensors"])))
    used, total = res["experts"]
    if total:
        print("  experts: %d used of %d per token" % (used, total))
    if res["tied"]:
        print("  note: no separate output.weight - the embedding table is also the output head")
    print()
    print("  %-26s %7s %11s %11s   %s" % ("part", "tensors", "size", "read/token", "stored as"))
    for cat, g in res["groups"].items():
        if g["n"] == 0:
            continue
        types = ", ".join("%s %s" % (t, fmt(b)) for t, b in
                          sorted(g["types"].items(), key=lambda kv_: -kv_[1]))
        print("  %-26s %7d %11s %11s   %s" % (cat, g["n"], fmt(g["bytes"]), fmt(g["counted"]), types))
    per_token = res["per_token"]
    always = sum(g["counted"] for c, g in res["groups"].items() if c != "routed experts")
    print()
    print("  estimated read per token : %.2f GiB  (%.2f GB)" % (per_token / GIB, per_token / 1e9))
    print("    of which always read   : %.2f GiB (everything except the routed experts)" % (always / GIB))
    predicted = bw_gbs * 1e9 / per_token if per_token else 0
    line = "  predicted at %g GB/s      : %.1f tok/s" % (bw_gbs, predicted)
    if measured:
        line += "   (measured %.1f -> %.0f%% of prediction)" % (measured, 100 * measured / predicted)
    print(line)
    if measured:
        print("  bandwidth the measured speed implies: %.1f GB/s" % (measured * per_token / 1e9))
    print()
    return {"file": os.path.basename(res["path"]), "gib": info["file_size"] / GIB,
            "per_token_gib": per_token / GIB, "predicted": predicted, "measured": measured,
            "achieved": (measured * per_token / 1e9) if measured else None}


def list_layers(res, layers):
    tensors = res["info"]["tensors"]
    for n in layers:
        prefix = "blk.%d." % n
        rows = [t for t in tensors if t["name"].startswith(prefix)]
        print("  --- block %d: %d tensors ---" % (n, len(rows)))
        for t in rows:
            print("  %-34s %-8s %-22s %s" % (t["name"][len(prefix):], t["type"],
                                             "x".join(str(d) for d in t["dims"]), fmt(t["bytes"])))
        print()


def main():
    ap = argparse.ArgumentParser(description="Inspect GGUF model files")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--bw", type=float, default=34.0, help="effective memory bandwidth, GB/s")
    ap.add_argument("--measured", type=float, nargs="*", default=[],
                    help="measured tok/s, one per file in order")
    ap.add_argument("--layer", type=int, nargs="*", default=[],
                    help="also list the tensors of these block numbers")
    args = ap.parse_args()

    rows = []
    for i, path in enumerate(args.files):
        try:
            res = analyze(path)
        except Exception as exc:
            print("%s: %s" % (path, exc), file=sys.stderr)
            continue
        measured = args.measured[i] if i < len(args.measured) else None
        rows.append(report(res, args.bw, measured))
        if args.layer:
            list_layers(res, args.layer)

    if len(rows) > 1:
        print("=" * 78)
        print("%-40s %6s %9s %9s %9s %9s" % ("file", "GiB", "GiB/token", "predicted", "measured", "GB/s used"))
        for r in rows:
            print("%-40s %6.2f %9.2f %9.1f %9s %9s" % (r["file"][:40], r["gib"], r["per_token_gib"],
                                                     r["predicted"],
                                                     "%.1f" % r["measured"] if r["measured"] else "-",
                                                     "%.1f" % r["achieved"] if r["achieved"] else "-"))
        print("(prediction = bandwidth / bytes read per token; a big gap means something other than")
        print(" memory bandwidth is limiting the model)")


if __name__ == "__main__":
    main()
