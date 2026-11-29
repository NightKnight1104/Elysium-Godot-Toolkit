# Elysium Godot Toolkit

An early-stage collection of independent tools and diagnostic examples for Godot 4. The focus is reproducible resource-loading diagnostics, rendering quality assurance and practical performance investigation.

## Available now: ResourceLoader diagnostic probe

The `repro/` project exercises correctly paired threaded texture requests and records cache retention after the caller releases its references. All test textures are synthetic and included. It is intended to help investigate a suspected LoadToken lifetime race in Godot 4.6.3, not to assert that every retained resource is a leak.

See [the investigation notes](docs/resource-loader-investigation.md) for the hypothesis, previous observations and limitations. The standalone probe is a newly written, **not yet runtime-validated** first version. No production workaround is shipped yet.

## Run

With Godot 4 installed, open a terminal in this repository. Replace `godot` with the executable path if necessary.

```sh
godot --headless --path repro --editor --import
godot --headless --path repro --verbose --fixed-fps 60 --script probe.gd -- --cycles=60 --batch-size=12
```

Run the import first, then the probe in a fresh process. To capture evidence on Linux/macOS, redirect both output streams to a local file (`> probe.log 2>&1`). Do not publish logs without removing machine-specific paths or other private information. The probe prints `Engine.get_version_info()`, successful request/get pairs, failure counts and cache observations. Inspect the engine's exit diagnostics as well. A run without warnings does not disprove a timing-dependent race. Try multiple fresh processes and different batch sizes; repeat with the latest stable Godot build before reporting an upstream issue.

## Repeatable diagnostic runner

With Python 3.10+ and Godot 4 available:

```sh
python3 tools/run_probe.py --godot godot --cycles 60 --batch-size 12 --repeats 3 --output evidence/first
python3 -m unittest discover -s tests -v
```

The runner imports an isolated temporary copy, starts fresh Godot processes with separate XDG profiles on Unix, and saves raw logs, exit codes, elapsed time and a JSON summary. Use a new output directory for each experiment. An incomplete run, engine error, timeout or mismatched request count is marked inconclusive and returns a nonzero runner exit code. A completed run that observes a leak warning is explicitly classified as such; success of the experiment is not proof of leak-free engine behavior.

[Diagnostic CI](../../actions) runs Python tests and bounded Godot smoke experiments on 4.6.3 and 4.7.2. The first workflow runs must be inspected before claiming engine compatibility. See [test status](docs/TEST_STATUS.md) and [contribution guidance](CONTRIBUTING.md).

## Roadmap

See [ROADMAP.md](ROADMAP.md) for milestones and release gates.

## Status and scope

Initial development; no external adoption or downstream dependencies are claimed. This repository is separate from the private game that motivated the investigation. It contains no game source, game assets or private development history. Contributions and reproducible test results are welcome. This initial draft is AI-assisted and awaits maintainer runtime validation; respect each upstream project's contribution rules.

MIT license; see [LICENSE](LICENSE).
