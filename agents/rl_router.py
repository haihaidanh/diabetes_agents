"""Tabular Q-learning policy for choosing a knowledge retrieval strategy."""
import json
import math
import random
from pathlib import Path
from threading import RLock


class RetrievalRLAgent:
    """Choose graph, RAG, or hybrid retrieval and learn from each retrieval result."""

    ACTIONS = ("hybrid", "graph", "rag")

    def __init__(
        self,
        path: Path,
        alpha: float = 0.25,
        gamma: float = 0.8,
        epsilon: float = 0.1,
        seed: int | None = None,
    ):
        if not 0 < alpha <= 1:
            raise ValueError("alpha must be in (0, 1]")
        if not 0 <= gamma <= 1:
            raise ValueError("gamma must be in [0, 1]")
        if not 0 <= epsilon <= 1:
            raise ValueError("epsilon must be in [0, 1]")
        self.path = Path(path)
        self.alpha = alpha
        self.gamma = gamma
        self.epsilon = epsilon
        self.rng = random.Random(seed)
        self._lock = RLock()
        self.q = self._load()

    @staticmethod
    def state_key(intent: str, evidence_count: int, has_graph_edges: bool) -> str:
        intent = intent if intent in ("ask", "assess", "both") else "unknown"
        evidence = "none" if evidence_count <= 0 else "enough" if evidence_count >= 4 else "some"
        edges = "edges" if has_graph_edges else "no_edges"
        return f"{intent}|{evidence}|{edges}"

    def choose(self, state: str) -> str:
        with self._lock:
            values = self.q.get(state, {})
            if self.rng.random() < self.epsilon:
                return self.rng.choice(self.ACTIONS)
            best = max(values.get(action, 0.0) for action in self.ACTIONS)
            tied = [action for action in self.ACTIONS if values.get(action, 0.0) == best]
            return "hybrid" if "hybrid" in tied else tied[0]

    def update(self, state: str, action: str, reward: float, next_state: str, terminal: bool) -> float:
        if action not in self.ACTIONS:
            raise ValueError(f"unknown retrieval action: {action}")
        if not math.isfinite(reward):
            raise ValueError("reward must be finite")
        if not terminal and not next_state:
            raise ValueError("next_state is required for a non-terminal transition")
        with self._lock:
            values = self.q.setdefault(state, {})
            current = values.get(action, 0.0)
            future = 0.0
            if not terminal:
                future_values = self.q.get(next_state, {})
                future = max(future_values.get(candidate, 0.0) for candidate in self.ACTIONS)
            target = reward + (0.0 if terminal else self.gamma * future)
            learned = current + self.alpha * (target - current)
            values[action] = learned
            self._save()
            return learned

    def _load(self) -> dict[str, dict[str, float]]:
        if not self.path.exists():
            return {}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("q"), dict):
            raise ValueError(f"invalid RL Q-table format: {self.path}")
        q = {}
        for state, values in data["q"].items():
            if not isinstance(state, str) or not isinstance(values, dict):
                raise ValueError(f"invalid RL Q-table state: {self.path}")
            row = {}
            for action, score in values.items():
                if action not in self.ACTIONS or not isinstance(score, (int, float)) or not math.isfinite(score):
                    raise ValueError(f"invalid RL Q-value for {state!r}: {self.path}")
                row[action] = float(score)
            q[state] = row
        return q

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(
            json.dumps({"version": 1, "q": self.q}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(self.path)


def retrieval_reward(
    strategy: str,
    evidence_count: int,
    graph_edge_count: int,
    tool_calls: int,
    elapsed_seconds: float,
) -> float:
    """Score source-backed retrieval while applying small cost penalties."""
    if strategy not in RetrievalRLAgent.ACTIONS:
        raise ValueError(f"unknown retrieval strategy: {strategy}")
    if not math.isfinite(elapsed_seconds) or elapsed_seconds < 0:
        raise ValueError("elapsed_seconds must be finite and non-negative")
    evidence_score = min(max(evidence_count, 0), 4) * 0.25
    graph_score = min(max(graph_edge_count, 0), 2) * 0.1
    time_cost = min(elapsed_seconds, 10.0) * 0.02
    tool_cost = max(tool_calls - 1, 0) * 0.05
    hybrid_cost = 0.05 if strategy == "hybrid" else 0.0
    return round(max(-1.0, min(1.0, evidence_score + graph_score - time_cost - tool_cost - hybrid_cost)), 4)
