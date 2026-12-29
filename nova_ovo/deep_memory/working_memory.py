"""
WORKING MEMORY SYSTEM — Prefrontal Cortex Model
PROT-485: MEMORIA OPERATIVA

φ = 1.6180339887498948482
Traces to primitive: MEMORY → FIELD → ADDRESS → RELATION

The working memory system models the prefrontal cortex's role in
maintaining active information, executive control, and attention gating.
Like the biological PFC, it maintains a limited capacity buffer that
integrates sensory input with long-term memory retrievals.

(c) 2024-2025 Alfredo "Freddy" Medina Hernandez — Medina Tech, Dallas TX
License: ISIL-1.0
"""

from dataclasses import InitVar, dataclass, field
from typing import Dict, List, Optional, Any, Callable
from enum import Enum
import math
import time
import uuid
import hashlib
from functools import wraps
from threading import RLock
from collections import deque

# ═══════════════════════════════════════════════════════════════════════════════
# MATHEMATICAL CONSTANTS — The Substrate
# ═══════════════════════════════════════════════════════════════════════════════

PHI = 1.6180339887498948482
PHI_SQUARED = 2.6180339887498948482
PHI_INVERSE = 0.6180339887498948482
WORKING_MEMORY_FREQ = PHI ** 8  # 46.98 Hz — Gamma band (cognitive processing)

# Miller's Law: 7 ± 2 items — we use φ-based capacity
WORKING_MEMORY_CAPACITY = int(PHI ** 4)  # Existing truncation: 6 items per buffer
ATTENTION_DECAY_RATE = 1.0 / PHI  # Golden ratio decay
REHEARSAL_BOOST = PHI_INVERSE  # Rehearsal strengthens by φ⁻¹


