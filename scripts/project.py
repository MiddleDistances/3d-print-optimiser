"""Load an already oriented STL into a clean single-component Bambu template."""
import re,sys,zipfile
from pathlib import Path
import trimesh as tm
from sweep import inspect
def package(template,src,dest):
    inspect(template)
    mesh=tm.load(src,force='mesh')
    if not mesh.is_volume or mesh.body_count!=1:raise ValueError('Invalid input')
    m=mesh.bounds.mean(axis=0)
    v=mesh.vertices-m
    h=v[:,2].max()
    if v[:,0].max()>126 or v[:,1].max()>126 or h>128:raise ValueError('Check build envelope')
    xml='<mesh><vertices>'+''.join('<vertex x="%.8f" y="%.8f" z="%.8f"/>'%tuple(pt) for pt in v)+'</vertices><triangles>'+''.join('<triangle v1="%d" v2="%d" v3="%d"/>'%tuple(t) for t in mesh.faces)+'</triangles></mesh>'
    with zipfile.ZipFile(template) as z:
        obj='3D/Objects/object_1.model'
        top='3D/3dmodel.model'
        meta='Metadata/model_settings.config'
        expected={obj,top,meta,'Metadata/project_settings.config','Metadata/slice_info.config','Metadata/cut_information.xml','Metadata/filament_sequence.json','[Content_Types].xml','3D/_rels/3dmodel.model.rels','_rels/.rels'}
        if set(z.namelist())!=expected:raise ValueError('Use a clean supported template or import via Studio')
        model=z.read(obj).decode()
        if re.search(r'paint_|custom_support|brim_points|mmu_segmentation',model):raise ValueError('Use an unpainted template')
        model,n=re.subn('<mesh>.*?</mesh>',xml,model,flags=re.S)
        doc=z.read(top).decode()
        doc,k=re.subn(r'(<component [^>]*?transform=")[^"]+"',lambda a:a[1]+f'1 0 0 0 1 0 0 0 1 0 0 {h:.8f}"',doc)
        doc,j=re.subn(r'(<item [^>]*?transform=")[^"]+"',lambda a:a[1]+'1 0 0 0 1 0 0 0 1 128 128 0"',doc)
        if (n,k,j)!=(1,1,1):raise ValueError('Unsupported component layout')
        data=z.read(meta).decode()
        data=re.sub('face_count="[0-9]+"',f'face_count="{len(mesh.faces)}"',data)
        for key,value in dict(name='candidate.stl',source_file='candidate.stl',source_offset_x=0,source_offset_y=0,source_offset_z=h,matrix=f'1 0 0 0 0 1 0 0 0 0 1 {h} 0 0 0 1').items():
            data=re.sub(f'key="{key}" value="[^"]*"',f'key="{key}" value="{value}"',data)
        with zipfile.ZipFile(dest,'x',zipfile.ZIP_DEFLATED) as out:
            for key in z.namelist():out.writestr(key,{obj:model,top:doc,meta:data}.get(key,z.read(key)))
    if abs(inspect(dest)[1]-mesh.volume/1000)>.002:raise ValueError('Volume mismatch')
if __name__=='__main__':package(*map(Path,sys.argv[1:]))
