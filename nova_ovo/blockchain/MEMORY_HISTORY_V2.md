# PROT-161-H: ordered memory history v2

This is an additive implementation of the existing LOOM lineage/storage direction:
PROT-153 (research/DISSERTATIO_XXXI_MEMORIA_ACTIVA.md) describes append-only
canonical memory; PROT-503 and research/DISSERTATIO_LIX_MEMORIA_PROFUNDA.md
describe deep-memory persistence and lineage. This module provides a bounded
cryptographic commitment to an ordered sequence of byte records. It does not
replace those memory engines, define biological memory, or introduce a new
consensus network.

## Why a new format

The original MemoryMerkleTree in memory_merkle.py remains byte-for-byte
unchanged. It indexes text by content hash, so duplicate text records
contribute one leaf; its root recomputes the tree using the original
hex-string hash and odd-node duplication rules. Those historical roots
remain valid under their original semantics. **Do not reinterpret v1 roots
as v2 roots.** Replaying an actual ordered event stream into v2 creates new
checkpoints. A v1 dictionary alone cannot reconstruct missing duplicates or
the full event history.

History v2 instead follows the SHA-256 Merkle-tree shape and domain separation
in [RFC 9162 §2.1](https://www.rfc-editor.org/rfc/rfc9162.html#section-2.1)
(December 2021), including leaf/branch separation, ordered positions and
non-power-of-two subtree split. Empty root is SHA-256 of empty bytes,
leaf root is SHA-256(00 || record), internal node is SHA-256(01 || left || right).
For n > 1 split at the largest power of two strictly below n. These are established
algorithms; no novelty, encryption or universal-speed claim.

## API and wire limits

Exports from nova_ovo.blockchain:
MemoryHistoryTree (single-thread in-memory), SQLiteMemoryHistory (local
durable file), HistoryCheckpoint, HistoryProof, verify_inclusion,
verify_consistency. Canonical event bytes must be determined by the caller;
there is no implicit text/JSON conversion. Inputs are immutable bytes up to
1 MiB, at most 1,048,576 leaves, and at most 21 proof siblings of 32 bytes.
Exact duplicate events occupy distinct leaf indices. If identical values
occupy adjacent positions their leaf hashes, and sometimes inclusion paths,
may coincide: this is not a distinct-event identity or unique operation ID.

HistoryCheckpoint binary is 44 bytes:
- bytes 0..3: LMH2
- bytes 4..11: unsigned count, big endian
- bytes 12..43: SHA-256 root (the RFC-shaped tree root)

HistoryProof binary is 22-byte prefix and 32 bytes per sibling:
- bytes 0..3: LMP2
- byte 4: 1 for inclusion, 2 for consistency
- bytes 5..12: index (inclusion) or previous count (consistency), unsigned BE
- bytes 13..20: current tree count, unsigned BE
- byte 21: sibling count; rest: sibling hashes in proof order

The proof envelope is application-specific, not a TLS CT wire message. All
sizes and mode discriminators are validated; extra/missing bytes, surplus
siblings, invalid indexes, invalid checkpoint roots, forged paths and declining
counts are rejected. For empty-prefix consistency the proof is empty; equal
size requires exactly equal roots and empty proof. This proves prefix
preservation **relative to an independently trusted earlier head**. The root
and count must remain together. A checkpoint does not authenticate its
publisher or log identity.

Example:

    from nova_ovo.blockchain import SQLiteMemoryHistory, HistoryProof

    # Dedicated local database; trusted is an externally retained checkpoint.
    with SQLiteMemoryHistory("dedicated-history.sqlite", trusted=trusted) as log:
        previous = log.checkpoint()
        current = log.append(canonical_event_bytes, expected=previous)
        checkpoint, proof = log.inclusion_receipt(previous.count, current.count)
        assert proof.verify_leaf(canonical_event_bytes, checkpoint)
        _, head, extension = log.consistency_receipt(previous.count, current.count)
        assert extension.verify_prefix(previous, head)
        wire = extension.encode()
        assert HistoryProof.decode(wire).verify_prefix(previous, head)

The paired receipt methods return heads and paths from the same read snapshot.
A caller must retain the externally trusted head rather than replacing it
with the historical head offered by the log. Path-only methods are also
available. Roots can be reconstructed at any prior retained prefix count.

## Incremental indexed frontier

Each append creates the new leaf position. Complete subtrees are stored by
(level, position); binary carry merges complete siblings. The set bits of
the count identify the active frontier. Current/past roots fold aligned
complete subtree commitments rather than replaying all records. With n leaves,
there are fewer than 2n stored digests, O(log n) worst-case append/root,
and amortized fewer than two stored nodes per additional leaf. Proof paths
are logarithmic size. This trades index storage for bounded root/query cost;
it does not compress or recover the event payload itself.

SQLite uses one dedicated file, WAL journaling, synchronous FULL, a single
BEGIN IMMEDIATE append transaction for node and count mutations, and
snapshot reads. Open audits every stored node by default (O(n) reads); audit
can be explicitly disabled for a locally trusted cache, which sacrifices
structural integrity checks. A previously trusted checkpoint passed to
open must match a retained prefix; rollback to a valid older database or a
fork of the trusted prefix is denied. Without a trusted head retained
outside the database, arbitrary coherent rewrites or replacement by an older
valid database cannot be distinguished. The database itself must be protected
by OS permissions, storage policy, and the application's authorization.
Do not share the same connection across threads or with unrelated schemas.

Optional expected-head compare-and-append rejects a stale writer rather
than silently appending after a competing writer. If the commit returned no
acknowledgment, reopen and reconcile the exact previous count/position and
consistency proof before attempting again. This is not universal exactly-once
idempotency; callers with external side effects need a separate governed
operation identity and receipt. The tests kill subprocesses both before and
after commit to demonstrate the bounded local recovery contract, not
hardware power-loss durability.

Only commitments and node metadata are stored by this history component;
caller storage remains responsible for the actual bytes. Hash commitments
do not provide confidentiality and can expose membership of known/low-entropy
data. Use application encryption/authentication before commitment where
needed, and bind the version, count, root, and log identity into independently
trusted signed/checkpointed records according to your real protocol.

## Verification

Run from repo root with Python 3.12 (standard library only):

    python3 nova_ovo/tests/test_memory_history_v2.py
    python3 nova_ovo/tests/benchmark_memory_history_v2.py

8 suites / 23,212 explicit checks passed. Includes independent naive roots,
RFC 9162 example sibling ordering, duplicate history, boundaries through
10,001 records, strict binary roundtrip and malformed cases, inclusion and
consistency tamper, equal-size fork rejection, SQLite audit/reopen,
process termination before/after commit, two competing processes, and
trusted-prefix snapshot rollback detection. Original v1 module hash
unchanged; actual blockchain subpackage exports smoke-tested with all
original sibling source modules. Not the full organism application suite,
Motoko, chain, remote service, or key-management verification.

## Synthetic benchmark

Two deterministic unique-record streams (18-byte ASCII event IDs) of 1,000
and 10,000 events. Actual original v1 add plus full root every event;
indexed v2 add plus root every event; independent naive v2 root recompute
at every event. The v2 final root matches the independent naive v2 reference.
v1 and v2 are deliberately different formats, so v1 roots are not compared
for equality. The benchmark separately tests 1,000 inclusion + consistency
proof generation and verification pairs, with query heads, and durable SQLite
append/receipt and audited reopen. Measured local process wall time,
Python 3.12.16 standard library, synthetic data, no network or chain.

| Metric | 1k | 10k |
|---|---:|---:|
| Original v1 add + root seconds | 0.311 | 41.276 |
| Indexed v2 add + root seconds | 0.0084 | 0.1223 |
| Independent naive v2 add + root seconds | 0.572 | 80.699 |
| Indexed v2 events/sec | 119,040 | 81,756 |
| Durable SQLite add + root seconds | 0.0376 | 0.6991 |
| Durable SQLite events/sec | 26,613 | 14,304 |
| In-memory proof pairs/sec | 16,291 | 5,282 |
| SQLite proof pairs/sec | 4,762 | 3,876 |
| Mean pair proof digest bytes | 638.69 | 872.80 |
| Indexed v2 digest bytes only | 63,808 | 639,840 |
| V1 hex hash bytes only | 64,000 | 640,000 |
| SQLite closed file bytes | 98,304 | 921,600 |
| SQLite audited reopen seconds | 0.0115 | 0.0695 |

At 10k this measured approximately 337 times faster than original v1
add-and-recompute and 660 times faster than equivalent naive v2. The
comparison is specifically **repeated root after every append**, not legacy
append without a root query, not random workload latency, and not a
production throughput promise. Storage digest-byte counts exclude Python
object overhead and legacy text payload; SQLite file size includes indexes
and page overhead. Reproduce on target deployment to establish real capacity,
durability and p95 latency. Raw local measurements:
memory-history-v2-benchmark.jsonl.

## Additive range receipts

LMH2 now also supports bounded contiguous range receipts over the unchanged
checkpoint root. See [MEMORY_RANGE_V2.md](MEMORY_RANGE_V2.md) for the separate
LMR2 envelope, exact limits, benchmark and caller trust requirements.
