"""Verify completed CalculiX static runs and compute comparative response metrics."""
from pathlib import Path
import numpy as np
import json,sys,re

def collect(d):
    log=(d/'solver.log').read_text()
    if 'Job finished' not in log or re.search(r'\*(ERROR|WARNING)',log,re.I):
        raise ValueError('Incomplete run or solver diagnostics requiring review')
    mesh=np.load(d/'mesh.npz')
    x,v,fix,pads=[mesh[k] for k in ['x','vol','fixed','pads']]
    result=json.loads((d/'source.json').read_text())
    cfg=json.loads((d/'config.json').read_text())
    result.update(nodes=len(x),elements=len(v),volume_mm3=float(v.sum()),config=cfg,results={})
    with (d/'part.dat').open() as f:
        def field(label,n,cols):
            for line in f:
                if line.strip().startswith(label+' ('):break
            else:raise ValueError('Missing '+label)
            z=np.loadtxt(f,max_rows=n,ndmin=2)
            if z.shape!=(n,cols) or not np.isfinite(z).all():raise ValueError(label)
            return z
        for name,force in cfg['loads_N'].items():
            u=field('displacements',len(x),4)
            rf=field('forces',len(fix),4)
            stress=field('stresses',4*len(v),8)
            if not (np.array_equal(np.sort(u[:,0]),np.arange(1,len(x)+1)) and
                    np.array_equal(np.sort(rf[:,0]),np.sort(fix)+1) and
                    np.array_equal(np.sort(stress[:,0]),np.repeat(np.arange(1,len(v)+1),4))):
                raise ValueError('Incomplete node or element IDs')
            u=u[u[:,0].argsort(),1:]
            reaction=rf[:,1:].sum(0)
            error=np.linalg.norm(reaction+force)/np.linalg.norm(force)
            if error>.001 or np.max(abs(u[fix]))>1e-7:raise ValueError('Bad equilibrium or supports')
            a,b,c,dxy,dxz,dyz=stress[:,2:].T
            vm=np.sqrt(.5*((a-b)**2+(b-c)**2+(a-c)**2)+3*(dxy**2+dxz**2+dyz**2))
            order=vm.argsort()
            weights=v[stress[:,0].astype(int)-1][order].cumsum()
            avg=u[pads].mean(0)@force/np.linalg.norm(force)
            if avg<=0:raise ValueError('Negative or zero work')
            result['results'][name]=dict(mean_loaded_mm=float(avg),max_mm=float(np.linalg.norm(u,axis=1).max()),
                vm_p99_MPa=float(vm[order[weights.searchsorted(.99*weights[-1])]]),vm_peak_MPa=float(vm.max()),reaction_error=float(error))
    (d/'structural.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    print(d,result['results'])
if __name__=='__main__':
    for folder in sys.argv[1:]:collect(Path(folder))
