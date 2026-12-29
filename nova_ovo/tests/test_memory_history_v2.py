"""Isolated standard-library regression suite for the original PROT-161-H modules."""
import hashlib
import importlib.util
import os
from pathlib import Path
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

BASE = Path(__file__).resolve().parents[1] / "blockchain"
sys.path.insert(0, str(BASE))
from memory_history import (HistoryProof, HistoryCheckpoint, MemoryHistoryTree, SQLiteMemoryHistory,
                            verify_inclusion, verify_consistency, EMPTY, MAX_LEAVES,
                            MAX_EVENT_BYTES, MAX_PROOF_HASHES, leaf_hash)
from memory_merkle import MemoryMerkleTree


def reference(events):
    """Independent naive whole-tree recursion, no production index/frontier."""
    if not events:
        return hashlib.sha256(b"").digest()
    if len(events) == 1:
        return hashlib.sha256(b"\x00" + events[0]).digest()
    split = 1
    while split * 2 < len(events):
        split *= 2
    return hashlib.sha256(b"\x01" + reference(events[:split]) + reference(events[split:])).digest()


class TestHistory(unittest.TestCase):
    assertions = 0

    def eq(self, a, b):
        self.assertEqual(a, b)
        TestHistory.assertions += 1

    def yes(self, a):
        self.assertTrue(a)
        TestHistory.assertions += 1

    def no(self, a):
        self.assertFalse(a)
        TestHistory.assertions += 1

    def failure(self, f, *args, **kwargs):
        with self.assertRaises((ValueError, TypeError, sqlite3.DatabaseError)):
            f(*args, **kwargs)
        TestHistory.assertions += 1

    def test_v1_unchanged_and_duplicates(self):
        old = MemoryMerkleTree()
        self.eq(old.compute_root(), None)
        self.eq(old.add_leaf("same"), hashlib.sha256(b"same").hexdigest())
        first = old.compute_root()
        old.add_leaf("same")
        self.eq(old.compute_root(), first)
        self.eq(len(old.nodes), 1)
        new = MemoryHistoryTree()
        self.eq(new.checkpoint(), HistoryCheckpoint(0, EMPTY))
        a = new.append(b"same")
        b = new.append(b"same")
        self.eq(b.count, 2)
        self.no(a.root == b.root)
        self.yes(verify_inclusion(b"same", 0, b, new.inclusion_proof(0)))
        self.yes(verify_inclusion(b"same", 1, b, new.inclusion_proof(1)))
        self.yes(verify_consistency(a, b, new.consistency_proof(1)))
        self.failure(HistoryCheckpoint.decode, bytes.fromhex(first))
        self.eq(HistoryCheckpoint.decode(b.encode()), b)

    def test_holdout_roots_inclusion_consistency(self):
        rng = random.Random(9162)
        events = [b"", b"A", b"A", b"\x00\x01"] + [rng.randbytes(rng.randrange(0, 40)) for _ in range(252)]
        tree = MemoryHistoryTree()
        for n, event in enumerate(events, 1):
            cp = tree.append(event)
            self.eq(cp.root, reference(events[:n]))
            self.eq(cp.count, n)
            self.eq(HistoryCheckpoint.decode(cp.encode()), cp)
            for i in {0, n // 2, n - 1}:
                p = tree.inclusion_proof(i)
                self.yes(verify_inclusion(events[i], i, cp, p))
                envelope=HistoryProof(1,i,n,p)
                self.eq(HistoryProof.decode(envelope.encode()),envelope)
                self.yes(envelope.verify_leaf(events[i],cp))
                self.no(envelope.verify_prefix(cp,cp))
                self.no(verify_inclusion(events[i] + b"x", i, cp, p))
                self.no(verify_inclusion(events[i], i, cp, p + (EMPTY,)))
                if p:
                    self.no(verify_inclusion(events[i], i, cp, p[:-1]))
            for m in {0, n // 2, n - 1, n, *range(max(0,n-5), n)}:
                previous = tree.checkpoint(m)
                proof = tree.consistency_proof(m)
                self.yes(verify_consistency(previous, cp, proof))
                envelope=HistoryProof(2,m,n,proof)
                self.eq(HistoryProof.decode(envelope.encode()),envelope)
                self.yes(envelope.verify_prefix(previous,cp))
                self.no(envelope.verify_leaf(event,cp))
                self.eq(previous.root, reference(events[:m]))
                self.no(verify_consistency(previous, cp, proof + (EMPTY,)))
                if proof:
                    self.no(verify_consistency(previous, cp, proof[:-1]))
                    self.no(verify_consistency(previous, cp, (bytes(32),) + proof[1:]))
                if m != n:
                    self.no(verify_consistency(cp, previous, proof))
        for n in [0,1,2,3,4,7,8,15,16,31,32,33,63,64,65,127,128,129,255,256]:
            self.eq(tree.checkpoint(n).root, reference(events[:n]))

    def test_reference_rfc_structure(self):
        # Independent expected sibling order based on the 7-leaf example
        # in RFC 9162 §2.1.5. Hash values derive from local distinct bytes.
        data = [bytes([i]) for i in range(7)]
        t = MemoryHistoryTree()
        for event in data:
            t.append(event)
        a,b,c,d,e,f,j = [reference([event]) for event in data]
        g,h,i,k,l = (reference(data[:2]),reference(data[2:4]),reference(data[4:6]),
                     reference(data[:4]),reference(data[4:]))
        for index, p in [(0,(b,h,l)),(3,(c,g,l)),(4,(f,j,k)),(6,(i,k))]:
            self.eq(t.inclusion_proof(index),p)
            self.yes(verify_inclusion(data[index],index,t.checkpoint(),p))
            self.no(verify_inclusion(data[index],(index+1)%7,t.checkpoint(),p))
        for m,p in [(3,(c,d,g,l)),(4,(l,)),(6,(i,j,k))]:
            self.eq(t.consistency_proof(m),p)
            self.yes(verify_consistency(t.checkpoint(m),t.checkpoint(),p))
        # A valid equal-size fork is still not a continuation.
        alternate = MemoryHistoryTree()
        for event in data[:-1]+[b"changed"]:
            alternate.append(event)
        self.no(verify_consistency(t.checkpoint(),alternate.checkpoint(),()))

    def test_invalid_types_bounds(self):
        t = MemoryHistoryTree()
        c = t.append(b"x")
        for bad in [True, -1, MAX_LEAVES + 1, None, "1"]:
            self.failure(HistoryCheckpoint, bad, EMPTY)
            self.no(verify_inclusion(b"x", bad, c, []))
            self.failure(t.inclusion_proof, bad)
            self.failure(t.consistency_proof, bad)
        for bad in [b"", b"0"*31, b"0"*33, "0"*32, bytearray(32)]:
            self.failure(HistoryCheckpoint, 1, bad)
        for raw in [b"", b"LMH1"+c.encode()[4:], c.encode()+b"x", c.encode()[:-1]]:
            self.failure(HistoryCheckpoint.decode, raw)
        self.failure(HistoryCheckpoint, 0, b"x"*32)
        self.no(verify_consistency(c, HistoryCheckpoint(1, bytes(32)), []))
        for p in [None, bytes(32), iter(()), [bytes(31)], [bytes(32)]*(MAX_PROOF_HASHES+1)]:
            self.no(verify_inclusion(b"x", 0, c, p))
            self.no(verify_consistency(c, c, p))
        for value in [None, "string", bytearray(b"x"), b"x"*(MAX_EVENT_BYTES+1)]:
            self.failure(t.append, value)
            self.no(verify_inclusion(value, 0, c, []))
        self.failure(t.checkpoint, 2)
        self.failure(t.append, b"y", expected=HistoryCheckpoint(0, EMPTY))
        wire=HistoryProof(1,0,1,()).encode()
        for bad in [wire[:-1],wire+b"x",b"LMP1"+wire[4:],wire[:4]+b"\xff"+wire[5:],wire[:21]+b"\xff"]:
            self.failure(HistoryProof.decode,bad)
        self.failure(HistoryProof,2,0,1,(EMPTY,))
        self.failure(HistoryProof,1,1,1,())
        self.no(HistoryProof(1,0,1,()).verify_leaf(b"x",HistoryCheckpoint(2,c.root)))
        self.eq(t.checkpoint(), c)

    def test_durable_restore_crash_rollback_and_corruption(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"history.sqlite"
            events = [b"a", b"b", b"a", b"", b"c"]
            with SQLiteMemoryHistory(path) as d:
                for event in events[:3]:
                    first = d.append(event)
                d.audit()
            snapshot = Path(folder)/"old.sqlite"
            shutil.copyfile(path, snapshot)
            with SQLiteMemoryHistory(path, trusted=first) as d:
                self.eq(d.checkpoint(), first)
                for event in events[3:]:
                    final = d.append(event)
                self.eq(final.root, reference(events))
                self.yes(verify_consistency(first, final, d.consistency_proof(first.count)))
                history_head, latest, envelope=d.consistency_receipt(first.count)
                self.eq(history_head,first)
                self.eq(latest,final)
                self.yes(envelope.verify_prefix(first,final))
                latest, envelope=d.inclusion_receipt(2)
                self.eq(latest,final)
                self.yes(envelope.verify_leaf(b"a",final))
                self.yes(verify_inclusion(b"a", 2, final, d.inclusion_proof(2)))
            # Crash after a real uncommitted subtree write, before metadata/COMMIT.
            code = """
import os,sys
sys.path.insert(0,sys.argv[1])
from memory_history import SQLiteMemoryHistory,leaf_hash
with SQLiteMemoryHistory(sys.argv[2]) as d:
    with d._transaction(write=True):
        count=d._count()
        d._append_hash(count,leaf_hash(b'uncommitted'))
        d._set_count(count+1)
        os._exit(73)
"""
            proc = subprocess.run([sys.executable,"-c",code,str(BASE),str(path)],capture_output=True,timeout=10)
            self.eq(proc.returncode, 73)
            with SQLiteMemoryHistory(path, trusted=final) as d:
                self.eq(d.checkpoint(), final)
                d.audit()
                self.eq(d.append(b"after-crash", expected=final).count, 6)
            self.failure(SQLiteMemoryHistory, snapshot, trusted=final)
            unrelated = Path(folder)/"unrelated.sqlite"
            with sqlite3.connect(unrelated) as db:
                db.execute("CREATE TABLE unrelated(value TEXT)")
                self.eq(db.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            self.failure(SQLiteMemoryHistory, unrelated)
            with sqlite3.connect(unrelated) as db:
                self.eq(db.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            fork = Path(folder)/"fork.sqlite"
            with SQLiteMemoryHistory(fork) as d:
                for event in events[:-1]+[b"fork"]: d.append(event)
            self.failure(SQLiteMemoryHistory, fork, trusted=final)
            with sqlite3.connect(path) as db:
                db.execute("UPDATE history_nodes SET digest=? WHERE level=1 AND position=0", (bytes(32),))
            self.failure(SQLiteMemoryHistory, path)
            with sqlite3.connect(snapshot) as db:
                db.execute("UPDATE history_nodes SET digest=? WHERE level=0 AND position=2", (bytes(32),))
            self.failure(SQLiteMemoryHistory, snapshot, trusted=first)

    def test_lost_commit_ack_reconcile(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"history.sqlite"
            with SQLiteMemoryHistory(path) as d:
                prior=d.append(b"before")
            code = """
import os,sys
sys.path.insert(0,sys.argv[1])
from memory_history import SQLiteMemoryHistory,HistoryCheckpoint
d=SQLiteMemoryHistory(sys.argv[2])
d.append(b'committed',expected=HistoryCheckpoint.decode(bytes.fromhex(sys.argv[3])))
os._exit(74)
"""
            proc=subprocess.run([sys.executable,"-c",code,str(BASE),str(path),prior.encode().hex()],capture_output=True,timeout=10)
            self.eq(proc.returncode,74)
            with SQLiteMemoryHistory(path,trusted=prior) as d:
                latest=d.checkpoint()
                self.eq(latest.count,prior.count+1)
                self.failure(d.append,b"committed",expected=prior)
                self.eq(d.checkpoint(),latest)
                cp,proof=d.inclusion_receipt(prior.count)
                self.yes(proof.verify_leaf(b"committed",cp))
                self.yes(verify_consistency(prior,cp,d.consistency_proof(prior.count)))

    def test_large_holdout(self):
        t=MemoryHistoryTree()
        data=[i.to_bytes(8,"big") for i in range(10001)]
        for event in data:
            t.append(event)
        self.eq(t.checkpoint().root,reference(data))
        for i in [0,1,8191,8192,9000,10000]:
            proof=t.inclusion_proof(i)
            self.yes(verify_inclusion(data[i],i,t.checkpoint(),proof))
            self.yes(len(proof)<=MAX_PROOF_HASHES)
        for m in [1,8191,8192,8193,9999,10000]:
            proof=t.consistency_proof(m)
            self.yes(verify_consistency(t.checkpoint(m),t.checkpoint(),proof))
            self.yes(len(proof)<=MAX_PROOF_HASHES)

    def test_two_process_writers_compare_and_append(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"history.sqlite"
            with SQLiteMemoryHistory(path) as d:
                prior = d.checkpoint()
            # Both contenders independently capture identical expected head.
            code = """
import sys,time
sys.path.insert(0,sys.argv[1])
from memory_history import SQLiteMemoryHistory,HistoryCheckpoint
d=SQLiteMemoryHistory(sys.argv[2])
prior=HistoryCheckpoint.decode(bytes.fromhex(sys.argv[3]))
while not __import__('pathlib').Path(sys.argv[4]).exists():time.sleep(.001)
try:d.append(sys.argv[5].encode(),expected=prior);print('committed')
except ValueError: print('stale')
finally:d.close()
"""
            start = Path(folder)/"start"
            workers = [subprocess.Popen([sys.executable,"-c",code,str(BASE),str(path),prior.encode().hex(),str(start),str(i)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for i in range(2)]
            start.touch()
            outcomes = [w.communicate(timeout=10)[0].strip() for w in workers]
            self.eq(sorted(outcomes), ["committed", "stale"])
            with SQLiteMemoryHistory(path) as d:
                self.eq(d.checkpoint().count, 1)
                d.audit()

    @classmethod
    def tearDownClass(cls):
        print(f"History v2: {cls.assertions} explicit checks")


if __name__ == "__main__":
    unittest.main(verbosity=2)
