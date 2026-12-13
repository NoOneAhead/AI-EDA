"""Wall-clock smoke benchmark for the actual executable, Python stdlib only."""
import json
import math
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
EXE = (Path(sys.argv[1]) if len(sys.argv)>1 else ROOT / 'dist/aieda.exe').resolve()
board = ROOT / 'examples/filter4.board'
source = board.read_text(encoding='utf-8')


def stats(samples):
    values = sorted(samples)
    return dict(n=len(values), **{
        f'p{q}_ms': round(values[math.ceil(q*len(values)/100)-1]/1e6, 4)
        for q in (50, 95)
    })


def rpc(proc, method, params, index):
    message = json.dumps(dict(jsonrpc='2.0', id=index, method=method, params=params),
                         separators=(',', ':')).encode('utf-8') + b'\n'
    start = perf_counter_ns()
    proc.stdin.write(message)
    proc.stdin.flush()
    line = proc.stdout.readline()
    elapsed = perf_counter_ns() - start
    reply = json.loads(line)
    assert reply['id'] == index and 'error' not in reply, reply
    return reply['result'], elapsed


def call(proc, name, arguments, index):
    block, elapsed = rpc(proc, 'tools/call', dict(name=name, arguments=arguments), index)
    assert not block['isError'], block
    payload = block['content'][0]['text']
    return json.loads(payload), elapsed, len(payload.encode())


def main():
    launches = []
    for _ in range(30):
        start = perf_counter_ns()
        reply = subprocess.check_output([EXE, 'eval', board])
        launches.append(perf_counter_ns()-start)
        assert json.loads(reply)['nets'] == 9

    queries, patches, reused = [], [], []
    with subprocess.Popen([EXE, 'mcp'], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        rpc(proc, 'initialize', dict(protocolVersion='2025-11-25', capabilities={},
            clientInfo=dict(name='engine-bench', version='1')), 1)
        proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        result, _, _ = call(proc, 'eval', dict(code=source), 2)
        rev = result['rev']
        for i in range(110):
            x = 12 if i % 2 else 14
            rhs = f'part("R0805", "1k") | at({x}mm, 18mm)'
            result, edit_time, size = call(proc, 'eval', dict(base=rev, patch={'R1': rhs}), 3+i*2)
            assert result['changed_routes'] == ['IN1', 'OUT1'] and result['rev'] == rev+1
            rev = result['rev']
            part, read_time, _ = call(proc, 'inspect', dict(target='R1'), 4+i*2)
            assert part['pins'][0]['at_um'][0] == x*1000-1000
            if i >= 10:
                queries.append(read_time)
                patches.append(edit_time)
                reused.append(result['reused_nets'])
        proc.stdin.close()
        assert proc.wait(timeout=5) == 0
    print(json.dumps(dict(
        executable_bytes=EXE.stat().st_size, fixture=board.name,
        cli_process_eval=stats(launches), mcp_patch=stats(patches),
        mcp_inspect=stats(queries), min_reused_of_9=min(reused),
        last_patch_payload_bytes=size), indent=2))


if __name__ == '__main__':
    main()
