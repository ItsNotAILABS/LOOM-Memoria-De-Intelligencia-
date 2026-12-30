"""PROT-161-H ordered history v2. SHA-256 commitments, not encryption.

The existing MemoryMerkleTree and its historical roots are a different format.
This module uses RFC 9162 section 2.1 Merkle tree semantics over opaque bytes.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import hmac
import sqlite3

VERSION = b"LMH2"
MAX_LEAVES = 1 << 20
MAX_EVENT_BYTES = 1 << 20
MAX_PROOF_HASHES = 21
MAX_RANGE_LEAVES = 4096
MAX_RANGE_BYTES = 16 << 20
MAX_RANGE_HASHES = 2 * MAX_PROOF_HASHES
EMPTY = hashlib.sha256(b"").digest()


def leaf_hash(data):
    if type(data) is not bytes or len(data) > MAX_EVENT_BYTES:
        raise ValueError("event must be bounded immutable bytes")
    return hashlib.sha256(b"\x00" + data).digest()


def branch(left, right):
    return hashlib.sha256(b"\x01" + left + right).digest()


def _valid_hash(value):
    return type(value) is bytes and len(value) == 32


def _uint(value, maximum=MAX_LEAVES):
    return type(value) is int and 0 <= value <= maximum


def _split(size):
    return 1 << ((size - 1).bit_length() - 1)


@dataclass(frozen=True)
class HistoryCheckpoint:
    count: int
    root: bytes

    def __post_init__(self):
        if not _uint(self.count) or not _valid_hash(self.root):
            raise ValueError("invalid history checkpoint")
        if self.count == 0 and self.root != EMPTY:
            raise ValueError("invalid empty root")

    def encode(self):
        return VERSION + self.count.to_bytes(8, "big") + self.root

    @classmethod
    def decode(cls, wire):
        if type(wire) is not bytes or len(wire) != 44 or wire[:4] != VERSION:
            raise ValueError("invalid checkpoint wire format")
        return cls(int.from_bytes(wire[4:12], "big"), wire[12:])


def _proof_is_valid(proof):
    return (type(proof) in (list, tuple) and len(proof) <= MAX_PROOF_HASHES
            and all(_valid_hash(node) for node in proof))


@dataclass(frozen=True)
class HistoryProof:
    """Canonical bounded proof serialization; roots come from trusted checkpoints."""
    kind: int  # 1 inclusion, 2 prefix consistency
    first: int  # zero-based index for inclusion, old count for consistency
    size: int
    siblings: tuple

    def __post_init__(self):
        if (type(self.kind) is not int or self.kind not in (1, 2)
                or not _uint(self.size) or not _uint(self.first, self.size)
                or (self.kind == 1 and self.first == self.size)
                or type(self.siblings) is not tuple or not _proof_is_valid(self.siblings)):
            raise ValueError("invalid proof envelope")
        if self.kind == 2 and self.first in (0,self.size) and self.siblings:
            raise ValueError("nonempty trivial consistency proof")

    def encode(self):
        return (b"LMP2" + bytes([self.kind]) + self.first.to_bytes(8, "big")
                + self.size.to_bytes(8, "big") + bytes([len(self.siblings)])
                + b"".join(self.siblings))

    @classmethod
    def decode(cls, wire):
        if (type(wire) is not bytes or len(wire) < 22
                or len(wire) > 22 + 32 * MAX_PROOF_HASHES
                or wire[:4] != b"LMP2" or len(wire) != 22 + 32 * wire[21]):
            raise ValueError("invalid proof wire format")
        return cls(wire[4], int.from_bytes(wire[5:13], "big"),
                   int.from_bytes(wire[13:21], "big"),
                   tuple(wire[i:i+32] for i in range(22, len(wire), 32)))

    def verify_leaf(self, data, checkpoint):
        return (self.kind == 1 and type(checkpoint) is HistoryCheckpoint
                and checkpoint.count == self.size
                and verify_inclusion(data, self.first, checkpoint, self.siblings))

    def verify_prefix(self, previous, current):
        return (self.kind == 2 and type(previous) is HistoryCheckpoint
                and type(current) is HistoryCheckpoint and previous.count == self.first
                and current.count == self.size
                and verify_consistency(previous, current, self.siblings))


def _range_bounds(first, length, size):
    return (_uint(size) and _uint(first, size)
            and type(length) is int and 1 <= length <= MAX_RANGE_LEAVES
            and first + length <= size)


def _outside_range(start, size, first, end):
    # Canonical left-to-right maximal disjoint RFC-shaped subtrees. Interior
    # nodes need no external proof, so generation never walks the range leaves.
    if start + size <= first or start >= end:
        yield start, size
        return
    if first <= start and start + size <= end:
        return
    k = _split(size)
    yield from _outside_range(start, k, first, end)
    yield from _outside_range(start + k, size - k, first, end)


@dataclass(frozen=True)
class HistoryRangeProof:
    """Contiguous positional range in one existing LMH2 checkpoint.

    Only maximal outside subtrees are committed. The caller provides ordered
    canonical records and a separately trusted checkpoint; the history still
    stores hashes only. Neither log identity nor publisher is authenticated.
    """
    first: int
    length: int
    size: int
    siblings: tuple

    def __post_init__(self):
        if (not _range_bounds(self.first, self.length, self.size)
                or type(self.siblings) is not tuple
                or len(self.siblings) > MAX_RANGE_HASHES
                or not all(_valid_hash(node) for node in self.siblings)):
            raise ValueError("invalid range proof envelope")
        expected = sum(1 for _ in _outside_range(0, self.size, self.first,
                                                self.first + self.length))
        if len(self.siblings) != expected:
            raise ValueError("noncanonical range proof length")

    def encode(self):
        return (b"LMR2" + self.first.to_bytes(8, "big")
                + self.length.to_bytes(8, "big") + self.size.to_bytes(8, "big")
                + bytes([len(self.siblings)]) + b"".join(self.siblings))

    @classmethod
    def decode(cls, wire):
        if (type(wire) is not bytes or len(wire) < 29
                or len(wire) > 29 + 32 * MAX_RANGE_HASHES
                or wire[:4] != b"LMR2" or len(wire) != 29 + 32 * wire[28]):
            raise ValueError("invalid range proof wire format")
        return cls(int.from_bytes(wire[4:12], "big"),
                   int.from_bytes(wire[12:20], "big"),
                   int.from_bytes(wire[20:28], "big"),
                   tuple(wire[i:i+32] for i in range(29, len(wire), 32)))

    def verify(self, records, checkpoint):
        return verify_range(records, checkpoint, self)


def verify_range(records, checkpoint, proof):
    """Reconstruct the original root from a bounded ordered byte batch."""
    if (type(checkpoint) is not HistoryCheckpoint
            or type(proof) is not HistoryRangeProof
            or checkpoint.count != proof.size
            or type(records) not in (list, tuple)
            or len(records) != proof.length):
        return False
    # Validate entire input budget before hashing any payload. Immutable bytes
    # only; arbitrary iterators and implicit conversions are not accepted.
    # Freeze only a bounded position sequence before validating, even if a
    # caller changes its list concurrently. The byte objects are immutable.
    events = tuple(records[:proof.length + 1])
    if len(events) != proof.length:
        return False
    used = 0
    for event in events:
        if type(event) is not bytes or len(event) > MAX_EVENT_BYTES:
            return False
        used += len(event)
        if used > MAX_RANGE_BYTES:
            return False
    end = proof.first + proof.length
    cursor = [0]

    def recover(start, size):
        if start + size <= proof.first or start >= end:
            return _take(proof.siblings, cursor)
        if size == 1:
            return leaf_hash(events[start - proof.first])
        k = _split(size)
        return branch(recover(start, k), recover(start + k, size - k))

    try:
        root = recover(0, proof.size)
        return (cursor[0] == len(proof.siblings)
                and hmac.compare_digest(root, checkpoint.root))
    except (TypeError, ValueError, IndexError):
        return False


def _take(proof, cursor):
    if cursor[0] >= len(proof):
        raise ValueError("short proof")
    node = proof[cursor[0]]
    cursor[0] += 1
    return node


def verify_inclusion(data, index, checkpoint, proof):
    """Strict proof syntax and positional inclusion; duplicate contents allowed."""
    if (type(checkpoint) is not HistoryCheckpoint or not _uint(index)
            or index >= checkpoint.count or not _proof_is_valid(proof)):
        return False
    try:
        digest = leaf_hash(data)
        cursor = [0]

        def recover(i, n):
            if n == 1:
                return digest
            k = _split(n)
            if i < k:
                left = recover(i, k)
                return branch(left, _take(proof, cursor))
            right = recover(i - k, n - k)
            return branch(_take(proof, cursor), right)

        calculated = recover(index, checkpoint.count)
        return cursor[0] == len(proof) and hmac.compare_digest(calculated, checkpoint.root)
    except (TypeError, ValueError):
        return False


def verify_consistency(previous, current, proof):
    """Validate prefix preservation given a previously trusted checkpoint.

    Empty tree is always a prefix. Equal-size heads must have identical roots.
    Declining counts, truncated/malleated proofs and root substitutions fail.
    """
    if (type(previous) is not HistoryCheckpoint or type(current) is not HistoryCheckpoint
            or previous.count > current.count or not _proof_is_valid(proof)):
        return False
    if previous.count == 0:
        return not proof
    if previous.count == current.count:
        return not proof and hmac.compare_digest(previous.root, current.root)
    cursor = [0]

    def reconstruct(m, n, known):
        if m == n:
            both = previous.root if known else _take(proof, cursor)
            return both, both
        k = _split(n)
        if m <= k:
            old_left, new_left = reconstruct(m, k, known)
            return old_left, branch(new_left, _take(proof, cursor))
        old_right, new_right = reconstruct(m - k, n - k, False)
        left = _take(proof, cursor)
        return branch(left, old_right), branch(left, new_right)

    try:
        old, new = reconstruct(previous.count, current.count, True)
        return (cursor[0] == len(proof) and hmac.compare_digest(old, previous.root)
                and hmac.compare_digest(new, current.root))
    except (TypeError, ValueError):
        return False


class _History:
    """Shared indexed tree algorithms; backend supplies read/write transaction."""
    def _head(self, count):
        return HistoryCheckpoint(count, self._subtree(0, count))

    def _subtree(self, start, size):
        if not size:
            return EMPTY
        if size & (size - 1) == 0 and start % size == 0:
            return self._get(size.bit_length() - 1, start // size)
        k = _split(size)
        return branch(self._subtree(start, k), self._subtree(start + k, size - k))

    def _append_hash(self, count, digest):
        # Carry across completed peaks. Persist only complete aligned subtrees;
        # the set bits of count address the current logarithmic frontier.
        level, position = 0, count
        self._put(level, position, digest)
        while position & 1:
            digest = branch(self._get(level, position - 1), digest)
            level += 1
            position //= 2
            self._put(level, position, digest)

    def append(self, data, *, expected=None):
        """Return new checkpoint after one atomic append.

        Optional expected head prevents accidentally appending after another writer
        advanced; a lost commit acknowledgment is not idempotent without caller
        reconciliation. Repeated identical data are intentionally separate events.
        """
        digest = leaf_hash(data)
        with self._transaction(write=True):
            count = self._count()
            if count >= MAX_LEAVES:
                raise ValueError("history capacity")
            if expected is not None and (type(expected) is not HistoryCheckpoint
                                         or expected != self._head(count)):
                raise ValueError("stale expected checkpoint")
            self._append_hash(count, digest)
            self._set_count(count + 1)
            return self._head(count + 1)

    def checkpoint(self, count=None):
        with self._transaction():
            total = self._count()
            size = total if count is None else count
            if not _uint(size, total):
                raise ValueError("checkpoint count outside history")
            return self._head(size)

    def _inclusion(self, index, size):
        if not _uint(index) or index >= size:
            raise ValueError("invalid inclusion index/count")

        def walk(start, n, i):
            if n == 1:
                return []
            k = _split(n)
            if i < k:
                return walk(start, k, i) + [self._subtree(start + k, n - k)]
            return walk(start + k, n - k, i - k) + [self._subtree(start, k)]

        return tuple(walk(0, size, index))

    def inclusion_proof(self, index, count=None):
        with self._transaction():
            total = self._count()
            size = total if count is None else count
            if not _uint(size, total):
                raise ValueError("invalid inclusion count")
            return self._inclusion(index,size)

    def inclusion_receipt(self, index, count=None):
        """Return head and typed proof from one read snapshot."""
        with self._transaction():
            total = self._count()
            size = total if count is None else count
            if not _uint(size, total):
                raise ValueError("invalid inclusion count")
            return self._head(size), HistoryProof(1,index,size,self._inclusion(index,size))

    def _range(self, first, length, size):
        if not _range_bounds(first, length, size):
            raise ValueError("invalid range position/count")
        return HistoryRangeProof(first, length, size, tuple(
            self._subtree(start, span)
            for start, span in _outside_range(0, size, first, first + length)))

    def range_receipt(self, first, length, count=None):
        """Return the historical/current head and a canonical contiguous proof
        from one read snapshot, without loading payloads or changing the tree.
        """
        with self._transaction():
            total = self._count()
            size = total if count is None else count
            if not _uint(size, total) or not _range_bounds(first, length, size):
                raise ValueError("invalid range count")
            return self._head(size), self._range(first, length, size)

    def _consistency(self, m, size):
        if not _uint(m, size):
            raise ValueError("invalid consistency counts")
        if m == 0 or m == size:
            return ()

        def walk(start, old, new, known):
            if old == new:
                return [] if known else [self._subtree(start, new)]
            k = _split(new)
            if old <= k:
                return walk(start, old, k, known) + [self._subtree(start + k, new - k)]
            return walk(start + k, old - k, new - k, False) + [self._subtree(start, k)]

        return tuple(walk(0, m, size, True))

    def consistency_proof(self, previous_count, current_count=None):
        with self._transaction():
            total = self._count()
            size = total if current_count is None else current_count
            if not _uint(size,total):
                raise ValueError("invalid consistency count")
            return self._consistency(previous_count,size)

    def consistency_receipt(self, previous_count, current_count=None):
        """Return both heads and typed proof from one read snapshot.

        Use the caller's *externally trusted* previous head for verification;
        the returned historical head is evidence, not a replacement trust anchor.
        """
        with self._transaction():
            total = self._count()
            size = total if current_count is None else current_count
            m = previous_count
            if not _uint(size, total) or not _uint(m, size):
                raise ValueError("invalid consistency counts")
            return self._head(m), self._head(size), HistoryProof(2,m,size,self._consistency(m,size))


class MemoryHistoryTree(_History):
    """In-memory, explicit ordered v2 tree; use SQLite for concurrent writers."""
    def __init__(self):
        self._nodes = {}
        self._size = 0

    @contextmanager
    def _transaction(self, write=False):
        yield

    def _count(self):
        return self._size

    def _set_count(self, count):
        self._size = count

    def _get(self, level, position):
        return self._nodes[level, position]

    def _put(self, level, position, digest):
        self._nodes[level, position] = digest


class SQLiteMemoryHistory(_History):
    """Dedicated local SQLite database. No plaintext event data is retained.

    Append and all complete subtree records commit together. Opening validates
    schema/head and, by default, audits every stored node. A trusted checkpoint
    outside the db is required to detect restoration to a valid older snapshot.
    """
    def __init__(self, path, *, trusted=None, audit=True):
        self._db = sqlite3.connect(path, timeout=10, isolation_level=None)
        try:
            # Refuse unrelated existing databases before changing journal mode.
            self._catalog()
            mode = self._db.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            if mode.lower() != "wal":
                raise ValueError("durable history requires a WAL-capable file database")
            self._db.execute("PRAGMA synchronous=FULL")
            with self._transaction(write=True):
                present = self._catalog()
                if not present:
                    if trusted is not None and trusted != HistoryCheckpoint(0, EMPTY):
                        raise ValueError("trusted checkpoint not present")
                    self._db.execute("CREATE TABLE history_meta (id INTEGER PRIMARY KEY CHECK(id=1), version BLOB NOT NULL, count INTEGER NOT NULL)")
                    self._db.execute("CREATE TABLE history_nodes (level INTEGER NOT NULL, position INTEGER NOT NULL, digest BLOB NOT NULL CHECK(length(digest)=32), PRIMARY KEY(level,position)) WITHOUT ROWID")
                    self._db.execute("INSERT INTO history_meta VALUES(1,?,0)", (VERSION,))
                elif present != {"history_meta", "history_nodes"}:
                    raise ValueError("incomplete history schema")
                count = self._count()
                if audit:
                    self._audit(count)
                head = self._head(count)
                if trusted is not None:
                    if type(trusted) is not HistoryCheckpoint or trusted.count > count or self._head(trusted.count) != trusted:
                        raise ValueError("trusted history checkpoint disagreement or rollback")
        except BaseException:
            self._db.close()
            raise

    def _catalog(self):
        objects = set(self._db.execute("SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"))
        if objects - {("table","history_meta"),("table","history_nodes")}:
            raise ValueError("not a dedicated history database")
        return {name for _,name in objects}

    @contextmanager
    def _transaction(self, write=False):
        self._db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    def _count(self):
        rows = self._db.execute("SELECT id,version,count FROM history_meta").fetchall()
        if len(rows) != 1 or rows[0][:2] != (1, VERSION) or not _uint(rows[0][2]):
            raise ValueError("invalid history metadata")
        return rows[0][2]

    def _set_count(self, count):
        self._db.execute("UPDATE history_meta SET count=? WHERE id=1", (count,))

    def _get(self, level, position):
        row = self._db.execute("SELECT digest FROM history_nodes WHERE level=? AND position=?", (level, position)).fetchone()
        if row is None or not _valid_hash(row[0]):
            raise ValueError("missing or malformed subtree")
        return row[0]

    def _put(self, level, position, digest):
        self._db.execute("INSERT INTO history_nodes VALUES(?,?,?)", (level, position, digest))

    def _audit(self, count):
        # Check exact count/coordinates and every derived internal node.
        # A valid fully rewritten history is only distinguishable with a trusted head.
        seen = 0
        expected = sum(count >> level for level in range(count.bit_length()))
        for level, position, digest in self._db.execute("SELECT level,position,digest FROM history_nodes"):
            seen += 1
            if (not _uint(level, MAX_LEAVES.bit_length() - 1) or not _uint(position)
                    or position >= count >> level or not _valid_hash(digest)):
                raise ValueError("invalid stored subtree")
            if level and digest != branch(self._get(level - 1, position * 2), self._get(level - 1, position * 2 + 1)):
                raise ValueError("stored subtree digest disagreement")
        if seen != expected:
            raise ValueError("incomplete history")

    def audit(self):
        with self._transaction():
            self._audit(self._count())

    def close(self):
        self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
