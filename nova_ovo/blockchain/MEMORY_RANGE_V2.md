# LMH2 contiguous range commitments

This additive format is built on the existing PROT-161-H ordered history v2.
LMH2 checkpoints, inclusion proofs, consistency proofs, original Merkle
implementation, hashes, database schema and prior stored roots are unchanged.
This is a standard Merkle range-proof application of the existing RFC-shaped
history, not a claim of a new primitive, encryption, semantic memory or
biological computation.

## Algorithm and bounds

Given a trusted checkpoint with n leaves and a requested nonempty range
[first, first + length), walk the existing RFC-shaped binary tree. Skip every
fully covered subtree and emit the digest of every maximal disjoint subtree
in canonical left-to-right traversal. The verifier computes the requested
leaves from caller-provided ordered bytes and combines them with the disjoint
digests, consuming every proof node exactly once. The reconstructed root must
equal the separately trusted original LMH2 root for the exact count.

At most two boundary paths are traversed, so the number of proof digests is
logarithmically bounded in n. Generation uses the existing indexed complete
subtrees and never loads the requested payloads; a conservative bound for
indexed lookups is O(log² n), including the reconstruction of non-power-of-two
subtrees and checkpoint. Verification hashes O(length + log n) tree nodes plus
the input bytes. The history itself continues to store commitments, not the
event payloads. A proof cannot retrieve or recover missing payload bytes.

- Total history: existing cap 1,048,576 leaves.
- Range: 1–4,096 ordered records.
- Caller payload: existing cap of 1 MiB per immutable bytes record and 16 MiB
  total supplied bytes across the range. The limit is checked before hashing.
- Maximum outside siblings: 42 SHA-256 digests; canonical count is also
  determined from range geometry. Actual count is usually smaller.
- Wire maximum: 29 + 42 × 32 = 1,373 bytes, excluding records and checkpoint.

The separate LMR2 envelope is fixed-width and big-endian: magic (4 bytes),
first (8), length (8), checkpoint size (8), outside-digest count (1), followed
by 32-byte digests. The constructor and decoder reject invalid positions,
noncanonical lengths, unknown magic, surplus and missing bytes. No existing
LMP2 wire format or LMH2 checkpoint is altered.

The older inclusion receipt remains preferable for one isolated leaf: range
proofs have seven additional envelope bytes. This implementation handles a
contiguous range, not arbitrary sparse multi-index selections.

## Public API

```python
from nova_ovo.blockchain import SQLiteMemoryHistory, HistoryRangeProof

# Caller must have an independently retained trusted LMH2 checkpoint and
# corresponding ordinary canonical record bytes; do not accept a supplied
# current checkpoint as evidence of its own authenticity.
with SQLiteMemoryHistory("dedicated-history.sqlite", trusted=trusted) as log:
    head, proof = log.range_receipt(first, length, trusted.count)
    assert head == trusted
    packet = proof.encode()
    assert HistoryRangeProof.decode(packet).verify(ordered_records, trusted)
```

Memory and SQLite receipts use the existing read transaction. A later append
does not change an old range or its checkpoint. Range proofs establish ordered
membership relative to a trusted root, not source identity, current freshness,
confidentiality, exclusive ownership or a proof that the bytes can be retrieved
from this history. Hash commitments are not encryption. Use established
authenticated encryption separately for confidential payloads.

## Reproducible measured comparison

Run from the checkout:
```sh
python nova_ovo/tests/test_memory_history_v2.py
python nova_ovo/tests/test_memory_range_v2.py
python nova_ovo/tests/benchmark_memory_range_v2.py
```

The local benchmark uses deterministic 40-byte ordinary synthetic records,
Python 3.12, five timing repetitions (median), and independently recomputes
the complete reference root before each store's comparison. It measures
generation and verification separately. Independent inclusion path generation
is measured both with the existing per-proof API and in one shared read
transaction, so the comparison also isolates redundant path work. Both methods
prove the same ordered records and trusted LMH2 root.

See `memory-range-v2-benchmark.jsonl` for the eight measured rows. Proof wire
bytes exclude payloads and checkpoint equally for both methods. For a 64-record
range in memory, independent inclusion proofs use 36,224 bytes vs 541 bytes for
the range; for the maximum 4,096-record range in 65,537 leaves (worst boundary
found for that shape), 2,318,336 bytes vs 669. In the 8,193-leaf local SQLite
history the analogous maximum range uses 1,925,120 bytes vs 477. One isolated
record costs seven extra bytes. Ratios are observed on this host, not universal
service performance guarantees or hosted ledger benchmarks.
