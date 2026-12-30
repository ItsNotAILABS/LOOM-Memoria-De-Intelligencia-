"""Reproducible local synthetic range proof benchmark vs independent inclusion.
All operations commit to the same exact LMH2 root. No network or user data.
"""
import json
import hashlib
from pathlib import Path
import random
import statistics
import sys
import tempfile
import time
from test_memory_history_v2 import reference, BASE
sys.path.insert(0,str(BASE))
from memory_history import MemoryHistoryTree, SQLiteMemoryHistory, HistoryProof, HistoryRangeProof, _outside_range

def timed(fn,repeats=5):
    results=[];last=None
    for _ in range(repeats):
        start=time.perf_counter_ns();last=fn();results.append(time.perf_counter_ns()-start)
    return last,statistics.median(results)/1e6

def compare(tree,records,first,length,kind,store):
    checkpoint=tree.checkpoint()
    events=records[first:first+length]
    def baseline():
        return [HistoryProof(1,i,checkpoint.count,tree.inclusion_proof(i,checkpoint.count)) for i in range(first,first+length)]
    # Same read transaction & snapshot as the range operation, isolating
    # path redundancy from per-receipt transaction overhead.
    def batched():
        with tree._transaction():
            assert tree._head(checkpoint.count)==checkpoint
            return [HistoryProof(1,i,checkpoint.count,tree._inclusion(i,checkpoint.count)) for i in range(first,first+length)]
    def compact():
        h,p=tree.range_receipt(first,length,checkpoint.count)
        assert h==checkpoint
        return p
    paths,old_build=timed(baseline)
    batched_paths,batched_build=timed(batched);assert batched_paths==paths
    proof,new_build=timed(compact)
    def old_verify():return all(p.verify_leaf(e,checkpoint) for p,e in zip(paths,events))
    def new_verify():return proof.verify(events,checkpoint)
    ok,old_verify_ms=timed(old_verify);assert ok
    ok,new_verify_ms=timed(new_verify);assert ok
    wire=proof.encode();assert HistoryRangeProof.decode(wire).verify(events,checkpoint)
    old_wire=sum(len(p.encode()) for p in paths)
    return {"store":store,"shape":kind,"leaves":checkpoint.count,"first":first,"span":length,
      "event_bytes":sum(map(len,events)),"same_root":True,
      "independent_hashes":sum(len(p.siblings) for p in paths),"range_hashes":len(proof.siblings),
      "independent_wire_bytes":old_wire,"range_wire_bytes":len(wire),
      "wire_reduction_pct":round((1-len(wire)/old_wire)*100,3),
      "independent_generate_ms":round(old_build,4),"batched_inclusion_generate_ms":round(batched_build,4),"range_generate_ms":round(new_build,4),
      "independent_verify_ms":round(old_verify_ms,4),"range_verify_ms":round(new_verify_ms,4),
      "generation_ratio":round(old_build/new_build,3),"same_transaction_generation_ratio":round(batched_build/new_build,3),"verification_ratio":round(old_verify_ms/new_verify_ms,3),
      "median_repeats":5}

def data(n):
    return [hashlib.sha256(i.to_bytes(8,"big")).digest()+i.to_bytes(8,"big") for i in range(n)]
def queries(n):
    rng=random.Random(9162)
    worst=max(range(n-4096+1),key=lambda f:sum(1 for _ in _outside_range(0,n,f,f+4096)))
    return [(rng.randrange(n),1,"single/sparse"),(rng.randrange(n-64),64,"normal-64"),
      (worst,4096,"maximum-span/worst-boundary"),(n-128,128,"right-edge/nonpower")]

if __name__=="__main__":
    n=65537;records=data(n);tree=MemoryHistoryTree()
    for e in records:tree.append(e)
    assert tree.checkpoint().root==reference(records)
    for first,length,kind in queries(n):
        print(json.dumps(compare(tree,records,first,length,kind,"memory")),flush=True)
    n=8193;records=data(n)
    with tempfile.TemporaryDirectory() as folder:
        with SQLiteMemoryHistory(Path(folder)/"range.sqlite") as disk:
            for e in records:disk.append(e)
            assert disk.checkpoint().root==reference(records)
            for first,length,kind in queries(n):
                print(json.dumps(compare(disk,records,first,length,kind,"sqlite")),flush=True)
