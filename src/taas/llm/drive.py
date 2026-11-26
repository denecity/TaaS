"""`llm_drive` (ARCHITECTURE 16.3): the model steers one turtle command by command.

For one-off work no skill covers. It only runs for swarms whose policy allows it (`llm_drive`), within a step and
a time budget. Moves go through the path walker (reserved, no digging), digs through the same check every skill
uses (never protected, dangerous or container blocks), so the model can't do what a skill couldn't.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import Field

from taas.core import Heading, NeedsHelp, TaasModel, Vec3
from taas.llm import prompts
from taas.llm.openrouter import ChatMessage, LlmMessage
from taas.llm.tools import ToolDef
from taas.skills import SkillContext, act, clear, offset, skill

Side = Literal["forward", "up", "down"]
MAX_ARG_CHARS = 8000


class DriveParams(TaasModel):
    instruction: str = Field(min_length=1, max_length=4000)
    max_steps: int = Field(default=40, ge=1, le=300)
    max_seconds: float = Field(default=600, gt=0, le=3600)


class _Finished(Exception):
    def __init__(self, summary: str) -> None:
        super().__init__(summary)
        self.summary = summary


class _GaveUp(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class MoveArgs(TaasModel):
    direction: Literal["forward", "back", "up", "down"]


class TurnArgs(TaasModel):
    direction: Literal["left", "right"]


class SideArgs(TaasModel):
    side: Side = "forward"


class PlaceArgs(SideArgs):
    slot: int | None = Field(default=None, ge=1, le=16)


class CountArgs(SideArgs):
    count: int | None = Field(default=None, ge=1, le=64)


class SlotArgs(TaasModel):
    slot: int = Field(ge=1, le=16)


class RefuelArgs(TaasModel):
    count: int | None = Field(default=None, ge=0, le=64)


class NoArgs(TaasModel):
    pass


class DoneArgs(TaasModel):
    summary: str = ""


class GiveUpArgs(TaasModel):
    reason: str


def _state(ctx: SkillContext) -> dict[str, Any]:
    p = ctx.turtle.pose
    return {
        "pose": None if p is None else {"x": p.x, "y": p.y, "z": p.z, "heading": p.heading},
        "fuel": ctx.record.fuel,
    }


async def _move(ctx: SkillContext, a: MoveArgs) -> Any:
    here = ctx.pos
    if a.direction == "up":
        nxt = here + Vec3(0, 1, 0)
    elif a.direction == "down":
        nxt = here - Vec3(0, 1, 0)
    else:
        h = Heading(ctx.pose.heading)
        nxt = here + (h.delta if a.direction == "forward" else h.opposite().delta)
    r = await ctx.walker.step(nxt, dig_policy="never")
    return {"ok": r.ok, "reason": r.reason, **_state(ctx)}


async def _turn(ctx: SkillContext, a: TurnArgs) -> Any:
    r = await (ctx.turtle.turn_left() if a.direction == "left" else ctx.turtle.turn_right())
    return {"ok": r.ok, "reason": r.reason, **_state(ctx)}


async def _inspect(ctx: SkillContext, a: SideArgs) -> Any:
    r = await act(ctx, "inspect", a.side)()
    if not r.ok or r.block is None:
        return {"block": "minecraft:air"}
    return {"block": r.block.name, "state": r.block.state, "category": ctx.category(r.block.name)}


async def _dig(ctx: SkillContext, a: SideArgs) -> Any:
    target = offset(ctx, a.side)
    res = await clear(ctx, a.side)
    if res == "skipped":
        return {"ok": False, "reason": "not allowed or not diggable (protected, container or unbreakable)"}
    return {"ok": True, "result": res, "cell": [target.x, target.y, target.z]}


async def _place(ctx: SkillContext, a: PlaceArgs) -> Any:
    if a.slot is not None:
        await ctx.turtle.select(a.slot)
    r = await act(ctx, "place", a.side)()
    return {"ok": r.ok, "reason": r.reason}


async def _suck(ctx: SkillContext, a: CountArgs) -> Any:
    r = await act(ctx, "suck", a.side)(a.count)
    return {"ok": r.ok, "reason": r.reason}


async def _drop(ctx: SkillContext, a: CountArgs) -> Any:
    r = await act(ctx, "drop", a.side)(a.count)
    return {"ok": r.ok, "reason": r.reason}


async def _select(ctx: SkillContext, a: SlotArgs) -> Any:
    return {"ok": await ctx.turtle.select(a.slot)}


async def _inventory(ctx: SkillContext, _a: NoArgs) -> Any:
    inv = await ctx.turtle.inventory(detailed=False)
    selected = await ctx.turtle.get_selected_slot()
    return {
        "selected": selected,
        "slots": {str(i): {"name": s.name, "count": s.count} for i, s in enumerate(inv, start=1) if s is not None},
    }


async def _refuel(ctx: SkillContext, a: RefuelArgs) -> Any:
    r = await ctx.turtle.refuel(a.count)
    return {"ok": r.ok, "reason": r.reason, "fuel": await ctx.turtle.get_fuel_level()}


async def _done(_ctx: SkillContext, a: DoneArgs) -> Any:
    raise _Finished(a.summary)


async def _give_up(_ctx: SkillContext, a: GiveUpArgs) -> Any:
    raise _GaveUp(a.reason)


_DRIVE = frozenset({"drive"})
DRIVE_TOOLS: list[ToolDef] = [
    ToolDef("move", "Move one block (no digging). Reports ok and why not.", MoveArgs, _move, roles=_DRIVE),
    ToolDef("turn", "Turn left or right.", TurnArgs, _turn, roles=_DRIVE),
    ToolDef("inspect", "Look at the block in front, above or below.", SideArgs, _inspect, roles=_DRIVE),
    ToolDef(
        "dig", "Dig the block in front, above or below (refused for protected blocks).", SideArgs, _dig, roles=_DRIVE
    ),
    ToolDef("place", "Place the selected (or given) slot's block.", PlaceArgs, _place, roles=_DRIVE),
    ToolDef("suck", "Pick up items from the ground or a container.", CountArgs, _suck, roles=_DRIVE),
    ToolDef(
        "drop", "Drop the selected slot's items (into a container if there is one).", CountArgs, _drop, roles=_DRIVE
    ),
    ToolDef("select", "Select an inventory slot (1-16).", SlotArgs, _select, roles=_DRIVE),
    ToolDef("inventory", "The inventory and the selected slot.", NoArgs, _inventory, roles=_DRIVE),
    ToolDef("refuel", "Refuel from the selected slot.", RefuelArgs, _refuel, roles=_DRIVE),
    ToolDef("done", "The instruction is done: finish with a short summary.", DoneArgs, _done, roles=_DRIVE),
    ToolDef("give_up", "The instruction can't be done: stop and say why.", GiveUpArgs, _give_up, roles=_DRIVE),
]
_BY_NAME = {t.name: t for t in DRIVE_TOOLS}


@skill(
    name="llm_drive",
    params=DriveParams,
    description="Let the LLM steer this turtle step by step for a one-off instruction (needs the swarm's llm_drive "
    "policy and an OpenRouter key; bounded by steps and time).",
    sim_supported=False,
)
async def llm_drive(ctx: SkillContext, p: DriveParams) -> dict[str, Any]:
    if not ctx.policies.llm_drive:
        ctx.need_help("llm_drive is off for this swarm (swarm policy llm_drive)")
    llm = getattr(ctx.services, "llm", None) if ctx.services is not None else None
    if llm is None:
        ctx.need_help("no LLM service")
    session = f"drive_{ctx.task_id or ctx.turtle_id}"
    deadline = ctx.clock.now_ms() + int(p.max_seconds * 1000)
    msgs = [
        ChatMessage(role="system", content=prompts.DRIVE),
        ChatMessage(
            role="user",
            content=f"Instruction: {p.instruction}\n\nTurtle {ctx.turtle_id}: {json.dumps(_state(ctx))}\n"
            f"Steps available: {p.max_steps}.",
        ),
    ]
    trace: list[dict[str, Any]] = []

    def emit(m: ChatMessage, step: int) -> None:
        llm.bus.publish("llm.message", LlmMessage(session_id=session, role=m.role, message=m, step=step))

    emit(msgs[1], 0)
    for step in range(1, p.max_steps + 1):
        if ctx.clock.now_ms() > deadline:
            ctx.need_help("llm_drive ran out of time", steps=step - 1, trace=trace[-20:])
        reply: ChatMessage = await llm.step(msgs, DRIVE_TOOLS)
        msgs.append(reply)
        emit(reply, step)
        await ctx.progress(step / p.max_steps, (reply.content or "")[:200] or None)
        if not reply.tool_calls:
            nudge = ChatMessage(role="user", content="Call exactly one tool (done or give_up when you are finished).")
            msgs.append(nudge)
            continue
        for tc in reply.tool_calls:
            fn = tc.get("function") or {}
            name = str(fn.get("name", ""))
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = None
            t = _BY_NAME.get(name)
            try:
                if t is None:
                    result: Any = {"error": f"no tool {name!r}"}
                elif not isinstance(args, dict):
                    result = {"error": "arguments must be a JSON object"}
                else:
                    result = await t.call(ctx, args)  # pyright: ignore[reportUnknownArgumentType]
            except _Finished as f:
                trace.append({"tool": name, "args": args, "result": "done"})
                return {"summary": f.summary, "steps": step, "trace": trace[-50:]}
            except _GaveUp as g:
                ctx.need_help(f"the LLM gave up: {g.reason}", steps=step, trace=trace[-20:])
            trace.append({"tool": name, "args": args, "result": result})
            tm = ChatMessage(
                role="tool",
                tool_call_id=str(tc.get("id", "")),
                name=name,
                content=json.dumps(result, default=str)[:MAX_ARG_CHARS],
            )
            msgs.append(tm)
            emit(tm, step)
    raise NeedsHelp(
        "llm_drive used all its steps without finishing", details={"steps": p.max_steps, "trace": trace[-20:]}
    )


__all__ = ["DRIVE_TOOLS", "DriveParams", "llm_drive"]
