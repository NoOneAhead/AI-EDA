"""Independent high-precision, SciPy and convergence comparisons. Development only."""
import argparse, hashlib, json, subprocess
from pathlib import Path
import numpy as np
import scipy
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve
import mpmath as mp

ROOT = Path(__file__).resolve().parents[1]
mp.mp.dps = 65
RHO = mp.mpf('1.724e-8')
EPS = 8.8541878128e-12


def laplacian(n, u, v, g):
    u, v, g = map(np.asarray, (u, v, g))
    return coo_matrix((np.r_[g, g, -g, -g], (np.r_[u, v, u, v], np.r_[u, v, v, u])), shape=(n,n)).tocsr()


def plane(q):
    """Independent uniform squares with absent sheet cells and point contacts."""
    nx, ny = q['nx'], q['ny']
    mask = np.ones((ny,nx), bool)
    for x,y,u,v in q['slots']:
        mask[y:v,x:u] = False
    ids = np.full(mask.shape, -1)
    n = mask.sum()
    ids[mask] = np.arange(n)
    u = np.r_[ids[:-1,:].ravel(),ids[:,:-1].ravel()]
    v = np.r_[ids[1:,:].ravel(),ids[:,1:].ravel()]
    both = (u>=0)&(v>=0)
    a = laplacian(n,u[both],v[both],np.full(both.sum(),q['thickness_um']*1e-6/float(RHO)))
    src, ret = (ids[tuple(q[k][::-1])] for k in ('source','sink'))
    free = np.arange(n)!=ret
    b = np.zeros(n)
    b[src] = q['amps']
    b[ret] = -q['amps']
    sol = np.zeros(n)
    sol[free] = spsolve(a[free,:][:,free],b[free])
    return sol, float(sol[src]/q['amps']), float(abs(a@sol-b).max())


def tl_charge(q, er, step, odd):
    """Uniform 5-point FD with surface charge integration. No exported matrix."""
    w,h,t = q['width_um'], q['height_um'], q['copper_um']
    strip = 'upper_um' in q
    gap = q.get('gap_um',0)
    left = gap//2
    right = left+w if gap else w//2
    X = np.arange(0, right+14*h+1, step)
    Y = np.arange(0, h+t+q.get('upper_um',12*h)+1, step)
    x,y = np.meshgrid(X,Y)
    n = x.size
    ids = np.arange(n).reshape(x.shape)
    eps = np.where((y[1:]<=h)|strip, er, 1.)
    wx = (np.pad(eps, ((0,1),(0,0)))+np.pad(eps, ((1,0),(0,0))))[:,:-1]*.5
    wy = eps.copy()
    wy[:,[0,-1]] *= .5
    a = laplacian(n,np.r_[ids[:,:-1].ravel(), ids[:-1].ravel()],
                  np.r_[ids[:,1:].ravel(),ids[1:].ravel()],np.r_[wx.ravel(),wy.ravel()])
    signal = ((x>=left)&(x<=right)&(y>=h)&(y<=h+t)).ravel()
    fixed = signal | ((y==0)|((x==0)&odd)|((y==Y[-1])&strip)).ravel()
    free = ~fixed
    v = signal.astype(float)
    v[free] = spsolve(a[free,:][:,free], -(a@v)[free])
    charge = (a@v)[signal].sum()
    return float(EPS*charge*(1 if gap else 2))


