"""Equal-outcome direct observation timing against a supplied exact parent file."""
from pathlib import Path
import argparse
import hashlib
import importlib.util
import json
import math
import statistics
import sys
import time
from unittest.mock import patch

BASE=Path(__file__).resolve().parents[1]/"deep_memory"
sys.path.insert(0,str(BASE))
import working_memory as current

def load_baseline(path):
    payload=path.read_bytes()
    blob=hashlib.sha1(b"blob "+str(len(payload)).encode()+b"\x00"+payload).hexdigest()
    if blob!="1fb38a3f956604ce585a2ec605d27e89ce88cbbd":
        raise ValueError("baseline does not match reviewed parent working_memory.py")
    spec=importlib.util.spec_from_file_location("wm_parent_exact",path)
    module=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=module
    with patch("time.time",return_value=100):spec.loader.exec_module(module)
    return module

def item(module, activation=.8):
    return module.WorkingMemoryItem("synthetic",module.WorkingMemoryType.EPISODIC,
                                    activation=activation,created_at=0,last_accessed=0)

def benchmark(module,count=50000):
    times=[]
    for run in range(6):
        items=[item(module) for _ in range(count)]
        t0=time.perf_counter()
        values=[obj.decay((i%1000)/1000) for i,obj in enumerate(items)]
        elapsed=time.perf_counter()-t0
        assert all(math.isclose(value,.8*math.exp(-module.ATTENTION_DECAY_RATE*((i%1000)/1000)),rel_tol=1e-14)
                   for i,value in enumerate(values))
        if run:times.append(elapsed)
    return {"operations":count,"median_seconds":statistics.median(times),
            "observations_per_sec":count/statistics.median(times),"equal_outcome":True}

def stalled_benchmark(module,count=50000):
    times=[]
    for run in range(6):
        obj=item(module)
        t0=time.perf_counter()
        for _ in range(count): value=obj.decay(0.0)
        elapsed=time.perf_counter()-t0
        assert value==.8 and obj.activation==.8
        if run:times.append(elapsed)
    return {"operations":count,"median_seconds":statistics.median(times),
            "observations_per_sec":count/statistics.median(times),"equal_outcome":True}

def probes(old):
    a,b=item(old,1),item(old,1);a.decay(2);b.decay(1);b.decay(2)
    x,y=item(current,1),item(current,1);x.decay(2);y.decay(1);y.decay(2)
    original=old.WorkingMemorySystem()
    with patch("time.time",return_value=100):
        o1=original.encode("a");o2=original.encode("b")
    new=current.WorkingMemorySystem(clock=lambda:100,wall_clock=lambda:100)
    n1=new.encode("a");n2=new.encode("b")
    old_a=item(old);old_b=item(old)
    original.episodic_buffer={"a":old_a,"b":old_b}
    legacy_bind=original.bind_items(["missing","a","b"])
    new_bind=new.bind_items(["missing",n1,n2])
    return {"v1_single_2s":a.activation,"v1_partition_1_plus_1s":b.activation,
            "v2_single_2s":x.activation,"v2_partition_1_plus_1s":y.activation,
            "v1_stalled_id_collision":o1==o2,"v2_stalled_id_collision":n1==n2,
            "v1_missing_binding_accepted":legacy_bind,"v1_binding_has_dangling_or_self":("a" in old_a.binding_ids or "missing" in old_b.binding_ids),
            "v2_missing_binding_accepted":new_bind,"v2_retained_records":new.get_total_load()}

if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--baseline",required=True,type=Path)
    old=load_baseline(parser.parse_args().baseline)
    print(json.dumps({"equal_outcome_single_decay":{"legacy":benchmark(old),"corrected":benchmark(current)},
                      "equal_outcome_stalled_observation":{"legacy":stalled_benchmark(old),"corrected":stalled_benchmark(current)},
                      "scheduler_identity_binding_probes":probes(old)},indent=2))
