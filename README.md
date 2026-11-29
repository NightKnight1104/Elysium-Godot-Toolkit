# Elysium Godot Toolkit

An early-stage collection of independent tools and diagnostic examples for Godot 4. The focus is reproducible resource-loading diagnostics, rendering quality assurance and practical performance investigation.

## Available now: ResourceLoader diagnostic probe

The `repro/` project exercises correctly paired threaded texture requests and records cache retention after the caller releases its references. All test textures are synthetic and included. It is intended to help investigate a suspected LoadToken lifetime race in Godot 4.6.3, not to assert that every retained resource is a leak.

The standalone probe completed Linux headless experiments on Godot 4.6.3 and 4.7.2. See the [test status](docs/TEST_STATUS.md) for the exact builds and observed outcomes, and the [investigation notes](docs/resource-loader-investigation.md) for the hypothesis and limits. The toolkit currently ships the probe and runner.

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

The runner imports an isolated temporary copy, starts fresh Godot processes with separate XDG profile directories, and saves raw logs, exit codes, elapsed time and a JSON summary. Profile isolation was verified on Linux. Use a new output directory for each experiment. An interrupted or incomplete experiment returns a nonzero runner exit code. A completed experiment can record a leak warning and still return exit code zero.

[Diagnostic CI](../../actions) runs Python tests and bounded Godot smoke experiments on 4.6.3 and 4.7.2. See [test status](docs/TEST_STATUS.md) for verified workflow results and [contribution guidance](CONTRIBUTING.md) for reporting results.

## Roadmap

See [ROADMAP.md](ROADMAP.md) for milestones and release gates.

## Status and scope

Initial development. Contributions and reproducible test results are welcome. The probe and runner are AI-assisted. Follow each upstream project's contribution rules.

MIT license; see [LICENSE](LICENSE).
