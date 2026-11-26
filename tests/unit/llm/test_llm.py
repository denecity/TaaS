"""The OpenRouter loop, planner and repair against a scripted transport (no network)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from taas.app import Services, build_services, create_app
from taas.core import Config, Envelope, NeedsHelp, VirtualClock
from taas.db import SettingsPatch
from taas.llm import ChatMessage, LlmError, LlmUnavailable, tools_for
from tests.support.fake_llm import FakeOpenRouter, call, say


@pytest.fixture
async def svc(config: Config, vclock: VirtualClock) -> AsyncIterator[Services]:
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        await services.settings.update(SettingsPatch(openrouter_api_key="sk-test", model="test/model", max_steps=6))
        yield services


def script(svc: Services, replies: list[Any]) -> FakeOpenRouter:
    fake = FakeOpenRouter(replies)
    svc.llm.client.transport = fake.transport
    return fake


def user(text: str) -> list[ChatMessage]:
    return [ChatMessage(role="user", content=text)]


async def mine_goal(svc: Services, swarm_id: str) -> Any:
    return await svc.tasks.create_goal(
        swarm_id, "mine_region", {"x1": 0, "y1": 60, "z1": 0, "x2": 2, "y2": 62, "z2": 2}
    )


async def test_tool_calls_until_an_answer(svc: Services) -> None:
    await svc.swarms.create("alpha")
    seen: list[Envelope] = []
    svc.bus.subscribe_callback("llm.message", seen.append)
    fake = script(svc, [call("list_swarms"), say("You have one swarm, alpha.")])
    res = await svc.llm.chat(user("which swarms?"))
    assert res.stopped == "answered" and res.answer == "You have one swarm, alpha." and res.steps == 2
    assert res.tool_calls[0]["name"] == "list_swarms" and res.tool_calls[0]["result"][0]["name"] == "alpha"
    first = fake.requests[0]
    assert first["model"] == "test/model" and first["messages"][0]["role"] == "system"
    assert {t["function"]["name"] for t in first["tools"]} == {t.name for t in tools_for("chat")}
    assert fake.headers[0]["authorization"] == "Bearer sk-test"
    (result,) = fake.tool_results(1)
    assert result["tool_call_id"] == "call_list_swarms" and "alpha" in result["content"]
    assert [e.payload.role for e in seen] == ["user", "assistant", "tool", "assistant"]


async def test_bad_calls_are_answered_and_the_budget_holds(svc: Services) -> None:
    bad_json = call("list_swarms")
    bad_json["tool_calls"][0]["function"]["arguments"] = "{nope"
    fake = script(
        svc, [call("no_such_tool"), bad_json, call("get_task", {"task_id": "missing"}), call("get_block", {})]
    )
    await svc.settings.update(SettingsPatch(max_steps=4))
    res = await svc.llm.chat(user("go"))
    assert res.stopped == "step_budget" and res.steps == 4
    codes = [c["result"]["error"]["code"] for c in res.tool_calls]
    assert codes == ["unknown_tool", "bad_arguments", "not_found", "validation_failed"]
    assert len(fake.requests) == 4


async def test_unavailable_and_upstream_errors(svc: Services) -> None:
    await svc.settings.update(SettingsPatch(openrouter_api_key=""))
    with pytest.raises(LlmUnavailable):
        await svc.llm.chat(user("hi"))
    await svc.settings.update(SettingsPatch(openrouter_api_key="sk-test"))
    script(svc, [])  # answers 500
    with pytest.raises(LlmError):
        await svc.llm.chat(user("hi"))
    app = create_app(svc, manage_lifecycle=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/llm/chat", json={"messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 502 and r.json()["error"]["code"] == "llm_error"
        await svc.settings.update(SettingsPatch(openrouter_api_key=""))
        r = await c.post("/api/llm/chat", json={"messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 503 and r.json()["error"]["code"] == "llm_unavailable"
        assert (await c.get("/api/llm/status")).json()["enabled"] is False


async def test_the_planner_creates_a_draft(svc: Services) -> None:
    sw = await svc.swarms.create("miners")
    params = {"x1": 0, "y1": 60, "z1": 0, "x2": 3, "y2": 62, "z2": 3}
    fake = script(
        svc,
        [
            call("list_goal_kinds"),
            call("create_goal", {"swarm_id": sw.id, "kind": "mine_region", "params": params, "title": "pit"}),
            say("Drafted a 4x3x4 pit."),
        ],
    )
    res = await svc.llm.plan("dig a small pit at the origin", sw.id)
    assert len(res.goal_ids) == 1
    goal = svc.tasks.goal(res.goal_ids[0])
    assert goal.status == "draft" and goal.created_by == "llm" and goal.title == "pit"
    names = {t["function"]["name"] for t in fake.requests[0]["tools"]}
    assert "create_goal" in names and "commit_goal" not in names and "exec_lua" not in names
    assert sw.id in fake.requests[0]["messages"][1]["content"]


async def run_it(svc: Services, task_id: str) -> None:
    """As if turtle 1 picked the task up (no turtle is online, so the scheduler leaves it alone)."""
    svc.fleet.ensure(1)
    await svc.tasks.assign(task_id, 1)
    await svc.tasks.mark_running(task_id, 1)


async def blocked_task(svc: Services) -> tuple[Any, str]:
    sw = await svc.swarms.create("miners")
    goal = await mine_goal(svc, sw.id)
    await svc.tasks.commit(goal.id)
    task_id = next(iter(svc.tasks.graph(goal.graph_id).tasks))
    await run_it(svc, task_id)
    await svc.tasks.block(task_id, NeedsHelp("a lava lake is in the way"))
    assert svc.tasks.task(task_id).status == "blocked"
    return sw, task_id


def repair_script(svc: Services, task_id: str) -> list[Any]:
    def propose(_body: dict[str, Any]) -> dict[str, Any]:
        gr = svc.tasks.graph(svc.tasks.task(task_id).graph_id)
        patch = {"base_version": gr.version, "ops": [{"op": "update_task", "task_id": task_id, "title": "go around"}]}
        return call("propose_patch", {"patch": patch, "reason": "route around the lava"})

    return [call("get_task", {"task_id": task_id}), propose, say("Proposed a detour.")]


async def test_repair_proposes_and_the_operator_applies(svc: Services) -> None:
    _sw, task_id = await blocked_task(svc)
    fake = script(svc, repair_script(svc, task_id))
    prop = await svc.llm.repair(task_id)
    assert prop.status == "proposed" and prop.reason == "route around the lava" and len(prop.patch.ops) == 1
    assert "lava" in fake.requests[0]["messages"][1]["content"]  # the task's error is in the context
    names = {t["function"]["name"] for t in fake.requests[0]["tools"]}
    assert "propose_patch" in names and "patch_graph" not in names
    assert svc.tasks.task(task_id).title != "go around"  # not applied by itself

    app = create_app(svc, manage_lifecycle=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert [p["id"] for p in (await c.get("/api/llm/proposals")).json()] == [prop.id]
        r = await c.post(f"/api/llm/proposals/{prop.id}/apply")
        assert r.status_code == 200 and r.json()["status"] == "applied"
        assert (await c.post("/api/llm/proposals/nope/apply")).status_code == 404
    t = svc.tasks.task(task_id)
    assert t.title == "go around" and t.status not in ("blocked", "failed")


async def test_repair_applies_itself_when_the_swarm_allows_it(svc: Services) -> None:
    sw, task_id = await blocked_task(svc)
    await svc.swarms.update(sw.id, policies={"llm_repair_apply": True})
    script(svc, repair_script(svc, task_id))
    prop = await svc.llm.repair(task_id)
    assert prop.status == "applied"
    assert svc.tasks.task(task_id).title == "go around"


async def test_a_repair_without_a_proposal_fails_visibly(svc: Services) -> None:
    _sw, task_id = await blocked_task(svc)
    script(svc, [say("I can't tell.")])
    prop = await svc.llm.repair(task_id)
    assert prop.status == "failed" and prop.answer == "I can't tell."


async def test_auto_repair_runs_on_blocked_tasks(svc: Services, vclock: VirtualClock) -> None:
    sw = await svc.swarms.create("miners")
    goal = await mine_goal(svc, sw.id)
    await svc.tasks.commit(goal.id)
    task_id = next(iter(svc.tasks.graph(goal.graph_id).tasks))
    script(svc, repair_script(svc, task_id))
    await svc.settings.update(SettingsPatch(auto_repair=True))
    await run_it(svc, task_id)
    await svc.tasks.block(task_id, NeedsHelp("stuck"))
    for _ in range(50):
        if svc.llm.list_proposals():
            break
        await vclock.sleep(1)
    (prop,) = svc.llm.list_proposals()
    assert prop.task_id == task_id and prop.status == "proposed"


async def test_drive_tools_stay_out_of_other_roles() -> None:
    assert not {t.name for t in tools_for("chat")} & {"move", "dig", "done", "give_up"}
    assert "exec_lua" in {t.name for t in tools_for("mcp")}
    assert "exec_lua" not in {t.name for t in tools_for("planner")} | {t.name for t in tools_for("repair")}
