# PROT-485 working-memory temporal correction

The existing working_memory.py is the PROT-485 implementation. This patch
corrects its actual scheduler-dependent decay, timestamp-dependent identity
collisions and wrong-ID binding. It does not redesign the separate PROT-481
class in the package initializer or change memory-capacity/attention-policy
mathematics. The original per-buffer capacity remains int(phi^4) = 6, despite
the older comment describing rounding to 7. Frequency phi^8, decay rate 1/phi,
rehearsal boost phi^-1, gate relevance/conflict thresholds and the retention
threshold 0.1 remain in place. These are computational model rules, not
validated physiological behavior.

## Defect reproduced against exact parent source

SHA-1 Git blob 1fb38a3f956604ce585a2ec605d27e89ce88cbbd:
- Starting from activation 1, one observation after 2 seconds produced
  0.29052432318602334. Observing after 1 and 2 seconds produced
  0.15659350580358322 because the entire time since last access was repeatedly
  multiplied into the already-decayed activation.
- Two accepted encodes with a stalled timestamp returned the same ID;
  the second overwrote the first.
- Binding an absent ID followed by two present IDs returned success and
  introduced self/dangling links by zipping filtered items with unfiltered IDs.

## Temporal semantics

For an item with activation A0 at the latest actual intervention t0,
the model now evaluates A(t) = A0 exp(-lambda (t-t0)), lambda = 1/phi.
Observation does not reset t0; the anchor is reset only upon reinforcement
or a caller's explicit public activation change at the last observed time.
Partitioned observations with an identical final clock value give identical
activation, including near retention threshold. Zero-duration/rollback samples
do not evaluate an unnecessary exponential. Monotonic time feeds the decay
engine; created_at and last_accessed remain wall-time metadata. Both clock
inputs are injectable; invalid/non-finite values fail, and backward readings
are clamped to observed high-water marks. Independent system instances do
not share timing state.

Retrieval and focus decay/expire first, then apply the existing boosts only
to surviving items; expired items no longer revive through stale lookups.
Search, active contents, statistics and load also apply retention but do not
rehearse. Rehearse-all samples one time across the phonological loop. A focus
list reheats each distinct surviving ID once. The legacy public item dataclass
fields remain intact; internal timing anchors are not exported by asdict().
Calling Item.decay explicitly requires its own clock domain. For direct
public activation mutation, sample decay first at the intended intervention
instant; normal callers should use system methods instead.

New IDs retain the normal wm_<organism> prefix and golden timestamp label
for readability, but use a per-instance UUID namespace plus a non-wrapping
64-bit sequence to prevent same-instance reuse, even when the clock stalls
or the memory is cleared. Very long organism labels are bounded by a
digest label. Namespace is not authorization or a globally certified
identity. Across instances collision resistance is probabilistic; system
identity and persisted recovery are separate concerns.

Bindings require every requested ID to be present and distinct before any
reinforcement or link write. Missing IDs cannot cause partial binding,
self-link or unrelated access-count increment. Expiry, competition and
explicit clear remove links from live surviving contents/focus. A newly
encoded candidate that loses capacity competition returns an empty ID
rather than phantom success. Its processing/overflow statistics still count as
originally intended. Gate-denied attempts are unchanged. Cooperating calls
on one instance serialize through a reentrant lock; API still returns original
mutable item objects, and callers must not concurrently mutate those directly.
Query callbacks should be side-effect-free.

No durable checkpoint/restart path exists for this isolated live PROT-485
buffer at the reviewed parent. No persistence or cross-process monotonic
clock translation is fabricated. A restart creates a fresh buffer and ID
namespace; the original deep memory persistence modules are outside this
pass.

## Existing package boundary

The original package-level WorkingMemorySystem is the independent PROT-481
class (capacity 4 by default, different API). It remains unchanged. The
PROT-485 class is additionally exposed as TemporalWorkingMemorySystem and
TemporalWorkingMemoryItem, and remains in its original working_memory.py.
The checked-in package previously eagerly imported animal_synthesis.py,
which is absent at the reviewed base. Its three specific symbols now use
lazy import of the actual optional module; requesting one still reports
the genuine missing module, never a stub. Other existing deep-memory
submodules can load. The full nova_ovo root application startup was not
certified; the actual deep_memory subpackage and sibling modules were
tested independently, including preservation of PROT-481. No existing
suite directly referencing PROT-485 was found in the reviewed tree.

## Verification and timing

Run the new standard-library suite from repo root:

    python3 nova_ovo/tests/test_working_memory_temporal.py

8 suites / 7,455 explicit checks passed. This covers 1,000 seeded exact
partition cases, 200 seeded multi-intervention schedules, threshold boundary,
clock stalls/rollback/nonfinite samples, 800 independent threaded task IDs
plus shared cooperating calls, exact missing/duplicate binding refusal,
capacity eviction cleanup, unchanged constants/legacy dataclass fields and
actual package export smoke.

For the exact-source baseline benchmark:

    git show 2ec26e1b5916eaa4bf9834637bf677fc7a3ef0f1:nova_ovo/deep_memory/working_memory.py > /tmp/wm-parent.py
    python3 nova_ovo/tests/benchmark_working_memory_temporal.py --baseline /tmp/wm-parent.py

50,000 valid one-shot observations per trial; one warm-up plus five timed
trials, median, equal outcomes in both versions. Separate 50,000
zero-elapsed observations also have equal outcomes. Local Python 3.12.16,
synthetic data; no throughput claim from data loss or incorrect decay.

| Equal-outcome workload | Parent observations/sec | Corrected observations/sec |
|---|---:|---:|
| One-shot decay | 4,508,334 | 1,385,146 |
| Stalled-time repeated observation | 7,473,909 | 3,230,304 |

The correction has measurable validation/anchor overhead; it is not a
speed win for the direct scalar operation. It eliminates incorrect
scheduler-dependent attenuation and silent item loss while retaining
over one million tested valid one-shot observations/second in this
specific local microbenchmark. Whole-system latency, storage recovery,
distributed execution and physiological behavior are not certified.
Raw timing and reproduced failure probes:
working-memory-temporal-benchmark.json.
