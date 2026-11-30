# Chunk Lifecycle, Thread-Safety Model, Ownership & Memory Budgets

## 1. Explicit 10-State Chunk Lifecycle (`ElysiumChunkLifecycle`)

Every tracked world chunk progresses strictly along validated transitions in `ALLOWED_TRANSITIONS`:

```mermaid
stateDiagram-v2
    [*] --> UNLOADED
    UNLOADED --> REQUESTED : begin_new_request (gen++)
    REQUESTED --> QUEUED : Enqueued in RequestQueue
    REQUESTED --> RESOURCE_READY : Cache Hit / Procedural
    REQUESTED --> FAILED : Missing resource
    QUEUED --> LOADING : Worker slot acquired
    QUEUED --> RELEASE_PENDING : Left retained radius
    LOADING --> RESOURCE_READY : Load succeeded (gen matches)
    LOADING --> RELEASE_PENDING : Aborted / Left retained radius
    LOADING --> FAILED : Retries exhausted
    RESOURCE_READY --> ACTIVATION_PENDING : Within active radius
    RESOURCE_READY --> RELEASE_PENDING : Speculative chunk evicted
    ACTIVATION_PENDING --> ACTIVE : Main-thread instantiate + add_child
    ACTIVATION_PENDING --> RELEASE_PENDING : Cancelled before activation
    ACTIVE --> DEACTIVATION_PENDING : Left retained radius
    DEACTIVATION_PENDING --> RELEASE_PENDING : State captured
    RELEASE_PENDING --> UNLOADED : Batches + node freed & cache released
    FAILED --> REQUESTED : Explicit retry request (gen++)
    FAILED --> UNLOADED : Cleared outside radius
```

### Generation-Token Invariant

- Calling `begin_new_request()` or `bump_generation_for_abort()` increments a monotonic integer `generation`.
- Async queue completions carry the `owner_generation` recorded when the request was issued.
- If `callback_generation != current_generation` (for example, the observer teleported away and back while a worker load was still running), `transition()` rejects the stale completion and increments `stale_rejections`.

---

## 2. Thread-Safety & ResourceLoader Lifecycle Model

### Actual Godot 4 Threading Guarantees & Honest Cancellation Semantics

1. **Bounded `WorkerThreadPool` Dispatch (Zero Uncontrolled Threads):**
   - `ElysiumResourceRequestQueue` dispatches at most `max_concurrent_loads` tasks (`1..16`, default `2`) onto Godot's built-in `WorkerThreadPool` using `ResourceLoader.load(path, "", ResourceLoader.CACHE_MODE_IGNORE)`.
   - Avoiding `ResourceLoader.load_threaded_request` sidesteps internal `LoadToken` lifetime edge cases at process exit while delegating explicit resource retention to `ElysiumStreamingResourceCache`.
2. **True Pre-I/O Cancellation vs. In-Flight Result Discard:**
   - **`QUEUED` (not yet started):** Calling `cancel_owner()` when no other owners remain erases the queue entry immediately (`cancelled_queued_count += 1`) before any disk or parser work starts.
   - **`IN_FLIGHT` (worker already running):** Godot's `ResourceLoader.load()` cannot be preemptively aborted mid-parse. When all owners cancel an in-flight request, the entry is flagged `discard_on_complete = true`. Once the worker finishes, the main thread joins the completed `task_id` and drops the `Resource` reference without caching or instantiating it (`discarded_in_flight_count += 1`). If another chunk re-requests the same path before the worker finishes, `discard_on_complete` is cleared and the in-flight load is reused without duplicate I/O.
3. **Strict Main-Thread SceneTree Boundary:**
   - Worker tasks **only** decode `Resource` objects and push completion records into a `Mutex`-protected mailbox (`_completed_mailbox`).
   - `PackedScene.instantiate()`, `add_child()`, `remove_child()`, `Node.free()`, `MultiMeshInstance3D` creation, LOD visibility toggles, and signal emissions execute **exclusively on the main thread** inside `step_streaming()`.
4. **Clean Shutdown Draining:**
   - `shutdown()` / `_exit_tree()` clears queued items, marks active slots `discard_on_complete = true`, calls `WorkerThreadPool.wait_for_task_completion(task_id)` on the bounded (`<= max_concurrent_loads`) active tasks, frees chunk nodes after detaching child MultiMesh batches, and clears cache references—preventing `ObjectDB instances leaked at exit` warnings.

---

## 3. Resource Ownership, LRU Cache & Honest Memory Reporting

### Multi-Owner Pinning (`ElysiumStreamingResourceCache`)

- Every cached `res://` resource tracks a set of active chunk owners (`owners: Dictionary`).
- **Hard Invariant:** While `owners.size() > 0`, the entry is **pinned** and is never eligible for LRU eviction.
- Once `release_owner()` drops `owners.size()` to `0`, `unreferenced_since_msec` is stamped. The resource remains warm for `unload_grace_msec` (default `1500 ms`) so brief camera jitter across chunk borders hits cache in `O(1)` without disk reloads.
- If pinned resources alone exceed `max_estimated_cache_bytes` or `max_cached_resources`, `cache_budget_warning` is emitted rather than violating active ownership.

### Four-Category Memory Separation (`get_memory_snapshot()`)

1. **`engine_static_mem_bytes` / `engine_static_mem_peak_bytes`:** Measured Godot engine heap via `Performance.MEMORY_STATIC` and `Performance.MEMORY_STATIC_MAX`.
2. **`os_process_rss_bytes`:** Measured Linux resident set size from `/proc/self/statm` when available (`null` on platforms without procfs).
3. **`estimated_cache_bytes` (`estimated_cache_is_estimate = true`):** Sum of manifest-declared / analytical `estimated_bytes` for cached entries.
4. **`hardware_gpu_vram_bytes` (`null`):** Explicitly `null`—no fabricated VRAM numbers are reported.
