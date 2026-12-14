"""Rebuild from vendor PDFs in a local directory. No network or PDF parser in runtime."""
from common_024 import read,save,sha,Path
import math, sys
import fitz
import numpy as np
from scipy.optimize import nnls, least_squares

def model(mpn,cfg,root):
    rev,page,tp,tab,tr,out,cap,gate,rd,vth,soa,zth,*offset=cfg
    file=root/(mpn.lower()+'.pdf')
    pdf=fitz.open(file)
    assert rev in pdf[page-1].get_text()
    panels={i:pdf[i-1].get_drawings() for i in (page,page-1,page+1)}
    table=dict(zip("id_a ciss_pf coss_pf crss_pf rg_ohm qg_nc qgd_nc qgs_nc qoss_nc qrr_nc rjc_k_w".split(),tab,strict=True))
    curves={}
    def lines(name,box,k,x0,x1,y0,y1,units,test,p=page,logy=False,logx=False):
        ds=panels[p]
        a,b,c,d=ds[box]['rect']
        path=ds[k]
        xy={}
        for kind,*pts in path['items']:
            assert kind=='l'
            for x,y in pts:
                u=(x-a)/(c-a);v=(d-y)/(d-b)
                if abs(d-y)<.53 and not logy:v=0.
                if abs(x-a)<.54 and not logx:u=0.
                x=x0+(x1-x0)*u if not logx else x0*(x1/x0)**u
                y=y0+(y1-y0)*v if not logy else y0*(y1/y0)**v
                if x0<=x<=x1 and y0<=y<=y1: xy[round(x,7)]=round(y,8)
        raw=sorted(xy.items())
        assert len(raw)>=2,(name,k,raw)
        split=[j for j in range(2,len(raw)-1,5)] if len(raw)>4 else []
        fit=[z for j,z in enumerate(raw) if j not in split]
        testset=[raw[j] for j in split]
        errors=np.array([np.interp(x,*zip(*fit))-y for x,y in testset])
        w=path["width"]/2
        curves[name]=dict(page=p,path=k,frame=box,rgb=path['color'],axes=[x0,x1,y0,y1],log=[logx,logy],units=units,condition=test,raw=raw,fit=fit,holdout=split,fit_residual=0,holdout_max_abs=float(abs(errors).max()) if len(errors) else None,half_stroke_y=(y1/y0)**(w/(d-b))-1 if logy else w*(y1-y0)/(d-b),half_stroke_kind='relative' if logy else 'absolute')
    pp=page+(offset or [0])[0]
    for t,index in [(25,1),(125,2)]:
        lines('id'+str(t),tr[0],tr[index],tr[3],tr[4],0,tr[5],['Vgs_V','Id_A'],f'Vds 5V Tc {t}C',pp)
        lines('r'+str(t),rd[0],rd[1]+index-1,0,20,0,rd[2],['Vgs_V','R_mohm'],f'Id {tab[0]}A Tc {t}C')
    lines('output',*out[:2],0,out[2],0,out[3],['Vds_V','Id_A'],'Vgs 10V 25C',pp)
    for j,name in enumerate(('ciss','coss','crss')):
        lines(name,cap[0],cap[1]+j,0,60,cap[2],cap[3],['Vds_V','pF'],'typical 25C. graph frequency unspecified, table comparison only at 30V Vgs 0V 1MHz',logy=True)
    lines('gate',*gate[:2],0,gate[2],0,10,['Qg_nC','Vgs_V'],f'Vds 30V Id {tab[0]}A 25C')
    lines('vth',*vth[:2],-75,*vth[2:],['Tc_C','Vth_V'],'Id 250uA')
    lines('soa10us',*soa[:2],.1,100,.1,soa[2],['Vds_V','Id_A'],'single 10us pulse, digitized segment only, no certification',page+1,True,True)
    # Hand-registered pixels on a 0.96 pt-to-pixel render. Single pulse trace only.
    left,right,bottom,top,lo,hi,low,yy=zth
    x=10.**np.arange(lo,hi+1)
    y=np.array([10**(low+(bottom-u)*(1-low)/(bottom-top)) for u in yy])
    keep=np.arange(len(x))!=2
    tau=np.geomspace(x[0],x[-1]/3,40)
    design=-np.expm1(-x[:,None]/tau)
    r=nnls(np.vstack([design[keep],np.ones(len(tau))*10]),np.r_[y[keep],10])[0]
    thermal=dict(page=page-1,scope='normalized ZthJC, single pulse fixed case only',pixel_axes=zth,render=.96,read_error_px=2,pulse_s=x.tolist(),normalized=y.tolist(),holdout=2,holdout_abs=abs((design@r-y)[2]),fit_max_abs=max(abs((design@r-y)[keep])),foster_s_k_w=[[t,u*tab[-1]] for t,u in zip(tau,r) if u>1e-10])
    a,b=np.array(curves['coss']['fit']).T
    # Identifiability diagnostic only. Do not replace this curve by a power law.
    def f(v):
        return np.log(v[0]+v[1]*(1+a/v[2])**(-v[3]))-np.log(b)
    sol=least_squares(f,[100,2000,5,1],bounds=([0,1,.01,.05],[1e5,1e6,100,5]))
    cov=np.linalg.pinv(sol.jac.T@sol.jac)
    std=np.sqrt(cov.diagonal())
    fit=dict(model='Coss diagnostic pF = b + a*(1+V/k)^(-p)',parameters=sol.x.tolist(),condition=np.linalg.cond(sol.jac),correlation=(cov/np.outer(std,std)).tolist(),rms_log=float(np.mean(sol.fun**2)**.5))
    return dict(format=1,family='si-n-reduced-1',mpn=mpn,revision=rev,source='https://www.ti.com/lit/ds/symlink/'+file.name,pdf_sha256=sha(file),pages=[tp,page-1,page,page+1],method='PyMuPDF '+fitz.VersionBind+' path vertices, calibrated axes, y floor below half point, linear interpolation, endpoint continuation',table_page=tp,table_condition='25C typical, C at Vgs=0 30V 1MHz, Qg 10V Qoss Vgs=0 Qrr 300A/us all 30V and Id where applicable. Rjc maximum.',table=table,curves=curves,zth=thermal,regression=fit,gaps=['package R/L partition','reverse recovery vs I,T,slew','2D terminal charges','avalanche','subthreshold','board to junction','process corners'])
if __name__=='__main__':
    for manifest in sys.argv[2:] or ['examples/pulse25/calibration.json']:
        for mpn,cfg in read(manifest).items():
            m=model(mpn,cfg,Path(sys.argv[1]))
            path=Path('library/power/dynamic25')/(mpn+'.json')
            save(path,m);path.with_suffix('.sha256').write_bytes((sha(path)+'\n').encode())
            print(mpn,[len(d["raw"]) for d in m["curves"].values()])
