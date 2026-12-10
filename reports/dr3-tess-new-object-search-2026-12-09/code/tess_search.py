"""TESS search of Gaia DR3 transit candidates at the Gaia period (BLS within 0.5% of P, 2P and P/2, plus a broad 0.3-20 d search).

Inputs in $DR3_WORK: pool.json (Gaia DR3 vari_planetary_transit rows without a TOI or CTOI, with TIC IDs and TESS products).
Output: $DR3_WORK/search.json. Light curves are cached in $DR3_WORK/lc.
"""
import json,sys,os,math,traceback
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'src'))
import numpy as np
from concurrent.futures import ThreadPoolExecutor
from astropy.timeseries import BoxLeastSquares
from cygnus import t2_triage as T, spoc_index
D=Path(os.environ.get('DR3_WORK','.')); LC=D/'lc'; LC.mkdir(parents=True, exist_ok=True)
pool=json.load(open(D/'pool.json'))
def products(k):
    by={}
    for f in k.get('ffi',[]):
        cur=by.get(f['sector'])
        if cur is None or (f['pipeline']=='TESS-SPOC' and cur['pipeline']!='TESS-SPOC'): by[f['sector']]=f
    out=[(f['sector'],f['pid']) for f in by.values()]
    for p in k.get('products',[]) or []:
        out=[o for o in out if o[0]!=int(p.split('-s0')[1][:3])] if False else out
        out.append((int(p.split('-s')[1][:4]),p))
    # prefer 2-min SPOC over FFI in same sector
    best={}
    for s,pid in out:
        if s not in best or pid.startswith('tess20'): best[s]=pid
    return sorted(best.items())
def load(k,s,pid):
    dest=LC/pid
    if not dest.is_file():
        T._fetch_product(pid,dest,200*1024*1024)
    lc,meta=T._load_spoc(dest,{'tic':int(k['tic']),'used_sectors':[s]},s)
    t,f=lc.t[lc.ok],lc.col['PDCSAP_FLUX'][lc.ok]
    return t,f,meta.get('pipeline') or ('SPOC' if pid.startswith('tess') else '?')
def detrend(t,f,win=1.0):
    out=np.empty_like(f)
    for i in range(len(t)):
        m=np.abs(t-t[i])<win/2; out[i]=np.median(f[m])
    return f/out
def run(k):
    res={'tic':k['tic'],'gaia_source':k['sid'],'gaia_P':float(k['transit_period']),'gaia_depth_mmag':float(k['transit_depth']),'G':float(k['phot_g_mean_mag']),'sectors':[],'errors':[]}
    T_,F_=[],[]
    for s,pid in products(k):
        try:
            t,f,pipe=load(k,s,pid); fd=detrend(t,f)
            T_.append(t); F_.append(fd); res['sectors'].append((s,pipe,len(t)))
        except Exception as e:
            res['errors'].append((s,pid,f'{type(e).__name__}: {e}'[:200]))
    if not T_: return res
    t=np.concatenate(T_); f=np.concatenate(F_); good=np.isfinite(f)
    t,f=t[good],f[good]
    sig=1.4826*np.median(abs(f-np.median(f)))
    # clip upward outliers only
    keep=f<1+5*sig; t,f=t[keep],f[keep]
    res['n']=len(t); res['scatter_ppm']=sig*1e6
    bls=BoxLeastSquares(t,f,dy=np.full_like(f,sig))
    durs=np.array([0.5,1,1.5,2,3,4,6])/24
    P0=res['gaia_P']; rows=[]
    for mult in (0.5,1,2):
        P=P0*mult
        if P<=durs.max()*2: continue
        periods=np.linspace(P*0.995,P*1.005,4001)
        r=bls.power(periods,durs[durs<P/3],objective='snr')
        i=int(np.argmax(r.power))
        st=bls.compute_stats(r.period[i],r.duration[i],r.transit_time[i])
        rows.append(dict(mult=mult,period=float(r.period[i]),duration_h=float(r.duration[i]*24),t0=float(r.transit_time[i]),
            depth_ppm=float(r.depth[i]*1e6),depth_snr=float(r.depth[i]/r.depth_err[i]) if r.depth_err[i]>0 else None,power=float(r.power[i]),
            odd_ppm=float(st['depth_odd'][0]*1e6),odd_err=float(st['depth_odd'][1]*1e6),even_ppm=float(st['depth_even'][0]*1e6),even_err=float(st['depth_even'][1]*1e6),
            half_ppm=float(st['depth_half'][0]*1e6),phased_secondary_ppm=float(st['depth_phased'][0]*1e6),n_transits=int(np.sum(st['per_transit_count']>0))))
    res['near_gaia']=rows
    # broad search
    pb=np.exp(np.linspace(np.log(0.3),np.log(min(20,(t.max()-t.min())/2)),30000))
    r=bls.power(pb,np.array([0.5,1,2,3,5])/24,objective='snr')
    i=int(np.argmax(r.power))
    res['broad']=dict(period=float(r.period[i]),duration_h=float(r.duration[i]*24),depth_ppm=float(r.depth[i]*1e6),power=float(r.power[i]),t0=float(r.transit_time[i]))
    return res
done={}
if (D/'search.json').exists(): done=json.load(open(D/'search.json'))
todo=[k for k in pool if k['tic'] not in done and (k.get('ffi') or k.get('products'))]
def safe(k):
    try: return run(k)
    except Exception as e: return {'tic':k['tic'],'fatal':traceback.format_exc()[-500:]}
with ThreadPoolExecutor(4) as ex:
    for res in ex.map(safe,todo):
        done[res['tic']]=res; json.dump(done,open(D/'search.json','w'))
        ng=max(res.get('near_gaia',[]) or [{}],key=lambda x:x.get('power',0)) if res.get('near_gaia') else {}
        print(res['tic'],'G',res.get('G'),'secs',len(res.get('sectors',[])),'err',len(res.get('errors',[])),'P_gaia',res.get('gaia_P'),'best',{k:(round(v,4) if isinstance(v,float) else v) for k,v in ng.items() if k in ('mult','period','depth_ppm','depth_snr','duration_h','n_transits')},'broad',{k:round(v,4) for k,v in (res.get('broad') or {}).items() if k in ('period','depth_ppm','power')},res.get('fatal','')[-200:],flush=True)
