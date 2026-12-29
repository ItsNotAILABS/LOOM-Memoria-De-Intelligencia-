"""Local synthetic benchmark. No network, real memory payload, or chain access."""
import hashlib
import json
import os
from pathlib import Path
import random
import sqlite3
import statistics
import sys
import tempfile
import time
from test_memory_history_v2 import reference, BASE
sys.path.insert(0, str(BASE))
from memory_history import MemoryHistoryTree, SQLiteMemoryHistory, verify_inclusion, verify_consistency
from memory_merkle import MemoryMerkleTree


def elapsed(fn):
    start=time.perf_counter()
    result=fn()
    return result,time.perf_counter()-start


def bench(n):
    # Unique synthetic event records of equal byte length, no v1 duplicate collapse.
    events=[f"synthetic:{i:08d}".encode() for i in range(n)]
    old=MemoryMerkleTree()
    def old_append():
        for event in events:
            old.add_leaf(event.decode("ascii"))
            old.compute_root()
    _,t1=elapsed(old_append)
    tree=MemoryHistoryTree()
    def fast_append():
        for event in events:
            tree.append(event)
    _,t2=elapsed(fast_append)
    def naive_append():
        for i in range(1,n+1):
            root=reference(events[:i])
        return root
    root,t3=elapsed(naive_append)
    assert root==tree.checkpoint().root
    rng=random.Random(9162)
    queries=[(rng.randrange(n),rng.randrange(1,n+1)) for _ in range(1000)]
    def prove():
        bytes_count=0
        for i,m in queries:
            inclusion=tree.inclusion_proof(i)
            consistency=tree.consistency_proof(m)
            assert verify_inclusion(events[i],i,tree.checkpoint(),inclusion)
            assert verify_consistency(tree.checkpoint(m),tree.checkpoint(),consistency)
            bytes_count+=32*(len(inclusion)+len(consistency))
        return bytes_count
    proof_bytes,tp=elapsed(prove)
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/"history.sqlite"
        with SQLiteMemoryHistory(path) as disk:
            def durable_append():
                for event in events: disk.append(event)
            _,td=elapsed(durable_append)
            assert disk.checkpoint()==tree.checkpoint()
            def durable_prove():
                for i,m in queries:
                    assert verify_inclusion(events[i],i,disk.checkpoint(),disk.inclusion_proof(i))
                    assert verify_consistency(disk.checkpoint(m),disk.checkpoint(),disk.consistency_proof(m))
            _,tdp=elapsed(durable_prove)
        file_bytes=path.stat().st_size
        trusted=tree.checkpoint()
        def reopen():
            with SQLiteMemoryHistory(path,trusted=trusted) as d: assert d.checkpoint()==trusted
        _,tr=elapsed(reopen)
    print(json.dumps({
        "events":n,"event_bytes":len(events[0]),"v1_unique_records":len(old.nodes),
        "v1_add_plus_full_root_sec":round(t1,6),"v1_events_sec":round(n/t1,2),
        "v2_indexed_add_plus_root_sec":round(t2,6),"v2_events_sec":round(n/t2,2),
        "v2_naive_add_plus_full_root_sec":round(t3,6),"v2_naive_events_sec":round(n/t3,2),
        "v2_same_root":True,"index_digest_count":len(tree._nodes),
        "index_digest_bytes":32*len(tree._nodes),
        "v1_hash_hex_bytes":sum(len(k) for k in old.nodes),
        "query_pairs":len(queries),"v2_prove_verify_pairs_sec":round(len(queries)/tp,2),
        "mean_pair_proof_hash_bytes":round(proof_bytes/len(queries),2),
        "sqlite_durable_add_plus_root_sec":round(td,6),"sqlite_events_sec":round(n/td,2),
        "sqlite_prove_verify_pairs_sec":round(len(queries)/tdp,2),
        "sqlite_closed_file_bytes":file_bytes,"sqlite_audited_reopen_sec":round(tr,6)
    }),flush=True)

if __name__=="__main__":
    for count in [1000,10000]:
        bench(count)
