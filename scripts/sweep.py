"""Local Bambu Studio comparison of trusted, single-part editable projects. No print APIs."""
import argparse, csv, hashlib, json, math, os, re, subprocess, zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
import trimesh as tm
import numpy as np
CFG='Metadata/project_settings.config'
def slicer_path():
    import shutil
    if os.getenv('BAMBU_STUDIO'):return os.environ['BAMBU_STUDIO']
    for binary in ('BambuStudio','bambu-studio','bambu-studio.exe'):
        found=shutil.which(binary)
        if found:return found
    for path in (Path('/Applications/BambuStudio.app/Contents/MacOS/BambuStudio'),Path(os.getenv('ProgramFiles','C:/Program Files'))/'Bambu Studio/bambu-studio.exe'):
        if path.is_file():return str(path.resolve())
    return None

def inspect(path):
    with zipfile.ZipFile(path) as z:
        names=z.namelist()
        if len(set(names))!=len(names) or any(n.endswith('.gcode') for n in names):
            raise ValueError('Use an editable project without embedded toolpaths')
        cfg=json.loads(z.read(CFG))
        if 'P2S 0.4' not in cfg['printer_settings_id'] or len(cfg['filament_settings_id'])!=1 or 'PLA Basic' not in cfg['filament_settings_id'][0]:
            raise ValueError('Expected P2S 0.4 mm and one PLA Basic preset')
        docs=[ET.fromstring(z.read(n)) for n in names if n.endswith('.model')]
        items=[i for d in docs for i in d.findall('.//{*}item')]
        meshes=[m for d in docs for m in d.findall('.//{*}mesh')]
        if len(items)!=1 or len(meshes)!=1 or sum(len(d.findall('.//{*}component')) for d in docs)>1 or any(d.get('unit','millimeter')!='millimeter' for d in docs):
            raise ValueError('Requires a single part in millimetres')
        m=meshes[0]
        v=np.array([[float(i.get(k)) for k in 'xyz'] for i in m.findall('.//{*}vertex')])
        f=np.array([[int(i.get(k)) for k in ['v1','v2','v3']] for i in m.findall('.//{*}triangle')])
        if not np.isfinite(v).all() or f.min()<0 or f.max()>=len(v):raise ValueError('Invalid coordinates or indices')
        for node in [i for d in docs for i in d.findall('.//{*}component')]+items:
            a=np.array(node.get('transform','1 0 0 0 1 0 0 0 1 0 0 0').split(),float).reshape(4,3)
            if not np.allclose(a[:3]@a[:3].T,np.eye(3),atol=.0001) or np.linalg.det(a[:3])<0:raise ValueError('Check scaling or mirroring')
            v=v@a[:3]+a[3]
        mesh=tm.Trimesh(v,f)
        if not mesh.is_volume or mesh.body_count!=1 or abs(v[:,2].min())>.01 or v.min()<-.01 or v.max()>256.01:
            raise ValueError('Check manifold, components, bed contact and build bounds')
        return cfg, round(mesh.volume/1000,3)
def make(src,dest,cfg,recipe):
    c=cfg.copy()
    if recipe!='original':
        h,w,d=recipe.split('/')
        if not .08<=float(h)<=.28 or not 2<=int(w)<=8 or not 0<=int(d)<=100:raise ValueError('Invalid recipe')
        changes=dict(layer_height=h,wall_loops=w,sparse_infill_density=d+'%',skeleton_infill_density=d+'%',skin_infill_density=d+'%')
        if c.get('enable_support')=='1':
            changes.update(support_top_z_distance=h,support_bottom_z_distance=h)
        c.update(changes)
        keys=list(c['different_settings_to_system'])
        keys[0]=';'.join(sorted((set(keys[0].split(';'))|set(changes))-{''}))
        c['different_settings_to_system']=keys
    with zipfile.ZipFile(src) as z,zipfile.ZipFile(dest,'x',zipfile.ZIP_DEFLATED) as out:
        for n in z.namelist():out.writestr(n,json.dumps(c) if n==CFG else z.read(n))
    return c
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('projects',type=Path,nargs='+')
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--recipes',nargs='+',default=['original','0.24/3/10','0.25/2/10'])
    p.add_argument('--slicer',default=slicer_path())
    a=p.parse_args()
    if not a.slicer:p.error('Set BAMBU_STUDIO or --slicer to a local executable')
    dest=a.out.resolve()
    dest.mkdir(parents=True,exist_ok=False)
    rows=[]
    for i,src in enumerate(a.projects):
        for j,recipe in enumerate(a.recipes):
            run=dest/f'part{i+1}-trial{j+1}'
            run.mkdir()
            row=dict(source=str(src.resolve()),trial=run.name,recipe=recipe,status='failed',minutes='',grams='',support_min='',cm3='',sha256='',notes='')
            try:
                cfg,row['cm3']=inspect(src)
                project=run/'project.3mf'
                c=make(src,project,cfg,recipe)
                row['sha256']=hashlib.sha256(project.read_bytes()).hexdigest()
                log=run/'studio.log'
                with log.open('w') as fp:
                    subprocess.run([a.slicer,'--slice','0','--outputdir',str(run),'--export-3mf','check.3mf',str(project)],cwd=run,stdout=fp,stderr=fp,timeout=900,check=True)
                data=json.loads((run/'result.json').read_text())
                if data.get('return_code')!=0 or len(data['sliced_plates'])!=1:raise ValueError('Slice incomplete')
                plate=data['sliced_plates'][0]
                sec=float(plate['total_predication'])
                g=sum(float(f['total_used_g']) for f in plate['filaments'])
                if not 0<sec<math.inf or not 0<g<math.inf:raise ValueError('Missing estimates')
                row.update(minutes=round(sec/60,2),grams=round(g,2))
                if 'feature_type_times' in plate:
                    row['support_min']=round(sum(v for k,v in plate['feature_type_times'].items() if k.lower().startswith('support'))/60,2)
                notes=[plate.get('warning_message') or '']
                diagnostics=[l for l in log.read_text(errors='replace').splitlines() if re.search(r'\[(error|warning|fatal)\]',l,re.I)]
                if diagnostics:notes.append(f'{len(diagnostics)} log messages, inspect studio.log')
                gcode=run/'plate_1.gcode'
                if gcode.exists():
                    with gcode.open(errors='replace') as fp:
                        settings=dict(re.findall(r'^; (layer_height|wall_loops|sparse_infill_density|printer_model) = (.+)$',fp.read(),re.M))
                    for k in ['layer_height','wall_loops','sparse_infill_density','printer_model']:
                        if k not in settings or settings[k]!=str(c[k]):
                            if k=='layer_height' and k in settings and abs(float(settings[k])-float(c[k]))<.00001:continue
                            notes.append('verify '+k)
                else:notes.append('verify settings manually')
                row['notes']=' '.join(notes).strip()
                row['status']='review' if row['notes'] else 'sliced'
            except Exception as exc:row['notes']=str(exc)
            rows.append(row)
            with (dest/'results.csv').open('w',newline='') as fp:
                w=csv.DictWriter(fp,fieldnames=list(row));w.writeheader();w.writerows(rows)
            print(run.name,row['status'],row['minutes'],row['grams'],row['notes'],flush=True)
    if any(r['status']=='failed' for r in rows):raise SystemExit(1)
if __name__=='__main__':main()
