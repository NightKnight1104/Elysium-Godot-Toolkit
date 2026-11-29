# ResourceLoader lifetime investigation

## Scope and status

The standalone probe observed `ObjectDB instances leaked at exit` in all four Linux headless runs on Godot `4.6.3.stable.official.7d41c59c4`, with all request/get pairs completed. Matched runs on `4.7.2.stable.official.ed1daf0bf` completed without the warning. The [test status](TEST_STATUS.md) records the run settings and counts.

## Working hypothesis

In the published Godot `4.6.3-stable` source, a worker can publish its completed status before releasing its last reference to the load token. If the caller releases its reference in that interval, the worker may perform the final unreference without deleting the token. This could explain retained cache entries and the observed exit warning. This is a source-level hypothesis supported by previous control observations, not an accepted upstream diagnosis. The exact relationship between the binary build and source tag, current engine behavior, and application impact still require verification.

Source reference: [Godot resource_loader.cpp, 4.6.3 tag](https://github.com/godotengine/godot/blob/35e80b3a8822a9df9be390814b62f44c0a9c69e8/core/io/resource_loader.cpp#L475-L488).

API reference: [ResourceLoader](https://docs.godotengine.org/en/stable/classes/class_resourceloader.html).

The checked [4.7.2 source](https://github.com/godotengine/godot/blob/ed1daf0bf001b61586d9930840f2f1394092c079/core/io/resource_loader.cpp#L645-L675) and [master snapshot](https://github.com/godotengine/godot/blob/7c97c297793ce4711679491d34693a5719a79ebe/core/io/resource_loader.cpp#L645-L675) still publish the status before the worker drops its token reference. The surrounding code has changed since 4.6.3. The source check and four clean runs do not establish whether the same timing window is reachable in later builds. Related upstream reports cover [requests without retrieval](https://github.com/godotengine/godot/issues/102476) and [requests with `p_use_sub_threads=true`](https://github.com/godotengine/godot/issues/120661). The standalone probe pairs each completed request with retrieval and uses `false` for `p_use_sub_threads`.

## Experiment

Use distinct synthetic texture paths. Request them with the standard threaded loading API, poll until completion, retrieve each completed request exactly once, release local references and observe cache state. Compare different batch sizes, multiple fresh processes and Godot versions. Capture full version info, renderer, exit code and logs. A cache observation alone is not proof of a leaked token; check the engine's exit diagnostics and rule out other references. Timeout or failed loads are inconclusive, not positive results.

## Next steps

1. Repeat the probe when new engine builds or materially different results warrant comparison.
2. Evaluate an independent loading queue with ownership, cancellation and renderer/thread-safety tests.
3. If warranted, prepare a personally verified report according to Godot's current contribution rules.

No upstream issue or patch is claimed to have been submitted or accepted. No claim is made about Windows, real GPU performance or universal applicability.