def compare(exe, out):
    def field(**q):
        r = json.loads(subprocess.check_output([exe,'field',json.dumps(q)]))
        assert r['status']=='computed'
        r.pop('compute_us')
        r.pop('trace')
        r['input'] = q
        return r
    records = {'scipy':scipy.__version__, 'mpmath':mp.__version__,
               'binary_sha256':hashlib.sha256(exe.read_bytes()).hexdigest()}
    def assess(r,k,exact,limit):
        delta = float(abs(mp.mpf(r['metrics'][k])/exact-1))
        r['comparison']={'measure':k,'reference':str(exact),'relative_error':delta,'limit':limit}
        assert delta<limit, (k,delta,r['input'])
    for name in ('bars','barrel'):
        for n in [1,2]:
            data = ([dict(length_um=20000,width_um=w,thickness_um=35) for w in (200,400)] if name=='bars'
                    else [dict(length_um=1500,drill_um=300,plating_um=20)]*2)[:n]
            r = records[name+str(n)] = field(op=name, branches=data)
            exact = RHO*10**6*(20000/(mp.mpf(35)*sum(x["width_um"] for x in data))
                               if name=='bars' else 1500/(mp.pi*20*320*n))
            assess(r,'resistance_ohm',exact,.001)
    q = dict(op='sheet',width_mm=40,height_mm=20,thickness_um=35,amps=.75)
    records['sheet'] = []
    for scale in [1,2,4]:
        for algo in ['ic0','multigrid']:
            r=field(**q,nx=40*scale,ny=20*scale,algorithm=algo)
            assess(r,'resistance_ohm',RHO*2*10**6/35,.01)
            records['sheet'].append(r)
    for name,slots in [('contacts',[]),('slot',[[39,0,41,31]]),('neck',[[25,0,55,18],[25,22,55,40]])]:
        mode=dict(q,nx=80,ny=40,slots=slots,source=[4,19],sink=[75,19])
        sol,z,res=plane(mode)
        r=records[name]=field(**mode,field=True)
        r['max_field_delta_v']=float(abs(np.asarray(r.pop('values'))-sol).max())
        r['scipy_residual_a']=res
        r['reverse_ohm']=field(**dict(mode,source=mode['sink'],sink=mode['source']))['metrics']['resistance_ohm']
        assert abs(r['reverse_ohm']/z-1)<1e-6 and r['max_field_delta_v']<1e-8
        assess(r,'resistance_ohm',z,1e-6)
    assert records['contacts']['reverse_ohm'] < min(records[k]['reverse_ohm'] for k in ('neck','slot'))
    r=records['network']=field(op='network',nodes=3,fixed_c=[[2,25]],thermal_links=[[0,1,10],[1,2,20]],sources_w=[[0,.5]])
    assess(r,'peak_c',40,.03)
    plate = dict(op='plate',width_mm=40,height_mm=20,thickness_um=1000,k=.4,watts=.04)
    r=records['convection']=field(**plate,h=10,nx=60,ny=30)
    assess(r,'rise_k',5,.03)
    records['plate']=[]
    for n in [10,20,40,80]:
        r=field(**plate,nx=2*n,ny=n,fixed_right=True)
        assess(r,'rise_k',mp.mpf('.04')*40/(2*mp.mpf('.4')*mp.mpf('.001')*20),.03)
        records['plate'].append(r)
    for name, extra in [('microstrip',{}),('stripline',{'upper_um':200}),('pair',{'gap_um':200})]:
        print('independent cross-section',name,flush=True)
        q=dict(op='impedance',width_um=400,height_um=200,copper_um=40,er=4.2,**extra)
        rows=records[name]={'rust':[],'reference':[]}
        odd = name=='pair'
        key='diff_ohm' if odd else 'z_ohm'
        for step in [20,10,5]:
            c0=tl_charge(q,1.,step,odd)
            c=tl_charge(q,q['er'],step,odd)
            ref=(2 if odd else 1)/(299792458*(c0*c)**.5)
            rows['reference'].append(dict(step_um=step,c_f_m=c,vacuum_f_m=c0,ohm=ref))
        for pitch in [50,16,5,1.25]:
            r=field(**q,mesh_um=pitch)
            if pitch==1.25:
                assess(r,key,ref,.03)
            rows['rust'].append(r)
        if not odd:
            rows['analytical']=field(**dict(q,copper_um=0 if name=='stripline' else 40),level=1)
            rows['same_geometry']=field(**dict(q,copper_um=0 if name=='stripline' else 40),mesh_um=1.25)
            assess(rows['same_geometry'],key,rows['analytical']['metrics'][key],.03)
    out.parent.mkdir(exist_ok=True,parents=True)
    out.write_text(json.dumps(records,indent=2,allow_nan=False)+'\n',encoding='utf-8',newline='\n')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('exe',type=Path)
    p.add_argument('out',type=Path)
    args=p.parse_args()
    compare(args.exe.resolve(),args.out)
