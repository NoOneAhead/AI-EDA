"""Compare Windows x64 rebuilds, masking only linker timestamps and PDB GUIDs."""
import argparse
import hashlib
import struct
from pathlib import Path

from common_024 import save


def digest(data):
    return hashlib.sha256(data).hexdigest()


def normalize(data):
    b = bytearray(data)
    ranges = []

    def word(at):
        return struct.unpack_from("<H", data, at)[0]

    def dword(at):
        return struct.unpack_from("<I", data, at)[0]

    def mask(start, size, kind):
        assert 0 <= start < start + size <= len(b)
        ranges.append(dict(at=start, size=size, field=kind))
        b[start:start + size] = bytes(size)

    pe = dword(60)
    assert data[:2] == b"MZ" and data[pe:pe+6] == b"PE\0\0\x64\x86"
    opt = pe + 24
    assert word(opt) == 0x20B and dword(opt + 108) >= 7
    section = opt + word(pe + 20)
    sections = {}
    for i in range(word(pe+6)):
        h = section + i * 40
        name = data[h:h+8].rstrip(b"\0").decode("ascii")
        assert name not in sections
        sections[name] = dword(h+12), dword(h+16), dword(h+20)
    text = sections[".text"]
    rva, length, raw = sections[".rdata"]

    def offset(addr, size):
        assert rva <= addr and addr + size <= rva + length
        return raw + addr - rva

    mask(pe+8, 4, "COFF.TimeDateStamp")
    debug = opt + 112 + 6 * 8
    size = dword(debug+4)
    assert 0 < size <= 28*32 and size % 28 == 0
    table = offset(dword(debug), size)
    for h in range(table, table+size, 28):
        mask(h+4, 4, "Debug.TimeDateStamp")
        if dword(h+12) == 2:
            n = dword(h+16)
            at = offset(dword(h+20), n)
            assert n >= 24 and dword(h+24) == at and data[at:at+4] == b"RSDS"
            mask(at+4, 16, "CodeView.GUID")
    return dict(sha256=digest(data), length=len(data), normalized=digest(b),
                code=digest(data[text[2]:text[2]+text[1]]), fields=ranges)


def compare(a,b):
    records = [normalize(x) for x in (a,b)]
    for field in ("length", "code", "fields", "normalized"):
        assert records[0][field] == records[1][field], field
    return dict(shipping=records[0], rebuild=records[1],
                different_bytes=sum(x != y for x,y in zip(a,b)),
                identical=a==b, scope="PE content equality except the reported metadata. No signing or source trust claim.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for arg in ("shipping", "rebuild", "out"):
        parser.add_argument("--"+arg,type=Path,required=True)
    args = parser.parse_args()
    if not __debug__ or args.out.exists():
        raise SystemExit("requires assertions and a fresh output path")
    a, b = args.shipping.read_bytes(), args.rebuild.read_bytes()
    result = compare(a,b)
    # A byte change outside allowlisted metadata must fail, even for an otherwise identical PE.
    for index in (len(a)//2, len(a)-1):
        bad = bytearray(a)
        bad[index] ^= 1
        try:
            compare(a, bad)
        except AssertionError:
            continue
        raise AssertionError("accepted nonmetadata mutation")
    result["rejected"] = 2
    save(args.out,result)
    print(result["different_bytes"],result["shipping"]["code"])
