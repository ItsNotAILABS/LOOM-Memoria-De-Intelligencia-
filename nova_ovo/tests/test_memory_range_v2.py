"""Local deterministic proofs over public synthetic records; no network."""
import hashlib
from pathlib import Path
import random
import sys
import tempfile
import unittest
from dataclasses import replace
from test_memory_history_v2 import reference, BASE
sys.path.insert(0, str(BASE))
from memory_history import (MemoryHistoryTree, SQLiteMemoryHistory,
    HistoryCheckpoint, HistoryRangeProof, verify_range, verify_inclusion,
    MAX_RANGE_LEAVES, MAX_RANGE_BYTES, MAX_RANGE_HASHES, MAX_EVENT_BYTES,
    MAX_LEAVES, _outside_range)

class RangeTests(unittest.TestCase):
    checks = 0
    def checked(self, condition):
        self.assertTrue(condition)
        RangeTests.checks += 1

    def test_exhaustive_small_shapes_and_historical_prefixes(self):
        events=[(b"duplicate" if i%7==0 else i.to_bytes(4,"big")) for i in range(41)]
        tree=MemoryHistoryTree()
        for record in events: tree.append(record)
        for n in range(1,41):
            trusted=HistoryCheckpoint(n,reference(events[:n]))
            for first in range(n):
                for end in range(first+1,n+1):
                    h,p=tree.range_receipt(first,end-first,n)
                    self.checked(h==trusted)
                    self.checked(p.verify(events[first:end],trusted))
                    self.checked(HistoryRangeProof.decode(p.encode())==p)
                    self.checked(len(p.siblings)<=MAX_RANGE_HASHES)
                    if end-first==1:
                        self.checked(verify_inclusion(events[first],first,trusted,tree.inclusion_proof(first,n)))
                    if first==0 and end==n:
                        self.checked(p.siblings==())
        # The historical checkpoint/proof stays valid after later appends.
        h,p=tree.range_receipt(7,11,29)
        tree.append(b"after")
        self.checked(verify_range(events[7:18],h,p))
        self.checked(not p.verify(events[7:18],tree.checkpoint()))

    def test_strict_envelope_and_wrong_payload(self):
        tree=MemoryHistoryTree();events=[i.to_bytes(4,"big") for i in range(31)]
        for e in events:tree.append(e)
        h,p=tree.range_receipt(7,9)
        self.checked(p.verify(events[7:16],h))
        for invalid in [events[8:17],list(reversed(events[7:16])),events[7:15],events[7:17],iter(events[7:16]),[bytearray(e) for e in events[7:16]]]:
            self.checked(not p.verify(invalid,h))
        self.checked(not p.verify(events[7:16],HistoryCheckpoint(h.count,b"\0"*32)))
        modified=list(events[7:16]);modified[4]=b"altered"
        self.checked(not p.verify(modified,h))
        for index in range(len(p.siblings)):
            nodes=list(p.siblings);nodes[index]=bytes([nodes[index][0]^1])+nodes[index][1:]
            self.checked(not replace(p,siblings=tuple(nodes)).verify(events[7:16],h))
        for wire in [p.encode()[:-1],p.encode()+b"\x00",b"XXXX"+p.encode()[4:],p.encode()[:28]+bytes([MAX_RANGE_HASHES+1])+p.encode()[29:],bytearray(p.encode())]:
            with self.assertRaises(ValueError): HistoryRangeProof.decode(wire)
        for f,l,n in [(-1,1,31),(0,0,31),(0,MAX_RANGE_LEAVES+1,MAX_LEAVES),(31,1,31),(True,1,31),(0,True,31),(0,1,True),(0,1,32)]:
            with self.assertRaises(ValueError):tree.range_receipt(f,l,n)
        with self.assertRaises(ValueError):replace(p,siblings=p.siblings+(b"\0"*32,))
        # Budget applies before hashing: correct-size records over 16 MiB refuse.
        big=b"x"*MAX_EVENT_BYTES
        h,p=tree.range_receipt(0,17)
        self.checked(not p.verify([big]*17,h))
        self.checked(not p.verify([b"x"*(MAX_EVENT_BYTES+1)]+events[1:17],h))
        # Exactly budget-size record bytes are accepted if they are the actual records.
        limit=MemoryHistoryTree();records=[big]*16
        for e in records:limit.append(e)
        root,proof=limit.range_receipt(0,16)
        self.checked(proof.verify(records,root))
        self.checked(sum(map(len,records))==MAX_RANGE_BYTES)

    def test_maximum_geometry_and_nonpower_shapes(self):
        rng=random.Random(9162)
        for size in [1,17,4095,4096,4097,65535,65536,65537,MAX_LEAVES-1,MAX_LEAVES]:
            for _ in range(100):
                first=rng.randrange(size);length=rng.randrange(1,min(MAX_RANGE_LEAVES,size-first)+1)
                outside=list(_outside_range(0,size,first,first+length))
                self.checked(len(outside)<=MAX_RANGE_HASHES)
                self.checked(sum(span for _,span in outside)==size-length)
                self.checked(all(start+span<=first or start>=first+length for start,span in outside))
                self.checked(outside==sorted(outside))
        tree=MemoryHistoryTree();events=[i.to_bytes(4,"big") for i in range(4099)]
        for e in events:tree.append(e)
        h,p=tree.range_receipt(1,4096)
        self.checked(h.root==reference(events))
        self.checked(p.verify(events[1:4097],h))
        self.checked(len(p.siblings)<MAX_RANGE_HASHES)
        with self.assertRaises(ValueError):tree.range_receipt(0,4097)

    def test_sqlite_receipt_matches_original_and_reopens(self):
        records=[f"record-{i:05}".encode() for i in range(513)]
        tree=MemoryHistoryTree()
        for e in records:tree.append(e)
        trusted=tree.checkpoint()
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"history.sqlite"
            with SQLiteMemoryHistory(db) as disk:
                for e in records:disk.append(e)
                self.checked(disk.checkpoint()==trusted)
                for first,length,n in [(0,513,513),(1,511,513),(123,100,401),(511,2,513),(0,1,1)]:
                    self.checked(disk.range_receipt(first,length,n)==tree.range_receipt(first,length,n))
                head,p=disk.range_receipt(100,200,401)
                # Proof and checkpoint from one snapshot are independent of later appends.
                with SQLiteMemoryHistory(db,trusted=trusted) as writer:
                    newer=writer.append(b"new")
                self.checked(p.verify(records[100:300],head))
                self.checked(not p.verify(records[100:300],newer))
            with SQLiteMemoryHistory(db,trusted=trusted) as disk:
                self.checked(disk.checkpoint()==newer)
                self.checked(disk.range_receipt(100,200,401)==(head,p))

if __name__=="__main__":
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(RangeTests)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    print("range_assertions",RangeTests.checks)
    raise SystemExit(not result.wasSuccessful())
