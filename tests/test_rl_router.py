import json

import pytest

from agents import agents as A
from agents.settings import SETTINGS
from agents.rl_router import RetrievalRLAgent, retrieval_reward


def test_q_learning_updates_policy_and_persists(tmp_path):
    path = tmp_path / "q_table.json"
    agent = RetrievalRLAgent(path, alpha=1.0, epsilon=0.0, seed=1)
    state = RetrievalRLAgent.state_key("ask", 0, False)

    assert agent.choose(state) == "hybrid"
    agent.update(state, "rag", 0.8, state, terminal=True)

    loaded = RetrievalRLAgent(path, alpha=1.0, epsilon=0.0, seed=1)
    assert loaded.choose(state) == "rag"
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 1


def test_q_learning_bootstraps_from_next_state(tmp_path):
    agent = RetrievalRLAgent(tmp_path / "q_table.json", alpha=1.0, gamma=0.5, epsilon=0.0)
    next_state = RetrievalRLAgent.state_key("ask", 2, True)
    state = RetrievalRLAgent.state_key("ask", 0, False)
    agent.update(next_state, "graph", 0.8, next_state, terminal=True)

    learned = agent.update(state, "hybrid", 0.2, next_state, terminal=False)

    assert learned == pytest.approx(0.6)


def test_retrieval_reward_prefers_grounded_results_and_penalizes_cost():
    useful = retrieval_reward("graph", evidence_count=2, graph_edge_count=1, tool_calls=1, elapsed_seconds=1)
    empty = retrieval_reward("graph", evidence_count=0, graph_edge_count=0, tool_calls=3, elapsed_seconds=5)

    assert useful > empty


def test_invalid_action_is_rejected(tmp_path):
    agent = RetrievalRLAgent(tmp_path / "q_table.json")

    with pytest.raises(ValueError, match="unknown retrieval action"):
        agent.update("ask", "diagnose", 1.0, "ask", terminal=True)


def test_knowledge_agent_uses_rl_selected_retrieval(monkeypatch):
    updates = []
    monkeypatch.setitem(SETTINGS, "knowledge_mode", "kg")
    monkeypatch.setattr(A.RL_ROUTER, "choose", lambda state: "rag")
    monkeypatch.setattr(A.RL_ROUTER, "update", lambda *args, **kwargs: updates.append((args, kwargs)))

    def run_tools(system, user, tools, max_steps):
        assert [tool.__name__ for tool in tools] == ["search_chunks"]
        return [{
            "tool": "search_chunks",
            "result": [{"text": "Bằng chứng từ chunk.", "page": "Tài liệu", "section": "Mục", "url": "pdf:test#trang-1"}],
        }]

    monkeypatch.setattr(A.llm, "run_tools", run_tools)
    result = A.knowledge_node({
        "question": "Tôi muốn tìm hiểu thông tin.",
        "intent": "ask",
        "evidence": [],
        "counters": {},
    })

    assert result["evidence"][0]["quote"] == "Bằng chứng từ chunk."
    assert "RL=rag" in result["trace"][0]["decision"]
    assert updates and updates[0][0][1] == "rag"
