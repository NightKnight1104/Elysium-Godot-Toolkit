# ResourceLoader lifetime investigation

## Scope and status

A prior AI-assisted investigation during development of a private Godot project observed intermittent `ObjectDB instances leaked at exit` warnings involving `RefCounted` objects with reference count zero. Independent diagnostic work reproduced a similar warning in correctly paired threaded resource-loading control probes. These observations motivate this standalone investigation; raw private-project logs and code are not included. The new standalone probe has not yet been executed or shown to reproduce the symptom.

## Working hypothesis

In the published Godot `4.6.3-stable` source, a worker can publish its completed status before releasing its last reference to the load token. If the caller releases its reference in that interval, the worker may perform the final unreference without deleting the token. This could explain retained cache entries and the observed exit warning. This is a source-level hypothesis supported by previous control observations, not an accepted upstream diagnosis. The exact relationship between the binary build and source tag, current engine behavior, and application impact still require verification.

Source reference: [Godot resource_loader.cpp, 4.6.3 tag](https://github.com/godotengine/godot/blob/35e80b3a8822a9df9be390814b62f44c0a9c69e8/core/io/resource_loader.cpp#L475-L488).

API reference: [ResourceLoader](https://docs.godotengine.org/en/stable/classes/class_resourceloader.html).

## Experiment

Use distinct synthetic texture paths. Request them with the standard threaded loading API, poll until completion, retrieve each completed request exactly once, release local references and observe cache state. Compare different batch sizes, multiple fresh processes and Godot versions. Capture full version info, renderer, exit code and logs. A cache observation alone is not proof of a leaked token; check the engine's exit diagnostics and rule out other references. Timeout or failed loads are inconclusive, not positive results.

## Next steps

1. Run this standalone probe and record exact reproducible results, including unsuccessful attempts.
2. Check current stable Godot and existing upstream reports/fixes.
3. Evaluate an independent loading queue that avoids the affected API pattern, with ownership, cancellation and renderer/thread-safety tests. A robust queue is not included in this initial version.
4. If warranted, prepare a personally verified report according to Godot's current contribution rules.

No upstream issue or patch is claimed to have been submitted or accepted. No claim is made about Windows, real GPU performance or universal applicability.
