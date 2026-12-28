"""Linear static screening of one STEP solid in mm with Gmsh and CalculiX."""
import argparse, hashlib, json, os, subprocess, shutil
from pathlib import Path
import numpy as np
import gmsh

def mesh(path,h):
    gmsh.initialize()
    try:
        for k,v in [('General.NumThreads',2),('General.Terminal',0),('Mesh.MeshSizeMax',h),('Mesh.MeshSizeMin',h/4),('Mesh.MeshSizeFromCurvature',10),('Mesh.MeshSizeExtendFromBoundary',0),('Mesh.SecondOrderLinear',1)]:
            gmsh.option.setNumber(k,v)
        gmsh.model.occ.importShapes(str(path))
        gmsh.model.occ.synchronize()
        assert len(gmsh.model.getEntities(3))==1,'One solid required'
        m=gmsh.model.mesh
        m.generate(3)
        m.setOrder(2)
        ids,x,_=m.getNodes()
        xyz=x.reshape(-1,3)[ids.argsort()]
        types,tags,e=m.getElements(3)
        assert list(types)==[11] and len(tags[0]),'Expected quadratic tetrahedra'
        t=np.searchsorted(np.sort(ids),e[0].reshape(-1,10))[:,[0,1,2,3,4,5,6,7,9,8]]
        for j,(a,b) in enumerate([(0,1),(1,2),(2,0),(0,3),(1,3),(2,3)],4):
            assert np.allclose(xyz[t[:,j]],(xyz[t[:,a]]+xyz[t[:,b]])/2,atol=1e-6,rtol=0)
        vol=np.linalg.det(xyz[t[:,1:4]]-xyz[t[:,0:1]])/6
        assert np.all(vol>0)
        return xyz,t,vol
    finally:gmsh.finalize()

def select(x,boxes):
    masks=[]
    for box in boxes:
        lo,hi=np.asarray(box,float).reshape(2,3)
        ids=np.where(((x>=lo)&(x<=hi)).all(axis=1))[0]
        assert len(ids)>=3 and np.linalg.matrix_rank(x[ids]-x[ids[0]])>=2,'Insufficient patch nodes'
        masks.append(ids)
    allids=np.concatenate(masks)
    assert len(np.unique(allids))==len(allids),'Overlapping patches'
    return masks

def run(step,cfg,out,h,ccx):
    x,t,vol=mesh(step,h)
    fixed=np.concatenate(select(x,cfg['fixed']))
    patches=select(x,cfg['pads'])
    assert not np.intersect1d(fixed,np.concatenate(patches)).size
    E,nu=cfg['E_MPa'],cfg['nu']
    assert E>0 and 0<nu<.5 and cfg['loads_N']
    print(out,len(x),len(t),vol.sum(),len(fixed),list(map(len,patches)),flush=True)
    with (out/'part.inp').open('x') as f:
        def put(s):print(s,file=f)
        put('*NODE,NSET=ALLN')
        np.savetxt(f,np.c_[np.arange(1,len(x)+1),x],fmt='%d,%.10g,%.10g,%.10g')
        put('*ELEMENT,TYPE=C3D10,ELSET=BODY')
        np.savetxt(f,np.c_[np.arange(1,len(t)+1),t+1],fmt='%d',delimiter=',')
        put('*NSET,NSET=FIX')
        np.savetxt(f,fixed+1,fmt='%d')
        put(f'*MATERIAL,NAME=TEST\n*ELASTIC\n{E:.8f},{nu:.8f}\n*SOLID SECTION,ELSET=BODY,MATERIAL=TEST\n*BOUNDARY\nFIX,1,3')
        for force in cfg['loads_N'].values():
            assert np.shape(force)==(3,) and np.isfinite(force).all() and np.linalg.norm(force)>0
            put('*STEP\n*STATIC\n*CLOAD,OP=NEW')
            for ids in patches:
                for n in ids:
                    for j,v in enumerate(force,1):
                        if v:put(f'{n+1},{j},{v/len(ids)/len(patches):.12g}')
            put('*NODE PRINT,NSET=ALLN\nU\n*NODE PRINT,NSET=FIX\nRF\n*EL PRINT,ELSET=BODY\nS\n*END STEP')
    with (out/'solver.log').open('x') as f:
        subprocess.run([ccx,'part'],cwd=out,env={**os.environ,'OMP_NUM_THREADS':'2','OPENBLAS_NUM_THREADS':'1'},stdout=f,stderr=subprocess.STDOUT,check=True,timeout=1800)
    np.savez(out/'mesh.npz',x=x,t=t,vol=vol,fixed=fixed,pads=np.concatenate(patches))
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('step',type=Path)
    p.add_argument('config',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--size',type=float,required=True)
    p.add_argument('--ccx',default='ccx')
    a=p.parse_args()
    if not __debug__ or not a.size>0:raise ValueError("Use normal Python and a positive mesh size")
    a.out.mkdir(parents=True,exist_ok=False)
    shutil.copyfile(a.config,a.out/'config.json')
    (a.out/'source.json').write_text(json.dumps(dict(step_sha256=hashlib.sha256(a.step.read_bytes()).hexdigest(),size=a.size,gmsh=gmsh.__version__)))
    run(a.step,json.loads(a.config.read_text()),a.out,a.size,str(Path(shutil.which(a.ccx) or a.ccx).resolve()))
