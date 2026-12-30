# Running on a new computer

Extract the 3d-print-optimiser folder under the skill directory used by your agent, for example ~/.agents/skills/. Keep SKILL.md directly inside that folder. Restart the agent if it caches available skills. No printer credentials or network access are needed for the local tools.

First read four-gates.md. Run `python3 -B scripts/gates/defaults.py --doctor` to inspect local Python, Bambu Studio, and solver readiness without reading credentials. Then run `scripts/gates/defaults.py` for a new model, or add `--project` for an existing editable 3MF. Resolve the saved Studio machine, nozzle, surface, process and filament before requesting any missing information. Keep all generated profiles and artefacts project-local. For the four-gate path use the built-in SciPy solver or compile fast.c with SuiteSparse. CalculiX and gmsh apply to the older simulation workflow.

Start with a copy of an editable design and the printer owner’s native slicer project. Supply the printer and nozzle, filament, mating surfaces, installed orientation, loads and clearances when known. Keep other users’ project data outside the skill. If no machine is identified, show geometric alternatives only. Never infer a machine or material from this package.

- Python 3.11 or newer is recommended. Cost ranking from normalised CSV uses the standard library.
- For the default four-gate orthotropic FEA and mesh helpers, install numpy, scipy and trimesh in a project virtual environment (optional SuiteSparse accelerates large grids via `fast.c`; no CalculiX or Gmsh required). CadQuery or build123d is optional for editable CAD and assembly checks. External `gmsh` and CalculiX `ccx` are optional and needed only for the legacy solid/twist/stress-view/riser workflow (`simulate.py`, `static_twist.py`, `stress_view.py`, `relieve.py`). Additional native libraries may be needed by the operating system. No external solver executable or slicer is bundled.
- The Bambu helper accepts a verified P2S 0.4 mm PLA Basic template. Set BAMBU_STUDIO to the absolute executable if discovery fails. Use other native slicers through the portable interface in lightweight.md. Only the documented print-path dialect and material profile are built in. A different manufacturer or polymer needs applicable data and a compatible parser.
- From the extracted skill folder run `python3 -B -m unittest discover -s tests` with the analysis dependencies installed. Run `python3 -B scripts/lightweight.py --help` for the vendor-independent results interface.

Example request for a new project

> Compare my original with lighter and faster versions. Preserve the mating surfaces and screw access. Try thinner walls, bracing and material removal. Use the supplied slicer profile. Show me the trade-offs and flag any missing load or material evidence. Do not send a job to the printer.
