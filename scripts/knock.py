"""Find long lever arms and equivalent steady moments. All axes in the installed frame.
The optional modal function requires a separate validated dynamic model."""

import argparse, json
from pathlib import Path
import numpy as np


def xyz(x):
    a = np.asarray(x, dtype=float)
    if a.shape != (3,) or not np.all(np.isfinite(a)):
        raise ValueError("Expected three finite coordinates")
    return a


def moment(origin, p, f):
    force = xyz(f)
    point = xyz(p)
    if np.linalg.norm(force) == 0:
        raise ValueError("Force cannot be zero")
    m = np.cross(point - xyz(origin), force)
    return dict(
        point_mm=point.tolist(),
        force_N=force.tolist(),
        arm_mm=float(np.linalg.norm(m) / np.linalg.norm(force)),
        moment_Nm=float(np.linalg.norm(m) / 1000),
        vector_Nm=(m / 1000).tolist(),
    )


def analyse(spec):
    if set(spec) - {
        "origin_mm",
        "contacts_mm",
        "forces_N",
        "bodies",
        "base_acceleration_g",
    }:
        raise ValueError("Unexpected keys")
    origin = xyz(spec["origin_mm"])
    points = {k: xyz(v) for k, v in spec.get("contacts_mm", {}).items()}
    out = dict(
        basis="Steady equivalents only. No pulse duration, dynamic response, clamp split or strength inference.",
        origin_mm=origin.tolist(),
    )
    if points:
        name = max(points, key=lambda k: np.linalg.norm(points[k] - origin))
        out["longest_radius"] = dict(
            contact=name, radius_mm=float(np.linalg.norm(points[name] - origin))
        )
    if spec.get("forces_N"):
        if not points:
            raise ValueError("Provide reviewed exposed contact points")
        out["knocks"] = {
            k: sorted(
                [
                    dict(contact=name, **moment(origin, v, f))
                    for name, v in points.items()
                ],
                key=lambda s: -s["arm_mm"],
            )
            for k, f in spec["forces_N"].items()
        }
    if spec.get("base_acceleration_g"):
        bodies = spec.get("bodies", [])
        if not bodies:
            raise ValueError("Enter the mounted masses")
        masses = np.array([b["kg"] for b in bodies], float)
        if not np.all(np.isfinite(masses) & (masses > 0)):
            raise ValueError("Use positive kg")
        c = np.average([xyz(b["com_mm"]) for b in bodies], axis=0, weights=masses)
        out["mass_kg"] = float(masses.sum())
        out["static_inertia"] = {
            k: moment(origin, c, -9.80665 * masses.sum() * xyz(a))
            for k, a in spec["base_acceleration_g"].items()
        }
    if "knocks" not in out and "static_inertia" not in out:
        raise ValueError("Provide at least one load")
    return out


def half_sine(t, omega, T, dam, rate=False):
    """Dimensionless modal response per static deflection, or derivative per second.
    Vector of times in s, natural angular frequencies in rad/s, duration in s, damping ratio."""
    t, omega = [np.array(x, dtype=float) for x in [t, omega]]
    if (
        any(x.ndim != 1 or not x.size or not np.isfinite(x).all() for x in [t, omega])
        or np.any(omega <= 0)
        or not (0 < dam < 1 and np.isfinite(T) and T > 0)
    ):
        raise ValueError(
            "Positive pulse duration and angular frequencies, 0 < damping < 1 required"
        )
    freq = np.pi / T
    d = omega * dam
    b = omega * np.sqrt(1 - dam**2)
    div = (omega**2 - freq**2) ** 2 + (2 * d * freq) ** 2
    a = omega**2 * (omega**2 - freq**2) / div
    v = -(omega**2) * 2 * d * freq / div

    def start(t):
        s = np.maximum(0, t[:, None])
        c = -v
        e = (-a * freq - d * v) / b
        if rate:
            r = (
                a * freq * np.cos(freq * s)
                - v * freq * np.sin(freq * s)
                + np.exp(-d * s)
                * ((b * e - d * c) * np.cos(b * s) + (-b * c - d * e) * np.sin(b * s))
            )
            return np.where(s > 0, r, 0)
        return (
            a * np.sin(freq * s)
            + v * np.cos(freq * s)
            + np.exp(-d * s) * (c * np.cos(b * s) + e * np.sin(b * s))
        )

    return start(t) + start(t - T)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", type=Path)
    p.add_argument("out", type=Path)
    a = p.parse_args()
    msg = json.dumps(analyse(json.loads(a.plan.read_text())), indent=2, allow_nan=False)
    with a.out.open("x") as f:
        f.write(msg + "\n")