def _timestamp(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("clock must return a finite number")
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError("clock must return a finite number") from exc
    if not math.isfinite(result):
        raise ValueError("clock must return a finite number")
    return result


def _locked(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return call


class AttentionGate(Enum):
    """Attention gating mechanisms based on PFC function."""
    OPEN = "open"           # Full attention - new information enters
    PARTIAL = "partial"     # Selective attention - filtered entry
    CLOSED = "closed"       # Maintenance mode - protect active contents
    REFRESH = "refresh"     # Active refreshing of existing contents


class WorkingMemoryType(Enum):
    """Types of working memory subsystems (Baddeley model extended)."""
    PHONOLOGICAL = "phonological"     # Verbal/acoustic information
    VISUOSPATIAL = "visuospatial"     # Visual and spatial information
    EPISODIC = "episodic"             # Integrated episodes, binding
    CENTRAL_EXECUTIVE = "executive"    # Control and coordination


@dataclass
class WorkingMemoryItem:
    """
    An item held in working memory.
    
    Each item has activation strength that decays over time unless
    rehearsed or attended to. Items compete for limited capacity.
    """
    content: Any
    item_type: WorkingMemoryType
    activation: float = 1.0
    created_at: float = field(default_factory=time.time)
    last_accessed: float = field(default_factory=time.time)
    access_count: int = 1
    binding_ids: List[str] = field(default_factory=list)
    source: str = "input"  # input, retrieval, generation
    
    # Keep public wall timestamps for compatibility; the decay reference has
    # its own clock domain. System-owned items use a monotonic source.
    decay_reference: InitVar[Optional[float]] = None
    _clock: InitVar[Callable[[], float]] = time.time
    _wall_clock: InitVar[Callable[[], float]] = time.time

    def __post_init__(self, decay_reference, _clock, _wall_clock) -> None:
        # Internal clock state is not part of the original dataclass export.
        self._clock = _clock
        self._wall_clock = _wall_clock
        self.decay_reference = _timestamp(
            self.last_accessed if decay_reference is None else decay_reference)
        self._anchor_at = self.decay_reference
        self._anchor_activation = self.activation
        self._observed_activation = self.activation

    def decay(self, current_time: float) -> float:
        """Evaluate activation from the latest real intervention.

        Repeated observation itself never advances the activation anchor.
        Sample partitioning therefore does not compound the same decay time.
        Backward samples are clamped to the last observed instant.
        """
        instant = max(self.decay_reference, _timestamp(current_time))
        # A legacy caller may directly adjust public activation. Anchor that
        # intervention at its last observed instant, rather than ignoring it.
        if self.activation != self._observed_activation:
            self._anchor_at = self.decay_reference
            self._anchor_activation = self.activation
        # A stalled or rolled-back sample has zero elapsed time. Avoid an
        # unnecessary exponential evaluation, without skipping interventions.
        if instant == self.decay_reference:
            self._observed_activation = self.activation
            return self.activation
        self.activation = self._anchor_activation * math.exp(
            -ATTENTION_DECAY_RATE * (instant - self._anchor_at))
        self.decay_reference = instant
        self._observed_activation = self.activation
        return self.activation

    def rehearse(self, current_time: Optional[float] = None,
                 accessed_at: Optional[float] = None) -> float:
        """Apply elapsed decay before existing phi-based rehearsal boost."""
        instant = _timestamp(self._clock() if current_time is None else current_time)
        wall = _timestamp(self._wall_clock() if accessed_at is None else accessed_at)
        self.decay(instant)
        self.activation = min(1.0, self.activation + REHEARSAL_BOOST)
        self._anchor_at = self.decay_reference
        self._anchor_activation = self.activation
        self._observed_activation = self.activation
        self.last_accessed = max(self.last_accessed, wall)
        self.access_count += 1
        return self.activation

    def bind_to(self, other_id: str) -> None:
        """Create episodic binding between items."""
        if other_id not in self.binding_ids:
            self.binding_ids.append(other_id)


@dataclass
class AttentionFocus:
    """
    The current focus of attention within working memory.
    
    Models the spotlight/zoom lens metaphor of attention.
    """
    target_ids: List[str] = field(default_factory=list)
    intensity: float = 1.0  # 0.0 = diffuse, 1.0 = focused
    breadth: float = PHI_INVERSE  # Width of attention (inverse of items)
    gate_state: AttentionGate = AttentionGate.OPEN


class PrefrontalCortexModel:
    """
    Model of prefrontal cortex executive functions.
    
    The PFC coordinates working memory maintenance, manipulation,
    and the gating of information flow. This model implements:
    - Active maintenance of goal-relevant information
    - Gating mechanisms for selective updating
    - Inhibitory control over irrelevant information
    - Task switching and cognitive flexibility
    """
    
    def __init__(self, organism_id: str = "default"):
        self.organism_id = organism_id
        self.current_goal: Optional[str] = None
        self.goal_hierarchy: List[str] = []
        self.inhibition_strength: float = PHI_INVERSE
        self.flexibility_index: float = 0.5
        self.conflict_monitor: float = 0.0
        self._rule_set: Dict[str, Callable] = {}
        
    def set_goal(self, goal: str, priority: int = 0) -> None:
        """Set current goal, managing goal hierarchy."""
        if priority == 0:
            self.current_goal = goal
            if goal not in self.goal_hierarchy:
                self.goal_hierarchy.insert(0, goal)
        else:
            if goal not in self.goal_hierarchy:
                self.goal_hierarchy.insert(min(priority, len(self.goal_hierarchy)), goal)
    
    def evaluate_relevance(self, item: WorkingMemoryItem) -> float:
        """Evaluate item relevance to current goal."""
        if not self.current_goal:
            return 0.5  # Neutral relevance without goal
        
        # Simple relevance based on type and goal
        base_relevance = item.activation
        
        # Executive items always relevant
        if item.item_type == WorkingMemoryType.CENTRAL_EXECUTIVE:
            return min(1.0, base_relevance * PHI)
        
        return base_relevance
    
    def should_gate(self, item: WorkingMemoryItem, current_contents: int) -> AttentionGate:
        """Determine gating decision for new item."""
        relevance = self.evaluate_relevance(item)
        
        # High conflict = close gate for maintenance
        if self.conflict_monitor > PHI_INVERSE:
            return AttentionGate.CLOSED
        
        # Near capacity = selective gating
        if current_contents >= WORKING_MEMORY_CAPACITY - 1:
            if relevance > PHI_INVERSE:
                return AttentionGate.PARTIAL
            return AttentionGate.CLOSED
        
        # Low load = open gate
        if relevance > 0.3:
            return AttentionGate.OPEN
        
        return AttentionGate.PARTIAL
    
    def inhibit(self, item: WorkingMemoryItem) -> float:
        """Apply inhibitory control to reduce item activation."""
        suppression = self.inhibition_strength * (1.0 - self.evaluate_relevance(item))
        item.activation = max(0.0, item.activation - suppression)
        return item.activation
    
    def detect_conflict(self, items: List[WorkingMemoryItem]) -> float:
        """Detect cognitive conflict between active items."""
        if len(items) < 2:
            return 0.0
        
        # Simplified conflict detection based on competing activations
        activations = [item.activation for item in items]
        max_act = max(activations)
        second_max = sorted(activations)[-2] if len(activations) > 1 else 0
        
        # High conflict when two items have similar high activation
        self.conflict_monitor = second_max / max_act if max_act > 0 else 0
        return self.conflict_monitor


class WorkingMemorySystem:
    """
    Complete Working Memory System with biological inspiration.
    
    Implements a multi-component model based on Baddeley's working memory
    framework, enhanced with neural-inspired activation dynamics and
    golden ratio mathematics.
    
    Components:
    - Phonological Loop: Verbal/acoustic rehearsal buffer
    - Visuospatial Sketchpad: Visual and spatial buffer
    - Episodic Buffer: Integration and binding
    - Central Executive: Attention control (PFC model)
    
    φ-Based Design:
    - Capacity = φ⁴ ≈ 7 items (Miller's Law emergence)
    - Decay rate = 1/φ (golden ratio temporal dynamics)
    - Rehearsal boost = φ⁻¹ (balanced strengthening)
    """
    
    def __init__(self, organism_id: str = "default", *,
                 clock: Callable[[], float] = time.monotonic,
                 wall_clock: Callable[[], float] = time.time):
        if not isinstance(organism_id, str):
            raise TypeError("organism_id must be text")
        self.organism_id = organism_id
        self.frequency = WORKING_MEMORY_FREQ
        self._lock = RLock()
        self._clock = clock
        self._wall_clock = wall_clock
        self._last_now = _timestamp(clock())
        self._last_wall = _timestamp(wall_clock())
        self._id_namespace = uuid.uuid4().hex
        self._id_sequence = 0
        # Retain the normal ID prefix; bound unusually large organism IDs.
        raw_id = organism_id.encode("utf-8")
        self._id_prefix = (organism_id if len(raw_id) <= 128
                           else hashlib.sha256(raw_id).hexdigest())

        # Multi-component buffers
        self.phonological_loop: Dict[str, WorkingMemoryItem] = {}
        self.visuospatial_sketchpad: Dict[str, WorkingMemoryItem] = {}
        self.episodic_buffer: Dict[str, WorkingMemoryItem] = {}
        
        # Central Executive (PFC model)
        self.executive = PrefrontalCortexModel(organism_id)
        
        # Attention state
        self.attention = AttentionFocus()
        
        # Recent access history for recency effects
        self._access_history: deque = deque(maxlen=int(WORKING_MEMORY_CAPACITY * PHI))
        
        # Statistics
        self._total_items_processed: int = 0
        self._total_retrievals: int = 0
        self._capacity_overflows: int = 0
    
    def _get_buffer(self, item_type: WorkingMemoryType) -> Dict[str, WorkingMemoryItem]:
        """Get appropriate buffer for item type."""
        if item_type == WorkingMemoryType.PHONOLOGICAL:
            return self.phonological_loop
        elif item_type == WorkingMemoryType.VISUOSPATIAL:
            return self.visuospatial_sketchpad
        else:  # EPISODIC and EXECUTIVE go to episodic buffer
            return self.episodic_buffer
    
    @_locked
    def _now(self) -> float:
        self._last_now = max(self._last_now, _timestamp(self._clock()))
        return self._last_now

    @_locked
    def _wall_now(self) -> float:
        self._last_wall = max(self._last_wall, _timestamp(self._wall_clock()))
        return self._last_wall

    def _buffers(self):
        return (self.phonological_loop, self.visuospatial_sketchpad, self.episodic_buffer)

    def _generate_item_id(self, wall: Optional[float] = None) -> str:
        """Time label is descriptive. Namespace + bounded sequence supplies identity."""
        if self._id_sequence >= (1 << 64):
            raise OverflowError("working memory ID sequence exhausted")
        wall = self._wall_now() if wall is None else _timestamp(wall)
        # Avoid overflow for extremely large but finite wall-clock inputs.
        product = wall * PHI
        phi_component = int((product if math.isfinite(product)
                             else (wall % 1000000) * PHI) % 1000000)
        identifier = (f"wm_{self._id_prefix}_{phi_component}_"
                      f"{self._id_namespace}_{self._id_sequence:016x}")
        self._id_sequence += 1
        return identifier

    def _remove_item(self, buffer, item_id: str) -> None:
        removed = buffer.pop(item_id)
        removed.binding_ids.clear()
        for other_buffer in self._buffers():
            for item in other_buffer.values():
                item.binding_ids[:] = [i for i in item.binding_ids if i != item_id]
        self.attention.target_ids[:] = [i for i in self.attention.target_ids if i != item_id]
        # Keep recency references only to the currently live working set.
        self._access_history = deque((i for i in self._access_history if i != item_id),
                                     maxlen=self._access_history.maxlen)

    @_locked
    def _apply_global_decay(self, current_time: Optional[float] = None) -> float:
        """Advance every item to one common monotonic instant; expire first."""
        instant = self._now() if current_time is None else max(
            self._last_now, _timestamp(current_time))
        self._last_now = instant
        for buffer in self._buffers():
            expired = [item_id for item_id, item in buffer.items()
                       if item.decay(instant) < 0.1]
            for item_id in expired:
                self._remove_item(buffer, item_id)
        return instant

    def _enforce_capacity(self, buffer: Dict[str, WorkingMemoryItem]) -> None:
        """Preserve the original per-buffer capacity and weakest-item competition."""
        while len(buffer) > WORKING_MEMORY_CAPACITY:
            min_item_id = min(buffer.keys(), key=lambda k: buffer[k].activation)
            self._remove_item(buffer, min_item_id)
            self._capacity_overflows += 1

    def _find(self, item_id: str) -> Optional[WorkingMemoryItem]:
        for buffer in self._buffers():
            if item_id in buffer:
                return buffer[item_id]
        return None

    def _reinforce(self, item_id, item, instant, wall):
        item.rehearse(instant, wall)
        self._access_history.append(item_id)
        self._total_retrievals += 1

    @_locked
    def encode(self, content: Any, item_type: WorkingMemoryType = WorkingMemoryType.EPISODIC,
               source: str = "input") -> str:
        """
        Encode new item into working memory.
        
        The encoding process:
        1. Apply global decay to existing items
        2. Evaluate gating decision via PFC
        3. If gated in, add to appropriate buffer
        4. Enforce capacity limits through competition
        """
        instant, wall = self._now(), self._wall_now()
        self._apply_global_decay(instant)

        # Create new item
        item = WorkingMemoryItem(
            content=content,
            item_type=item_type,
            source=source,
            created_at=wall,
            last_accessed=wall,
            decay_reference=instant,
            _clock=self._now,
            _wall_clock=self._wall_now
        )
        
        # Get target buffer
        buffer = self._get_buffer(item_type)
        
        # Evaluate gating
        gate_decision = self.executive.should_gate(item, len(buffer))
        
        if gate_decision == AttentionGate.CLOSED:
            return ""  # Item not encoded
        
        if gate_decision == AttentionGate.PARTIAL:
            item.activation *= PHI_INVERSE  # Reduced initial activation
        
        # Generate ID and store
        item_id = self._generate_item_id(wall)
        buffer[item_id] = item
        
        # Update access history
        self._access_history.append(item_id)
        
        # Enforce capacity
        self._enforce_capacity(buffer)
        
        self._total_items_processed += 1
        
        # A candidate can be the weakest item in a full buffer.
        return item_id if item_id in buffer else ""

    @_locked
    def retrieve(self, item_id: str) -> Optional[WorkingMemoryItem]:
        """Expire before lookup. Retrieval boosts a live item exactly once."""
        instant, wall = self._now(), self._wall_now()
        self._apply_global_decay(instant)
        item = self._find(item_id)
        if item is not None:
            self._reinforce(item_id, item, instant, wall)
        return item

    @_locked
    def search(self, query: Callable[[WorkingMemoryItem], bool]) -> List[str]:
        """Search current live contents without rehearsal or access-count changes."""
        self._apply_global_decay()
        snapshot = [(i, item) for buffer in self._buffers() for i,item in buffer.items()]
        return [i for i,item in snapshot if query(item) and self._find(i) is item]

    @_locked
    def focus_attention(self, item_ids: List[str], intensity: float = 1.0) -> None:
        """Direct attention to distinct live items, preserving the existing boost."""
        strength = _timestamp(intensity)
        if strength < 0 or strength > 1:
            raise ValueError("attention intensity outside [0,1]")
        instant, wall = self._now(), self._wall_now()
        self._apply_global_decay(instant)
        targets = []
        for item_id in dict.fromkeys(item_ids):
            item = self._find(item_id)
            if item is not None:
                targets.append(item_id)
                self._reinforce(item_id, item, instant, wall)
                item.activation = min(1.0, item.activation + (strength * REHEARSAL_BOOST))
        self.attention.target_ids = targets
        self.attention.intensity = strength

    @_locked
    def rehearse_all(self) -> int:
        """Rehearse only live phonological items at a single instant."""
        instant, wall = self._now(), self._wall_now()
        self._apply_global_decay(instant)
        for item in self.phonological_loop.values():
            item.rehearse(instant, wall)
        return len(self.phonological_loop)

    @_locked
    def bind_items(self, item_ids: List[str]) -> bool:
        """Bind the exact requested, distinct, live IDs; no partial reinforcement."""
        if len(item_ids) < 2 or any(not isinstance(i, str) for i in item_ids):
            return False
        if len(set(item_ids)) != len(item_ids):
            return False
        instant, wall = self._now(), self._wall_now()
        self._apply_global_decay(instant)
        items = {item_id: self._find(item_id) for item_id in item_ids}
        if any(item is None for item in items.values()):
            return False
        for item_id, item in items.items():
            self._reinforce(item_id, item, instant, wall)
        for item_id, item in items.items():
            for other_id in items:
                if other_id != item_id:
                    item.bind_to(other_id)
        return True

    @_locked
    def get_active_contents(self) -> Dict[str, List[WorkingMemoryItem]]:
        """Return the live working set, with elapsed retention applied."""
        self._apply_global_decay()
        return {
            "phonological": list(self.phonological_loop.values()),
            "visuospatial": list(self.visuospatial_sketchpad.values()),
            "episodic": list(self.episodic_buffer.values())
        }

    def _load(self) -> int:
        return sum(len(buffer) for buffer in self._buffers())

    @_locked
    def get_total_load(self) -> int:
        self._apply_global_decay()
        return self._load()

    @_locked
    def get_statistics(self) -> Dict[str, Any]:
        self._apply_global_decay()
        return {
            "organism_id": self.organism_id,
            "frequency_hz": self.frequency,
            "total_load": self._load(),
            "capacity": WORKING_MEMORY_CAPACITY,
            "phonological_count": len(self.phonological_loop),
            "visuospatial_count": len(self.visuospatial_sketchpad),
            "episodic_count": len(self.episodic_buffer),
            "total_processed": self._total_items_processed,
            "total_retrievals": self._total_retrievals,
            "capacity_overflows": self._capacity_overflows,
            "current_goal": self.executive.current_goal,
            "attention_gate": self.attention.gate_state.value
        }

    @_locked
    def clear(self) -> None:
        """Clear all working memory contents (like distraction or task switch)."""
        for buffer in self._buffers():
            for item in buffer.values():
                item.binding_ids.clear()
            buffer.clear()
        self._access_history.clear()
        self.attention = AttentionFocus()


# ═══════════════════════════════════════════════════════════════════════════════
# EXPORT INTERFACE
# ═══════════════════════════════════════════════════════════════════════════════

__all__ = [
    'WorkingMemorySystem',
    'PrefrontalCortexModel', 
    'WorkingMemoryItem',
    'WorkingMemoryType',
    'AttentionGate',
    'AttentionFocus',
    'PHI', 'PHI_SQUARED', 'PHI_INVERSE',
    'WORKING_MEMORY_FREQ',
    'WORKING_MEMORY_CAPACITY'
]
