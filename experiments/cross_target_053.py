"""Check two deliveries and preserve all receipt drift outside their file table."""
import argparse
from pathlib import Path
from common_024 import read, sha, save
from contract_051 import need


def compare(a, b):
    left, right = (read(x / "receipt.json") for x in (a, b))
    need(left["entries"] and left["entries"] == right["entries"], "different deliverables")
    for name, expected in left["entries"].items():
        for folder in (a, b):
            item = folder / name
            need(item.resolve().is_relative_to(folder.resolve()) and sha(item) == expected,
                 "bad delivery hash")
    deltas = []

    def walk(x, y, path):
        need(type(x) is type(y), "value type")
        if isinstance(x, dict):
            need(x.keys() == y.keys(), "field mismatch")
            for k in x:
                walk(x[k], y[k], path + "/" + k)
        elif isinstance(x, list):
            for i, (u,v) in enumerate(zip(x,y,strict=True)):
                walk(u,v,path + "/" + str(i))
        elif x != y:
            need(path.startswith("/earlier_attempts/") and isinstance(x,float)
                 and path.endswith(("/screen/high_margin_ns","/screen/rise_margin_ns"))
                 and (x>=0)==(y>=0) and abs(x-y)<1e-10,
                 "material receipt mismatch " + path)
            deltas.append(dict(path=path, first_ns=x, second_ns=y, absolute_ns=abs(x-y)))
    walk(left,right,"")
    return dict(
        board=left["board"],revision=left["revision"],
        receipts=[sha(x/"receipt.json") for x in (a,b)],
        identical_entries=left["entries"],differences=deltas,
        scope="Two builds of one public input. Separate from the Windows acceptance run.",
        measured=False,qualified=False,
    )


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("first","second","out"):
        p.add_argument("--"+name, type=Path, required=True)
    args=p.parse_args()
    need(not args.out.exists(),"fresh comparison")
    result=compare(args.first,args.second)
    save(args.out,result)
    print(result["revision"],len(result["identical_entries"]),len(result["differences"]))
