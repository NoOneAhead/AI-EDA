"""Replay the complete public brief set through CLI and MCP, offline.

Only the oracle maps a requirement to an earlier structured input. The
compiler sees the text, outline and layer count. No fixture IDs reach Rust.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
import time

from common_024 import EXE, enc, read, run, save, sha
from cam_022 import verify

PUBLIC=Path('examples/acceptance/public.json')
CASES={1:"analog",2:"mcu",3:"precision",4:"buck38",5:"usb-return",6:"can485",9:"bga",11:"memory",15:"integrated",12:"drive"}


def tokenizer():
    # No lazy downloads from validation jobs.
    root=Path("build/token-data").resolve()
    f=root/"fb374d419588a4632f3f557e76b4b70aebbca790"
    if not f.is_file() or sha(f)!="446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d":
        return None
    os.environ["TIKTOKEN_CACHE_DIR"]=str(root)
    import tiktoken
    return tiktoken.get_encoding("o200k_base")


def call(exe, q, out, *, wire=None):
    data=enc(q)
    stats=dict(input_bytes=len(data))
    start=time.perf_counter()
    done=threading.Event()
    def sample(pid):
        import psutil
        try:
            proc=psutil.Process(pid)
            while not done.is_set():
                info=proc.memory_info()
                stats["peak_rss_sampled"]=max(stats.get("peak_rss_sampled",0),getattr(info,"peak_wset",info.rss))
                cpu=proc.cpu_times()
                stats["cpu_s_sampled"]=cpu.user+cpu.system
                done.wait(.025)
        except (psutil.NoSuchProcess,psutil.AccessDenied):
            pass
    args=[exe,"hdi","-"]
    if out is not None:
        args.extend(["--out",out])
    with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as proc:
        t=threading.Thread(target=sample,args=(proc.pid,))
        t.start()
        try:
            reply,stderr=proc.communicate(input=data,timeout=1800)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise
        finally:
            done.set()
            t.join()
        if wire is not None:
            wire.extend([data.decode(), reply.decode()])
        assert proc.returncode==0,(reply[:360],stderr[:360])
    duration=time.perf_counter()-start
    stats.update(seconds=duration,output_bytes=len(reply))
    if "cpu_s_sampled" in stats:
        stats["equivalent_cores_sampled"]=stats["cpu_s_sampled"]/duration
    return json.loads(reply),stats


def mcp(exe,query,bpe):
    msg=enc(dict(jsonrpc="2.0",id=1,method="tools/call",
                 params=dict(name="inspect",arguments=dict(topic="hdi",query=query))))+b"\n"
    start=time.perf_counter()
    raw=subprocess.check_output([exe,"mcp"],input=msg,timeout=1800)
    r=json.loads(raw)["result"]
    assert not r["isError"],str(r)[:250]
    v=json.loads(r["content"][0]["text"])
    sizes=dict(input_bytes=len(msg),reply_bytes=len(raw),cold_ms=(time.perf_counter()-start)*1000)
    if bpe:
        sizes.update(input_tokens=len(bpe.encode_ordinary(msg.decode())),reply_tokens=len(bpe.encode_ordinary(raw.decode())))
    return v,sizes


def brief(x):
    return dict(op="hardware_brief",text=x["requirement"],size_mm=x["size_mm"],layers=x["layers"])


def compile_all(directory):
    rows={}
    for x in read(PUBLIC)["projects"]:
        q=brief(x)
        n=x["id"]
        v=run(dict(q,stage="compile"),strict=False)
        if n not in CASES:
            assert "E_UNSUPPORTED" in v.get("error",""),(n,v)
            rows[n]=dict(status="UNSUPPORTED",error=v["error"])
            continue
        expected=read(f"examples/acceptance/{CASES[n]}.json")
        expected.pop("detail",None)
        assert v["spec"]==expected and v["ok"] and v["acceptance"]=="unknown",(n,v)
        assert not v["qualified"] and not v["measured"]
        denied={}
        for key,change in dict(extra=dict(text=q["text"]+"工作温度至200℃。"),width=dict(size_mm=[45.0001,40]),
                               seed=dict(routes=[]),stage=dict(stage="release"),identity=dict(id=n)).items():
            bad=run({**q,"stage":"compile",**change},strict=False)
            assert "error" in bad,(key,bad)
            denied[key]=bad["error"]
        # New dimensions must change the compiled source, without changing any electrical goal.
        other=run(dict(q,stage="compile",size_mm=[53.6,34.4]))
        assert other["spec_sha256"]!=v["spec_sha256"] and other["engine"]==v["engine"]
        if n in (4,15,12):
            assert other["spec"]["size_mm"]==[53.6,34.4]
        elif n==2:
            assert other["spec"]["board"]["size"]==["53.6mm","34.4mm"]
        else:
            assert other["spec"]["size_um"]==[53600,34400]
        rows[n]=dict(status="COMPILED",operation=v["engine"],spec=v["spec_sha256"],denied=denied)
        save(directory/str(n)/"compile.json",v)
    return rows


def variant_checks(directory):
    tests=[
        (1,"5 V ±5% 供电","5000mV +/- 5% 输入"),
        (3,"四路 0 至 2.5 V","4路0V~2500mV"),
        (4,"5 V 1 A 和 3.3 V 0.8 A","5000mV1000mA 与 3300mV800mA"),
        (5,"D+/D− 目标差分 90 Ω ±10%","差分阻抗 0.09 kΩ +/-10%"),
        (6,"半双工 RS-485 1 Mbit/s","半双工 RS485 1000 kbps"),
        (11,"字节内 DQ 与 DQS 飞行时间差 ≤25 ps","字节内DQ与DQS时延差<=0.025ns"),
        (12,"20 kHz","20000 Hz"),
        (15,"1 Mbit/s CAN","1000 kbps CAN"),
        (9,"球距 ≤0.8 mm","球距不超过800µm"),
    ]
    result=[]
    projects={x["id"]:x for x in read(PUBLIC)["projects"]}
    for n,old,new in tests:
        q=brief(projects[n])
        assert old in q["text"]
        q["text"]="；".join(reversed(q["text"].replace(old,new).rstrip("。").split("。")))
        v=run(dict(q,stage="compile"))
        ref=read(directory/str(n)/"compile.json")["spec"]
        assert v["spec_sha256"]==read(directory/str(n)/"compile.json")["spec_sha256"]
        # Unit conversion by binary64 multiplication may round one ULP
        # differently from decimal parsing. Preserve both hashes and the error.
        from math import ulp
        from copy import deepcopy
        spec=deepcopy(v["spec"])
        error=[]
        for row,expected in zip(spec.get("outputs",[]),ref.get("outputs",[]),strict=True):
            for key in ("voltage_v","rated_a"):
                diff=abs(row[key]-expected[key])/ulp(expected[key])
                assert diff<=1,(key,row,expected)
                error.append(diff)
                row[key]=expected[key]
        assert spec==ref
        result.append(dict(request=q,spec=v["spec_sha256"],source=read(directory/str(n)/"compile.json")["spec_sha256"],
                           output_max_ulp=max(error,default=0)))
    return result


def execute(directory, n, bpe):
    x=next(row for row in read(PUBLIC)["projects"] if row["id"]==n)
    q=dict(brief(x),stage="review")
    work=directory/str(n)
    work.mkdir(parents=True,exist_ok=True)
    folder=work/"review"
    reply,stats=call(EXE,dict(q,detail=True),folder)
    save(work/"review.json",reply)
    ref=read(work/"compile.json")
    assert reply["spec_sha256"]==ref["spec_sha256"] and reply["spec"]==ref["spec"]
    assert not reply["qualified"] and not reply["measured"] and not reply["production"]
    brief_result,cost=mcp(EXE,q,bpe)
    assert "design" not in brief_result and "review" not in brief_result
    # MCP adds a transport status when an inner engine has no status
    # field (e.g. USB). Keep the engineering ok and all holds separate.
    assert brief_result["status"]==reply.get("status","ok")
    for key in ("spec_sha256","engine","acceptance","holds","ok","power","access"):
        assert reply.get(key)==brief_result.get(key),(key,str(brief_result)[:240])
    # MCP is a dry review, while CLI explicitly requested a directory.
    expected=dict(reply["artifact"])
    assert not expected.pop("differences",[])
    if expected["status"]=="review_export":
        expected["status"]="not_requested" if n==2 else "ready"
    assert brief_result["artifact"]==expected,(n,brief_result["artifact"],expected)
    save(work/"summary.json",brief_result)
    d=reply["design"]
    exported=reply["artifact"]["status"]=="review_export"
    assert exported==folder.is_dir()==reply["ok"]
    row=dict(request=q,cli=stats,mcp=cost,engine=sha(EXE),result=sha(work/"review.json"),
             brief=sha(work/"summary.json"),exported=exported,qualified=False,
             status="UNKNOWN" if exported else "FAIL",holds=reply.get("holds",[]))
    if n==2:
        assert exported and reply["access"]["status"]=="unsupported"
        assert sha(folder/"source.board")==d["sha256"]
        report=json.loads(subprocess.check_output([EXE,"verify",folder]))
        assert report["status"]=="pass" and report["scope"]=="cam_subset" and not report["release"]
        row.update(source=d["sha256"],readback=report["status"],nets=d["nets"])
    elif n==12:
        assert not exported and d["placed"] and d["offline_only"] and d["selected"]["status"]=="BLOCKED"
        assert brief_result["copper"]==d["copper"] and brief_result["screen"]==d["selected"]
        row.update(copper=d["copper"],nets=d["nets"],parts=d["parts"],selected=d["selected"])
    elif n==15:
        assert not exported and d["placed"] and d["routed"] and not d["qualified"]
        assert brief_result["copper"]==d["selected"] and brief_result["adc"]==d["adc"]
        assert not d["adc"]["raw_nominal_ok"] and d["adc"]["conditional_ok"]
        row.update(copper=d["selected"],nets=d["nets"],parts=d["parts"],trials=d["trials"],adc=d["adc"])
    elif n==11:
        assert not exported and not d["routed"] and d["generated"]
        assert brief_result["hard_failures"]==d["hard_failures"] and d["hard_failures"]
        row.update(hard_failures=d["hard_failures"],nets=d["nets"],parts=d["parts"])
    elif n==4:
        from buck_038 import verify_cam
        assert exported and d["screening_ok"] and d["status"]=="conditional_only"
        row.update(revision=d["revision"],readback=verify_cam(folder,d),
                   metrics=d["metrics"],access=reply["access"])
    else:
        if n in (1,6):
            assert "power_or_thermal" in row["holds"] and not exported
        candidate=reply["review"]["candidate"]
        b=candidate["board"]
        routes=candidate["routes"]
        check=run(dict(op="check",board=b,routes=routes))
        assert check["ok"] and not candidate["missing"]
        assert b["size"]==reply["spec"]["size_um"] and len(b["copper"])==x["layers"]
        row.update(geometry=check,access=reply["access"],power=reply["power"])
        if exported:
            lib=read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
            row["readback"]=verify(folder,b,routes,lib)
            assert row["readback"]["status"]=="consistent"
            assert sha(folder/"manifest.json")==reply["artifact"]["manifest_sha256"]
    save(work/"record.json",row)
    print("brief",n,row["status"],row["holds"],cost,flush=True)
    return row


def pipeline(directory):
    directory.mkdir(exist_ok=True,parents=True)
    bpe=tokenizer()
    rows=compile_all(directory)
    variants=variant_checks(directory)
    for n in CASES:
        execute(directory,n,bpe)
    aggregate(directory,rows,variants,bpe)


def aggregate(directory,rows,variants,bpe):
    for n in CASES:
        record=read(directory/str(n)/"record.json")
        assert record["engine"]==sha(EXE)
        rows[n].update(record)
    save(directory/"matrix.json",dict(engine=sha(EXE),public=sha(PUBLIC),results=rows,variants=variants,
        tokenizer=bpe.name if bpe else None,scope="Text + outline + layers. Public development, not independent blind scores. Common process, interfaces, corner coverage and certification remain open.",
        blind=None,measured=False,qualified=False))
