# ResourceLoader upstream history

As of 2026-11-29, Godot has an open patch for the unchecked final
`LoadToken` release. The released 4.7.2 source still contains that path.
The Toolkit's standalone SVG workload produced no exit warning on the
tested 4.7.2 build.
[Godot PR #121025](https://github.com/godotengine/godot/pull/121025)

## Build and source provenance

| Official Linux binary `--version` | Public source tag |
| --- | --- |
| `4.6.3.stable.official.7d41c59c4` | `4.6.3-stable` at `35e80b3a8822a9df9be390814b62f44c0a9c69e8` |
| `4.7.2.stable.official.ed1daf0bf` | `4.7.2-stable` at `ed1daf0bf001b61586d9930840f2f1394092c079` |

The original official ZIPs matched the release asset SHA-256 digests,
`d0bc2113065e481c9c2c2b2c37daa4e8be3fe9e27f0ab9ab0b6096e9a37907f3`
and `cadd3204e728a35d3f13adb7fd0d7902636b79f6b95c40c265eb73b6c35329e4`,
respectively. The 4.7.2 reported commit prefix matches its source tag. The
4.6.3 binary reports a different prefix and the upstream commit API could
not resolve it. The 4.6.3 source analysis is specific to the public tag.
[4.6.3 release assets](https://github.com/godotengine/godot-builds/releases/tag/4.6.3-stable) ·
[4.7.2 release assets](https://github.com/godotengine/godot-builds/releases/tag/4.7.2-stable) ·
[Source tag comparison](https://github.com/godotengine/godot/compare/4.6.3-stable...4.7.2-stable)

## Ownership and completion order

Both source tags hold a user reference until the last request for a path
is collected and a separate reference for the running task. Under
`thread_load_mutex`, the last `load_threaded_get()` drops the user reference
and deletes the token if `unreference()` reports the final release. The
worker's ordinary completion path ignores that return value. If the
worker drops the last reference, the token can reach zero without
destruction. The local SVG logs contain exit warnings and cache
observations. They do not identify which objects produced the warning.
[4.6.3 user reference](https://github.com/godotengine/godot/blob/35e80b3a8822a9df9be390814b62f44c0a9c69e8/core/io/resource_loader.cpp#L533-L537) ·
[4.6.3 task reference](https://github.com/godotengine/godot/blob/35e80b3a8822a9df9be390814b62f44c0a9c69e8/core/io/resource_loader.cpp#L641-L655) ·
[4.6.3 consumer](https://github.com/godotengine/godot/blob/35e80b3a8822a9df9be390814b62f44c0a9c69e8/core/io/resource_loader.cpp#L791-L802) ·
[4.7.2 consumer](https://github.com/godotengine/godot/blob/ed1daf0bf001b61586d9930840f2f1394092c079/core/io/resource_loader.cpp#L985-L996)

In the ordinary successful cache-registration path, 4.6.3 sets
`THREAD_LOAD_LOADED` under the mutex, unlocks, sets up the cached resource,
and later decrements the task reference. In 4.7.2 the worker registers the
resource before publishing the final status and waking waiters, then
unlocks and decrements the reference. The shorter interval after publication
could help explain the quieter SVG runs. It still permits the same order
of reference releases, and these runs do not isolate the effect of that
change from other engine differences.
[4.6.3 worker](https://github.com/godotengine/godot/blob/35e80b3a8822a9df9be390814b62f44c0a9c69e8/core/io/resource_loader.cpp#L401-L488) ·
[4.7.2 worker](https://github.com/godotengine/godot/blob/ed1daf0bf001b61586d9930840f2f1394092c079/core/io/resource_loader.cpp#L537-L675)

| Godot change | Relevance |
| --- | --- |
| [#118824 · `f63ab5f`](https://github.com/godotengine/godot/commit/f63ab5fbd91cd0fb9a154ae8c2e51f9276a891a2) | Records when a dependency load has started and changes how overlapping loaders wait. It temporarily added another reference in `load_threaded_request()`. |
| [#119394 · `9caa818`](https://github.com/godotengine/godot/commit/9caa8180e9330bd3b815ed86997630aeb814e122) | Removes that extra reference. Its reported cache-retention regression was observed on pre-release mainline. |
| [#119757 · `374102c`](https://github.com/godotengine/godot/commit/374102cfbeedbed3d17833d22f258939cef9c6f7) and [#120077 · `b88a62f`](https://github.com/godotengine/godot/commit/b88a62f805461b746b419d8e043d5dfcc25f2dc0) | Change task waiting, status publication and duplicate registration. The ordinary completion path still discards the result of the worker's final decrement. |
| [#121025](https://github.com/godotengine/godot/pull/121025), [reviewed head `fe2c7a0`](https://github.com/godotengine/godot/commit/fe2c7a0da7e6a6a6c5e8ea7df4f6524e1ac78f35) | Open candidate that checks the return value and deletes the token at the applicable worker and teardown sites. This head is outside both compared release histories. The author reported passing upstream reproductions. The Toolkit has not run a build with this patch. |

The public thread for #120661 includes reports of zero-reference tokens
with fully paired requests and default `use_sub_threads=false`, including
a 4.6.2 timing experiment and a separate 4.7.2 nested GDScript preload
case. These are third-party results on workloads outside the Toolkit's SVG
matrix. #102476 tracks the separate case of a request left uncollected.
[4.6.2 report](https://github.com/godotengine/godot/issues/120661#issuecomment-6191742947) ·
[4.7.2 report](https://github.com/godotengine/godot/issues/120661#issuecomment-6524169611) ·
[Uncollected request issue](https://github.com/godotengine/godot/issues/102476)

## Existing Toolkit evidence

Linux headless, fresh processes, synthetic SVG textures, `CACHE_MODE_REUSE`
and `use_sub_threads=false`. Each row includes serial and 12-item batches.
Each process completed all paired requests with Godot exit 0.

| Toolkit commit | Pairs per process | Processes per version | 4.6.3 exit warning | 4.7.2 exit warning |
| --- | ---: | ---: | ---: | ---: |
| `87a9c2e29c9fa30372de15a4d5f4532e4a15bf68` | 36 | 4 | 4/4 | 0/4 |
| `1698c9f734e210005e01226a5afea8c56d97cd07` | 24 | 2 | 2/2 | 0/2 |

The Godot warning gained an object count on the newer source line. Draft
#1 updates the classifier for both spellings. The historical scan of the
raw logs also checked both warning forms. No new engine runs were needed
for this source-history comparison.
[Godot warning change](https://github.com/godotengine/godot/commit/77706bffa362623c14f51a5416f4881f8fb4b7ce) ·
[Toolkit draft #1](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/pull/1) ·
[Baseline CI](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/actions/runs/46259289890) ·
[Draft #1 CI](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/actions/runs/46279407482)

For v0.1.0, publish the Toolkit as a diagnostic project once the maintainer
has accepted the runner and this note. Preserve the two-version evidence
and the exact workload in release notes. A claim that the engine issue is
fixed needs a released build containing the change and an independent
before/after test that identifies the final token release. Windows and GPU
behavior remain outside the Toolkit runs above.
