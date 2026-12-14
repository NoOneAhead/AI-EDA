"""Check whether MSVC relinking changed any byte outside COFF time stamps or the PDB ID."""

from common_024 import Path, OUT, sha, save
from struct import unpack_from


def normalized(path):
    b = bytearray(path.read_bytes())

    def u(offset):
        return unpack_from("<I", b, offset)[0]

    pe = u(60)
    assert b[pe : pe + 6] == b"PE\0\0\x64\x86"
    header = pe + 24
    assert unpack_from("<H", b, header)[0] == 0x20B
    stamp = b[pe + 8 : pe + 12]
    b[pe + 8 : pe + 12] = bytes(4)
    n = unpack_from("<H", b, pe + 6)[0]
    s0 = header + unpack_from("<H", b, pe + 20)[0]
    rva, length = unpack_from("<II", b, header + 112 + 6 * 8)
    assert length % 28 == 0 and length > 0
    entries = []
    for pos in range(s0, s0 + n * 40, 40):
        addr = u(pos + 12)
        if not addr <= rva < addr + u(pos + 16):
            continue
        start = u(pos + 20) + rva - addr
        for i in range(start, start + length, 28):
            assert b[i + 4 : i + 8] == stamp
            b[i + 4 : i + 8] = bytes(4)
            entries.append(u(i + 12))
            if u(i + 12) == 2:
                rsds = u(i + 24)
                assert b[rsds : rsds + 4] == b"RSDS"
                b[rsds + 4 : rsds + 20] = bytes(16)
    assert 2 in entries
    return b


def compare():
    a = Path("build/s24/sealed.exe")
    b = Path("target/release/aieda.exe")
    assert normalized(a) == normalized(b)
    save(
        OUT / "relink.json",
        dict(
            release=sha(a),
            relinked=sha(b),
            different_bytes=sum(x != y for x, y in zip(a.read_bytes(), b.read_bytes())),
            scope="byte identical except COFF/IMAGE_DEBUG_DIRECTORY timestamps and CodeView RSDS GUID",
        ),
    )


if __name__ == "__main__":
    compare()
