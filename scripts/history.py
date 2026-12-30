"""Read, append, and summarize project-local print-history.jsonl records.

Closes the empirical feedback loop without ML complexity or credentials:
tracks slicer time/mass bias, observed dimensional fit offsets, and recurring
failure modes grouped by printer, nozzle, and filament.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date
import json
import math
from pathlib import Path
import statistics

FORBIDDEN_KEYS = frozenset(
    {
        "access_code",
        "password",
        "token",
        "api_key",
        "secret",
        "cookie",
        "serial",
        "ip",
        "ip_address",
        "lan_code",
        "email",
    }
)

SCHEMA_FIELDS = (
    "date",
    "project_sha256",
    "printer",
    "nozzle_mm",
    "filament",
    "plate",
    "studio_version",
    "orientation",
    "settings",
    "predicted_minutes",
    "actual_minutes",
    "predicted_grams",
    "actual_grams",
    "fit",
    "failures",
    "noise",
    "temperature",
    "changes",
    "evidence",
)


def _check_safe(obj, prefix: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            low = str(k).strip().lower()
            if low in FORBIDDEN_KEYS:
                raise ValueError(
                    f"Refusing sensitive key {prefix + low!r} in print-history.jsonl"
                )
            _check_safe(v, prefix=f"{prefix}{low}.")
    elif isinstance(obj, list):
        for item in obj:
            _check_safe(item, prefix=prefix)


def load_history(path: Path) -> list[dict]:
    """Load valid JSONL rows from print-history.jsonl."""
    p = Path(path)
    if not p.is_file():
        return []
    rows: list[dict] = []
    for lineno, raw in enumerate(
        p.read_text(encoding="utf-8", errors="replace").splitlines(), 1
    ):
        line = raw.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON on line {lineno} of {p}: {exc}") from exc
        if not isinstance(item, dict):
            raise ValueError(f"Expected JSON object on line {lineno} of {p}")
        _check_safe(item)
        rows.append(item)
    return rows


def append_record(path: Path, record: dict) -> dict:
    """Validate and append one print-history.jsonl observation."""
    if not isinstance(record, dict):
        raise ValueError("History record must be a JSON object")
    _check_safe(record)
    out = {k: record.get(k) for k in SCHEMA_FIELDS}
    for k, v in record.items():
        if k not in out:
            out[k] = v
    if not out.get("date"):
        out["date"] = date.today().isoformat()
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(out, allow_nan=False, sort_keys=False) + "\n")
    return out


def _matches_filter(
    row: dict,
    printer: str | None,
    nozzle_mm: float | None,
    filament: str | None,
) -> bool:
    if printer:
        rp = str(row.get("printer") or "").lower()
        if not rp or (printer.lower() not in rp and rp not in printer.lower()):
            return False
    if nozzle_mm is not None:
        rn = row.get("nozzle_mm")
        if rn is None:
            return False
        try:
            if not math.isclose(float(rn), float(nozzle_mm), abs_tol=0.02):
                return False
        except (TypeError, ValueError):
            return False
    if filament:
        rf = str(row.get("filament") or "").lower()
        if not rf or (filament.lower() not in rf and rf not in filament.lower()):
            return False
    return True


def _finite_float(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _extract_fit_entries(fit_field) -> list[tuple[str, float]]:
    """Extract (normalized_key, offset_mm) pairs from structured fit records."""
    found: list[tuple[str, float]] = []
    if isinstance(fit_field, dict):
        if "key" in fit_field and "offset_mm" in fit_field:
            val = _finite_float(fit_field["offset_mm"])
            if val is not None:
                found.append((str(fit_field["key"]).strip().lower(), val))
        else:
            for k, v in fit_field.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                    found.append((str(k).strip().lower(), float(v)))
                elif isinstance(v, dict) and "offset_mm" in v:
                    val = _finite_float(v["offset_mm"])
                    if val is not None:
                        found.append((str(k).strip().lower(), val))
    elif isinstance(fit_field, list):
        for item in fit_field:
            found.extend(_extract_fit_entries(item))
    return found


def _positive_float(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0.0 else None


def summarize_history(
    path: Path,
    printer: str | None = None,
    nozzle_mm: float | None = None,
    filament: str | None = None,
) -> dict:
    """Compute empirical time/mass bias, fit offsets, and failure counts."""
    all_rows = load_history(Path(path))
    rows = [r for r in all_rows if _matches_filter(r, printer, nozzle_mm, filament)]

    time_ratios: list[float] = []
    mass_ratios: list[float] = []
    fit_samples: dict[str, list[float]] = defaultdict(list)
    failures: Counter[str] = Counter()

    for r in rows:
        pm = _positive_float(r.get("predicted_minutes"))
        am = _positive_float(r.get("actual_minutes"))
        if pm and am:
            time_ratios.append(am / pm)
        pg = _positive_float(r.get("predicted_grams"))
        ag = _positive_float(r.get("actual_grams"))
        if pg and ag:
            mass_ratios.append(ag / pg)
        for key, off in _extract_fit_entries(r.get("fit")):
            fit_samples[key].append(off)
        fail = r.get("failures")
        if isinstance(fail, str) and fail.strip():
            failures[fail.strip().lower()] += 1
        elif isinstance(fail, list):
            for f in fail:
                if isinstance(f, str) and f.strip():
                    failures[f.strip().lower()] += 1

    n = len(rows)
    if n == 0:
        confidence = "none"
    elif n < 3:
        confidence = "low"
    elif n < 10:
        confidence = "medium"
    else:
        confidence = "high"

    time_med = round(statistics.median(time_ratios), 4) if time_ratios else None
    mass_med = round(statistics.median(mass_ratios), 4) if mass_ratios else None

    fit_offsets = {
        k: {
            "median_offset_mm": round(statistics.median(vals), 4),
            "min_mm": round(min(vals), 4),
            "max_mm": round(max(vals), 4),
            "samples": len(vals),
        }
        for k, vals in sorted(fit_samples.items())
    }

    return {
        "history_path": str(path),
        "filters": {
            "printer": printer,
            "nozzle_mm": nozzle_mm,
            "filament": filament,
        },
        "total_records": len(all_rows),
        "matched_records": n,
        "confidence": confidence,
        "time_samples": len(time_ratios),
        "time_ratio_median": time_med,
        "time_bias_pct": round((time_med - 1.0) * 100.0, 2)
        if time_med is not None
        else None,
        "mass_samples": len(mass_ratios),
        "mass_ratio_median": mass_med,
        "mass_bias_pct": round((mass_med - 1.0) * 100.0, 2)
        if mass_med is not None
        else None,
        "fit_offsets_mm": fit_offsets,
        "failure_counts": dict(failures.most_common()),
    }


def apply_bias(seconds: float, grams: float, summary: dict) -> dict:
    """Return advisory bias-adjusted time and mass without overwriting slicer totals."""
    t_ratio = summary.get("time_ratio_median")
    m_ratio = summary.get("mass_ratio_median")
    return {
        "confidence": summary.get("confidence", "none"),
        "matched_records": summary.get("matched_records", 0),
        "time_bias_pct": summary.get("time_bias_pct"),
        "mass_bias_pct": summary.get("mass_bias_pct"),
        "advisory_seconds": round(seconds * t_ratio, 2)
        if t_ratio is not None
        else None,
        "advisory_grams": round(grams * m_ratio, 3) if m_ratio is not None else None,
        "failure_counts": summary.get("failure_counts", {}),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_sum = sub.add_parser("summary", help="Summarize empirical deltas from history")
    p_sum.add_argument("history", type=Path)
    p_sum.add_argument("--printer", default=None)
    p_sum.add_argument("--nozzle", type=float, default=None)
    p_sum.add_argument("--filament", default=None)

    p_app = sub.add_parser("append", help="Append one JSON observation to history")
    p_app.add_argument("history", type=Path)
    p_app.add_argument("--json", required=True, help="JSON object string to append")

    args = ap.parse_args()
    if args.cmd == "summary":
        print(
            json.dumps(
                summarize_history(
                    args.history,
                    printer=args.printer,
                    nozzle_mm=args.nozzle,
                    filament=args.filament,
                ),
                indent=2,
            )
        )
        return 0
    if args.cmd == "append":
        rec = json.loads(args.json)
        out = append_record(args.history, rec)
        print(json.dumps(out, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
