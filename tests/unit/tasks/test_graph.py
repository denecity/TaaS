"""Graph patches, versions and validation (P7)."""

from __future__ import annotations

import pytest

from taas.core import Conflict, NotFound, ValidationFailed
from taas.skills import CORE_SKILLS, SkillRegistry, TaskSpec
from taas.tasks import (
    AddEdge,
    AddTask,
    GraphPatch,
    RemoveEdge,
    RemoveTask,
    TaskGraph,
    UpdateTask,
    apply_patch,
    depths,
    find_cycle,
)

SKILLS = SkillRegistry(CORE_SKILLS)


def graph_with(*specs: TaskSpec) -> TaskGraph:
    g = TaskGraph(id="graph_1", goal_id="goal_1", swarm_id="swarm_1")
    res = apply_patch(g, GraphPatch(ops=[AddTask(task=s) for s in specs]), SKILLS, now=0)
    g.tasks = res.tasks
    return g


def move(key: str, *deps: str) -> TaskSpec:
    return TaskSpec(title=key, skill="move_to", params={"x": 0, "y": 64, "z": 0}, key=key, depends_on=list(deps))


def by_key(g: TaskGraph, key: str) -> str:
    return next(t.id for t in g.tasks.values() if t.key == key)


def test_add_resolves_keys_validates_params_and_merges_requirements() -> None:
    g = graph_with(
        move("a"),
        TaskSpec(
            title="mine",
            skill="mine_region",
            params={"x1": 0, "y1": 0, "z1": 0, "x2": 1, "y2": 1, "z2": 1},
            key="m",
            depends_on=["a"],
        ),
    )
    m = g.tasks[by_key(g, "m")]
    assert m.depends_on == [by_key(g, "a")]
    assert m.requirements.capabilities == ["can_dig"] and m.requirements.free_slots == 4
    assert m.position_hint == (0, 1, 0)
    assert m.status == "pending" and m.params["max_volume"] == 65_536
    with pytest.raises(ValidationFailed):
        graph_with(TaskSpec(title="bad", skill="move_to", params={"x": "north"}))
    with pytest.raises(NotFound):
        graph_with(TaskSpec(title="bad", skill="no_such_skill"))


def test_version_check_and_atomicity() -> None:
    g = graph_with(move("a"), move("b", "a"))
    before = {k: v.depends_on for k, v in g.tasks.items()}
    with pytest.raises(Conflict):
        apply_patch(g, GraphPatch(base_version=7, ops=[]), SKILLS, now=0)
    # the second op makes a cycle: the whole patch is rejected and the graph is unchanged
    a, b = by_key(g, "a"), by_key(g, "b")
    with pytest.raises(ValidationFailed, match="cycle"):
        apply_patch(
            g,
            GraphPatch(base_version=1, ops=[AddTask(task=move("c")), AddEdge(task_id=a, depends_on=b)]),
            SKILLS,
            now=0,
        )
    assert {k: v.depends_on for k, v in g.tasks.items()} == before


def test_remove_bridges_dependencies() -> None:
    g = graph_with(move("a"), move("b", "a"), move("c", "b"))
    a, b, c = (by_key(g, k) for k in "abc")
    res = apply_patch(g, GraphPatch(ops=[RemoveTask(task_id=b)]), SKILLS, now=0)
    assert res.removed == [b] and res.tasks[c].depends_on == [a] and c in res.updated
    res = apply_patch(g, GraphPatch(ops=[RemoveTask(task_id=b, bridge=False)]), SKILLS, now=0)
    assert res.tasks[c].depends_on == []


def test_update_and_edges() -> None:
    g = graph_with(move("a"), move("b"))
    a, b = by_key(g, "a"), by_key(g, "b")
    res = apply_patch(
        g,
        GraphPatch(
            ops=[UpdateTask(task_id=a, params={"x": 5, "y": 70, "z": 5}, title="A"), AddEdge(task_id=b, depends_on=a)]
        ),
        SKILLS,
        now=0,
    )
    assert res.tasks[a].params["x"] == 5 and res.tasks[a].title == "A" and res.tasks[a].position_hint == (5, 70, 5)
    assert res.tasks[b].depends_on == [a]
    g.tasks = res.tasks
    res = apply_patch(g, GraphPatch(ops=[RemoveEdge(task_id=b, depends_on=a)]), SKILLS, now=0)
    assert res.tasks[b].depends_on == []


def test_running_tasks_reject_param_changes_and_are_aborted_on_removal() -> None:
    g = graph_with(move("a"))
    a = by_key(g, "a")
    g.tasks[a].status = "running"
    with pytest.raises(Conflict):
        apply_patch(g, GraphPatch(ops=[UpdateTask(task_id=a, params={"x": 1, "y": 1, "z": 1})]), SKILLS, now=0)
    ok = apply_patch(g, GraphPatch(ops=[UpdateTask(task_id=a, title="renamed")]), SKILLS, now=0)
    assert ok.tasks[a].title == "renamed"
    res = apply_patch(g, GraphPatch(ops=[RemoveTask(task_id=a)]), SKILLS, now=0)
    assert res.aborted == [a]


def test_depths_follow_the_critical_path() -> None:
    g = graph_with(move("a"), move("b", "a"), move("c", "b"), move("d"))
    d = depths(g.tasks)
    assert [d[by_key(g, k)] for k in "abcd"] == [3, 2, 1, 1]
    assert find_cycle(g.tasks) is None
