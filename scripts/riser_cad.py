"""Local geometry preflight for re-entrant edges on a single installed CAD solid.
Use nearest-edge distances, not topology indices, to link to physical stress patches."""

from pathlib import Path
import argparse, hashlib, json
import cadquery as cq
import numpy as np


def one(shape):
    if not shape.isValid() or len(shape.Solids()) != 1 or shape.Volume() <= 0:
        raise ValueError("Expected one valid solid")
    return shape.Solids()[0]


def selector(e):
    return dict(
        kind=e.geomType(),
        samples_mm=[
            [round(v, 5) for v in e.positionAt(t).toTuple()] for t in (0.2, 0.5, 0.8)
        ],
        length_mm=round(e.Length(), 5),
    )


def locate(shape, description, tol=0.005):
    candidates = []
    for e in shape.Edges():
        if (
            e.geomType() != description["kind"]
            or abs(e.Length() - description["length_mm"]) > tol
        ):
            continue
        a = np.asarray(selector(e)["samples_mm"])
        b = np.asarray(description["samples_mm"])
        if min(np.max(abs(a - b)), np.max(abs(a[::-1] - b))) <= tol:
            candidates.append(e)
    if len(candidates) != 1:
        raise ValueError("Unmatched or ambiguous edge, reselect from current CAD")
    return candidates[0]


def fillet(base, selectors, radius):
    """Trial only. Must pass the project's keep-outs, flow, load and slice checks."""
    s = one(base)
    if not selectors or not 0 < radius < 1e5:
        raise ValueError("Choose an edge and a positive radius")
    cand = one(s.fillet(radius, [locate(s, sel) for sel in selectors]).clean())
    if cand.Volume() <= s.Volume() or abs(s.cut(cand).Volume()) > 0.001:
        raise ValueError("Expected a purely additive inside blend")
    return cand


def web(base, plane, profile_mm, width_mm):
    """Extrude a reviewed triangular or tapered profile in an explicit local CAD plane."""
    s = one(base)
    if len(profile_mm) < 3 or not 0 < width_mm < 1e5:
        raise ValueError("Invalid web profile or width")
    add = cq.Workplane(plane).polyline(profile_mm).close().extrude(width_mm).val()
    if s.intersect(add).Volume() <= 0.001:
        raise ValueError("No reliable root overlap")
    c = one(s.fuse(add).clean())
    if c.Volume() <= s.Volume() + 0.001:
        raise ValueError("No new material")
    return c


def scan(path, points=None, probe=0.025, min_angle=12):
    source = Path(path)
    if not (0 < probe < 2 and 0 < min_angle < 180):
        raise ValueError("Invalid probe or angle")
    solid = one(cq.importers.importStep(str(source)).val())
    targets = {k: cq.Vertex.makeVertex(*q) for k, q in (points or {}).items()}
    # At a concavity the directions along both sides of the bisector difference
    # fall inside the solid. At a convex corner they both fall outside.
    incidence = {}
    for f in solid.Faces():
        for edge in f.Edges():
            incidence.setdefault(hash(edge), []).append(f)
    records = []
    small = []
    unresolved = 0
    for face in solid.Faces():
        if face.geomType() == "CYLINDER":
            a = face._geomAdaptor().Cylinder()
            small.append(
                dict(radius_mm=a.Radius(), face_centroid_mm=face.Center().toTuple())
            )
    for e in solid.Edges():
        faces = incidence.get(hash(e), [])
        if len(faces) != 2 or e.Length() < 4 * probe:
            unresolved += 1
            continue
        try:
            mid = e.positionAt(0.5)
            n, m = [f.normalAt(mid).normalized() for f in faces]
            angle = float(np.degrees(np.arccos(np.clip(n.dot(m), -1, 1))))
            if angle < min_angle:
                continue
            tang = (n - m).normalized()
            bisector = (n + m).normalized()

            def inside(v):
                return solid.isInside(mid + v * probe, 1e-7)

            if not (inside(tang) and inside(-tang)):
                continue
            if not inside(-bisector) or inside(bisector):
                unresolved += 1
                continue
            entry = dict(
                selector=selector(e),
                angle_deg=angle,
                midpoint_mm=mid.toTuple(),
                faces=[f.geomType() for f in faces],
                distance_mm={k: float(e.distance(q)) for k, q in targets.items()},
            )
            records.append(entry)
        except (ArithmeticError, ValueError, RuntimeError, TypeError):
            unresolved += 1
    return dict(
        step_sha=hashlib.sha256(source.read_bytes()).hexdigest(),
        edges=len(solid.Edges()),
        reentrant=records,
        unresolved=unresolved,
        cylindrical_faces=small,
        notice="Inside corners and cylindrical features are review leads. Check deliberate holes and seats before changing geometry.",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("step", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--sites", type=Path)
    p.add_argument("--probe", type=float, default=0.025)
    a = p.parse_args()
    result = scan(a.step, json.loads(a.sites.read_text()) if a.sites else {}, a.probe)
    with a.out.open("x") as f:
        json.dump(result, f, indent=2, allow_nan=False)
