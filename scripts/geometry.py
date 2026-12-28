"""CadQuery helper for parameter sweeps in installed coordinates, mm."""
import itertools, json, math
from pathlib import Path
import cadquery as cq

def compare(base,part,zones,clearances=(),tol=.001):
    """zones and clearances are mappings of names to aligned CAD solids."""
    if not zones:raise ValueError('Specify at least one protected region')
    for s in (base,part):
        if not s.isValid() or len(s.Solids())!=1 or s.Volume()<=0:raise ValueError('Expected one valid solid')
    for key,mask in zones.items():
        a=base.intersect(mask)
        b=part.intersect(mask)
        if not a.isValid() or not b.isValid() or min(a.Volume(),b.Volume())<=tol:
            raise ValueError('Empty or invalid protected selection '+key)
        diff=a.cut(b).Volume()+b.cut(a).Volume()
        if not math.isfinite(diff) or abs(diff)>tol:raise ValueError(f'{key} changed by {diff:.6g} mm3')
    for key,mask in dict(clearances).items():
        overlap=part.intersect(mask).Volume()
        if not math.isfinite(overlap) or abs(overlap)>tol:raise ValueError(f'{key} intrusion {overlap:.6g} mm3')
    return part.Volume()/1000

def generate(out,base,build,parameters,zones,clearances=(),orient=lambda s:s):
    """Build each candidate with the user's CAD function, preserving baseline."""
    dst=Path(out);dst.mkdir(parents=True,exist_ok=False)
    with (dst/'geometry.jsonl').open('x') as log:
        for n,values in enumerate(itertools.product(*parameters.values()),1):
            args=dict(zip(parameters,values))
            record=dict(id=f'v{n:03}',params=args,status='failed')
            try:
                part=build(**args)
                record['cm3']=compare(base,part,zones,clearances)
                pos=orient(part)
                if abs(pos.Volume()-part.Volume())>.001 or abs(pos.BoundingBox().zmin)>.01:
                    raise ValueError('Check orientation or bed plane')
                cq.exporters.export(part,str(dst/(record['id']+'.step')))
                cq.exporters.export(pos,str(dst/(record['id']+'.stl')),tolerance=.025,angularTolerance=.065)
                record['status']='geometry checked'
            except Exception as exc:record['error']=str(exc)
            print(json.dumps(record),file=log,flush=True)

def member(start,end,width,depth,normal):
    """Rectangular rib or diagonal strut between two points in a design plane."""
    x=cq.Vector(*start); line=cq.Vector(*end)-x
    z=cq.Vector(*normal).normalized()
    if min(width,depth,line.Length)<=0 or abs(line.normalized().dot(z))>1e-7:
        raise ValueError('Expected positive member dimensions in the design plane')
    plane=cq.Plane(origin=x,xDir=line.normalized(),normal=z)
    return cq.Workplane(plane).center(line.Length/2,0).rect(line.Length,width).extrude(depth).val()

def gusset(root,end1,end2,width):
    """Triangular web. Place the root inside both host walls for positive overlap."""
    a=cq.Vector(*root);x=cq.Vector(*end1)-a;y=cq.Vector(*end2)-a
    if width<=0 or x.cross(y).Length<1e-8:raise ValueError('Degenerate gusset')
    plane=cq.Plane(origin=a,xDir=x.normalized(),normal=x.cross(y).normalized())
    return cq.Workplane(plane).polyline([(0,0),(x.Length,0),(y.dot(plane.xDir),y.dot(plane.yDir))]).close().extrude(width).val()

def modify(base,additions=(),removals=(),minimum=.001):
    """Construct local pads, webs and reliefs on a copy. Verify protected masks separately."""
    if not math.isfinite(minimum) or minimum<=0:raise ValueError('Invalid overlap tolerance')
    part=base.copy()
    for op,features in [('fuse',additions),('cut',removals)]:
        for feature in features:
            if part.intersect(feature).Volume()<=minimum:raise ValueError('No positive overlap')
            v=part.Volume()
            part=getattr(part,op)(feature).clean()
            if not part.isValid() or len(part.Solids())!=1 or abs(v-part.Volume())<=minimum:raise ValueError('Invalid or redundant feature')
    return part
