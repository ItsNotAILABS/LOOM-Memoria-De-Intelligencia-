"""PROT-485 local deterministic scheduler and identity regressions."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
import math
import importlib.util
import random
import sys
import unittest

BASE = Path(__file__).resolve().parents[1] / "deep_memory"
sys.path.insert(0, str(BASE))
from working_memory import (
    WorkingMemorySystem, WorkingMemoryItem, WorkingMemoryType,
    AttentionGate, PHI, PHI_INVERSE, ATTENTION_DECAY_RATE, REHEARSAL_BOOST,
    WORKING_MEMORY_CAPACITY, WORKING_MEMORY_FREQ,
)


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


class TestTemporalMemory(unittest.TestCase):
    checks = 0

    def eq(self, a, b):
        self.assertEqual(a, b)
        TestTemporalMemory.checks += 1

    def yes(self, v):
        self.assertTrue(v)
        TestTemporalMemory.checks += 1

    def near(self, a, b):
        self.assertAlmostEqual(a, b, places=14)
        TestTemporalMemory.checks += 1

    def fail(self, f, *args, **kwargs):
        with self.assertRaises((TypeError, ValueError, OverflowError)):
            f(*args, **kwargs)
        TestTemporalMemory.checks += 1

    def system(self, id="test", t=0):
        clock, wall = Clock(t), Clock(1000)
        return WorkingMemorySystem(id, clock=clock, wall_clock=wall), clock, wall

    def item(self, t=0, activation=1.0):
        return WorkingMemoryItem("synthetic", WorkingMemoryType.EPISODIC,
                                 activation=activation, created_at=t,
                                 last_accessed=t, decay_reference=t)

    def test_exact_partition_invariance(self):
        rng = random.Random(485)
        for _ in range(1000):
            t0 = rng.uniform(-100,100)
            elapsed = rng.uniform(0,40)
            finish = t0 + elapsed
            act = rng.random()
            one, many = self.item(t0,act), self.item(t0,act)
            one.decay(finish)
            partitions = sorted(t0+elapsed*rng.random() for _ in range(rng.randrange(1,40)))
            for t in partitions: many.decay(t)
            self.eq(many.decay(finish), one.activation)
            self.near(one.activation, act*math.exp(-ATTENTION_DECAY_RATE*(finish-t0)))
            self.eq(many.decay(finish-1),one.activation)
            self.eq(many.last_accessed,t0)
        # Rehearsal applies elapsed time, then phi boost; repeated reads do not boost.
        a,b=self.item(),self.item()
        for t in [0.1,0.5,1.0,1.1,1.5]:a.decay(t)
        self.eq(a.rehearse(1.5,100),b.rehearse(1.5,100))
        self.eq(a.access_count,b.access_count)
        self.eq(a.last_accessed,100)
        self.eq(a.decay(4),b.decay(4))
        self.near(a.activation,min(1,math.exp(-ATTENTION_DECAY_RATE*1.5)+REHEARSAL_BOOST)*math.exp(-ATTENTION_DECAY_RATE*2.5))
        # Caller-authored public activation changes remain visible and become anchors.
        a.activation=0.2
        self.near(a.decay(5),0.2*math.exp(-ATTENTION_DECAY_RATE))

    def test_threshold_and_stalled_clock(self):
        for final in [0,1,2,3,-math.log(.1)/ATTENTION_DECAY_RATE,4,10]:
            one,c1,w1=self.system("one")
            many,c2,w2=self.system("many")
            i=one.encode("x");j=many.encode("x")
            self.yes(i and j)
            for k in range(73):
                c2.t=final*k/73
                many.get_statistics()
                many.search(lambda _:True)
            c1.t=c2.t=final
            a=one.get_active_contents()["episodic"]
            b=many.get_active_contents()["episodic"]
            self.eq(len(a),len(b))
            if a:
                self.eq(a[0].activation,b[0].activation)
                self.eq(a[0].access_count,1)
                self.eq(a[0].last_accessed,1000)
            else:
                self.eq(one.retrieve(i),None)
                self.eq(many.retrieve(j),None)
        s,c,w=self.system()
        i=s.encode("x");c.t=1;a=s.get_active_contents()["episodic"][0]
        before=a.activation
        c.t=-100;w.t=-1000
        for _ in range(100): self.eq(s.get_active_contents()["episodic"][0].activation,before)
        self.eq(s.retrieve(i).last_accessed,1000)
        self.eq(s.get_statistics()["total_retrievals"],1)
        c.t=1
        self.eq(s.get_active_contents()["episodic"][0].activation,1)
        c.t=2
        self.near(s.get_active_contents()["episodic"][0].activation,math.exp(-ATTENTION_DECAY_RATE))
        for bad in [float("nan"),float("inf"),float("-inf"),None,True,10**1000]:
            c.t=bad; self.fail(s.get_active_contents)
        c.t=2
        self.eq(s.get_total_load(),1)

    def test_rehearsal_and_interruption_schedule(self):
        rng=random.Random(42)
        for _ in range(200):
            a,ca,wa=self.system("a")
            b,cb,wb=self.system("b")
            ia=a.encode("x",WorkingMemoryType.PHONOLOGICAL)
            ib=b.encode("x",WorkingMemoryType.PHONOLOGICAL)
            t=0
            for step in range(4):
                next_t=t+rng.uniform(.01,2.5)
                for p in sorted(t+(next_t-t)*rng.random() for _ in range(20)):
                    cb.t=p
                    b.get_total_load()
                ca.t=cb.t=next_t
                self.eq(a.rehearse_all(),b.rehearse_all())
                aa=a.get_active_contents()["phonological"][0]
                bb=b.get_active_contents()["phonological"][0]
                self.eq(aa.activation,bb.activation)
                self.eq(aa.access_count,bb.access_count)
                t=next_t
            ca.t=cb.t=t+5
            self.eq(a.rehearse_all(),0)
            self.eq(b.rehearse_all(),0)
            self.eq(a.retrieve(ia),None)
            self.eq(b.retrieve(ib),None)

    def test_distinct_ids_across_tasks_clear_and_stalled_time(self):
        s,c,w=self.system()
        ids=[]
        for kind in [WorkingMemoryType.EPISODIC,WorkingMemoryType.PHONOLOGICAL,WorkingMemoryType.VISUOSPATIAL]:
            for i in range(5):
                item=s.encode(f"x{i}",kind)
                self.yes(item)
                ids.append(item)
        self.eq(len(ids),len(set(ids)))
        self.eq(s.get_total_load(),15)
        self.eq(s.get_statistics()["capacity"],WORKING_MEMORY_CAPACITY)
        self.eq(WORKING_MEMORY_CAPACITY,int(PHI**4))
        self.eq(WORKING_MEMORY_FREQ,PHI**8)
        s.clear()
        self.eq(s.get_total_load(),0)
        i=s.encode("new")
        self.yes(i not in ids)
        other,_,_=self.system()
        self.yes(other.encode("new")!=i)
        # Independent tasks share stalled clocks, with unique issued IDs.
        def task(n):
            own,_,_=self.system("same")
            result=[]
            for k in range(100):
                item=own.encode((n,k))
                result.append(item)
                own.clear()
            return result
        with ThreadPoolExecutor(max_workers=8) as pool:
            parallel=[i for batch in pool.map(task,range(8)) for i in batch]
        self.eq(len(parallel),800)
        self.eq(len(set(parallel)),800)
        self.yes(all(parallel))
        # Cooperative method calls on one shared working-memory owner.
        def shared(n):
            result=[]
            for k in range(100):
                value=s.encode((n,k))
                if value: result.append(value)
                s.clear()
            return result
        with ThreadPoolExecutor(max_workers=8) as pool:
            ids=[i for batch in pool.map(shared,range(8)) for i in batch]
        self.yes(len(ids)>0)
        self.eq(len(ids),len(set(ids)))
        huge,_,_=self.system("z"*10000)
        self.yes(len(huge.encode("a").encode())<256)
        # Sequence exhaustion must reject, never wrap back to old IDs.
        s._id_sequence=1<<64
        self.fail(s.encode,"exhausted")

    def test_atomic_exact_binding_and_cleanup(self):
        s,c,w=self.system()
        a=s.encode("a",WorkingMemoryType.PHONOLOGICAL)
        b=s.encode("b",WorkingMemoryType.VISUOSPATIAL)
        d=s.encode("d",WorkingMemoryType.EPISODIC)
        original={i:s._find(i).access_count for i in [a,b,d]}
        for invalid in [["missing",a,b],[a,b,"missing"],[a,a],[a],[]]:
            self.eq(s.bind_items(invalid),False)
            for i in original:
                self.eq(s._find(i).binding_ids,[])
                self.eq(s._find(i).access_count,original[i])
        self.eq(s.bind_items([d,a,b]),True)
        for i in original:
            self.eq(set(s._find(i).binding_ids),set(original)-{i})
            self.eq(s._find(i).access_count,original[i]+1)
        self.eq(s.get_statistics()["total_retrievals"],3)
        s.focus_attention([a,a,b,"missing"])
        self.eq(s.attention.target_ids,[a,b])
        self.eq(s.get_statistics()["total_retrievals"],5)
        self.fail(s.focus_attention,[a],float("nan"))
        c.t=2
        keep=s.retrieve(a)
        c.t=4
        self.eq(s.get_total_load(),1)
        self.eq(keep.binding_ids,[])
        self.eq(s.attention.target_ids,[a])
        self.eq(s.retrieve(b),None)
        s.clear()
        self.eq(keep.binding_ids,[])
        self.eq(s.attention.target_ids,[])

    def test_binding_cleanup_on_capacity_competition(self):
        s,c,w=self.system()
        s.executive.set_goal("synthetic")
        ids=[s.encode(str(i)) for i in range(WORKING_MEMORY_CAPACITY)]
        self.yes(all(ids))
        weakest=ids[-1]
        strong=ids[0]
        self.eq(s.bind_items([weakest,strong]),True)
        c.t=1.5
        for i in ids:
            if i!=weakest:s.retrieve(i)
        old=s._find(weakest)
        self.yes(s.encode("winner"))
        self.eq(s._find(weakest),None)
        self.eq(s._find(strong).binding_ids,[])
        self.eq(old.binding_ids,[])
        self.eq(s.get_total_load(),WORKING_MEMORY_CAPACITY)

    def test_actual_subpackage_exports(self):
        # Exercise the actual repo subpackage and original sibling modules,
        # without executing unrelated root-package startup integrations.
        name="deep_memory_exact_package_fixture"
        spec=importlib.util.spec_from_file_location(name,BASE/"__init__.py",
                                                       submodule_search_locations=[str(BASE)])
        module=importlib.util.module_from_spec(spec)
        sys.modules[name]=module
        try:
            spec.loader.exec_module(module)
            self.eq(module.WorkingMemorySystem().capacity,4)
            self.yes(module.TemporalWorkingMemorySystem is not module.WorkingMemorySystem)
            temporal=module.TemporalWorkingMemorySystem(clock=lambda:1,wall_clock=lambda:2)
            self.yes(temporal.encode("synthetic"))
            self.eq(temporal.get_total_load(),1)
            self.eq(module.TemporalWorkingMemorySystem.__module__,name+".working_memory")
            if not (BASE/"animal_synthesis.py").exists():
                with self.assertRaises(ModuleNotFoundError) as ex:
                    module.AnimalBrainSynthesizer
                self.eq(ex.exception.name,name+".animal_synthesis")
        finally:
            for key in list(sys.modules):
                if key==name or key.startswith(name+"."):sys.modules.pop(key,None)

    def test_original_gate_capacity_and_self_eviction(self):
        s,c,w=self.system()
        self.eq(s.get_statistics()["capacity"],6)
        s.executive.set_goal("synthetic")
        ids=[s.encode(str(i)) for i in range(WORKING_MEMORY_CAPACITY)]
        self.yes(all(ids))
        self.eq(s.get_total_load(),WORKING_MEMORY_CAPACITY)
        for i in ids: s.retrieve(i)
        self.eq(s.encode("weak-new"),"")
        self.eq(s.get_total_load(),WORKING_MEMORY_CAPACITY)
        self.eq(s.get_statistics()["capacity_overflows"],1)
        s.executive.conflict_monitor=1.0
        self.eq(s.encode("closed"),"")
        self.eq(s.get_total_load(),WORKING_MEMORY_CAPACITY)
        # Existing dataclass surface and other constants unchanged.
        item=s.retrieve(ids[0])
        self.eq(set(asdict(item)),{"content","item_type","activation","created_at","last_accessed","access_count","binding_ids","source"})
        self.eq(REHEARSAL_BOOST,PHI_INVERSE)

    @classmethod
    def tearDownClass(cls):
        print(f"PROT-485: {cls.checks} explicit checks")


if __name__=="__main__":
    unittest.main(verbosity=2)
