"""Verify the complete byte difference of two local Windows x64 builds.
Read-only. Link timestamps and the CodeView GUID are still reported, and
neither digest can substitute for the one used for package validation.
"""
import hashlib
import json
from pathlib import Path
import struct
import sys


def metadata(image):
    def get(offset, fmt):
        return struct.unpack_from("<"+fmt,image,offset)

    assert image[:2]==b"MZ"
    pe,=get(60,"I")
    assert image[pe:pe+4]==b"PE\0\0"
    cpu,n=get(pe+4,"HH")
    assert cpu==0x8664 and 0<n<=96
    optional=pe+24
    assert get(optional,"H")== (0x20B,)
    assert get(optional+108,"I")[0]>=7
    debug,size=get(optional+112+6*8,"II")
    assert size>0 and size%28==0
    table=optional+get(pe+20,"H")[0]
    sections=[get(table+40*i,"8sIIII") for i in range(n)]
    start,=[at+debug-rva for _,_,rva,count,at in sections
            if rva<=debug and debug+size<=rva+count and at+count<=len(image)]
    fields=[(pe+8,4,"coff_time")]
    for i in range(start,start+size,28):
        fields.append((i+4,4,"debug_time"))
        kind,length,rva,pos=get(i+12,"IIII")
        if kind==2:
            assert length>=24 and image[pos:pos+4]==b"RSDS" and pos+length<=len(image)
            assert any(at+rva-base==pos and base<=rva and rva+length<=base+count
                       for _,_,base,count,at in sections)
            fields.append((pos+4,16,"pdb_guid"))
    return sorted(fields)


def compare(first,second):
    a,b=first.read_bytes(),second.read_bytes()
    items=metadata(a)
    assert len(a)==len(b) and items==metadata(b)
    differences=[]
    end=0
    for pos,width,field in items:
        assert end<=pos and a[end:pos]==b[end:pos],("other bytes",end,pos)
        end=pos+width
        if a[pos:end]!=b[pos:end]:
            differences.append(dict(field=field,offset=pos,a=a[pos:end].hex(),b=b[pos:end].hex(),
                                    changed=sum(x!=y for x,y in zip(a[pos:end],b[pos:end]))))
    assert a[end:]==b[end:],"other bytes after metadata"
    return dict(first=hashlib.sha256(a).hexdigest(),second=hashlib.sha256(b).hexdigest(),
                equal=a==b,changed=sum(x["changed"] for x in differences),
                fields=differences,other_bytes_equal=True)


if __name__=="__main__":
    if not __debug__ or len(sys.argv)!=3:
        raise SystemExit("python -B experiments/pe_rebuild.py <tested.exe> <second.exe>")
    print(json.dumps(compare(Path(sys.argv[1]),Path(sys.argv[2]))))
