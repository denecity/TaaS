"""Simulation runs and live simulated swarms, plugins, settings and the topic catalogue."""

from __future__ import annotations

from fastapi import APIRouter, Response

from taas.api.deps import Svc
from taas.core import TaasModel, ValidationFailed
from taas.db import SettingsPatch, SettingsView
from taas.plugins import PluginStatus
from taas.sim import GENERATORS
from taas.simulation import LiveSim, LiveSimRequest, SimRun, SimRunRequest

router = APIRouter(tags=["system"])


# -- simulation


@router.get("/sim/worlds", response_model=list[str])
async def sim_worlds() -> list[str]:
    """World generators for live simulations and for cells a dry run doesn't know."""
    return sorted(GENERATORS)


@router.get("/sim/runs", response_model=list[SimRun])
async def list_runs(svc: Svc) -> list[SimRun]:
    return svc.simulations.list_runs()


@router.post("/sim/runs", response_model=SimRun, status_code=202)
async def start_run(svc: Svc, body: SimRunRequest) -> SimRun:
    """Runs a goal's remaining tasks against a copy of the world model (a dry run). Poll the run or watch
    `sim.run`."""
    return await svc.simulations.start_run(body)


@router.get("/sim/runs/{run_id}", response_model=SimRun)
async def get_run(svc: Svc, run_id: str) -> SimRun:
    return svc.simulations.get_run(run_id)


@router.get("/sim/live", response_model=list[LiveSim])
async def list_live(svc: Svc) -> list[LiveSim]:
    return svc.simulations.live_sims()


@router.post("/sim/live", response_model=LiveSim, status_code=201)
async def start_live(svc: Svc, body: LiveSimRequest) -> LiveSim:
    """A simulated swarm inside the running server: a generated world, a storage chest and simulated turtles."""
    return await svc.simulations.start_live(body)


@router.delete("/sim/live/{swarm_id}", status_code=204)
async def stop_live(svc: Svc, swarm_id: str) -> Response:
    await svc.simulations.stop_live(swarm_id)
    return Response(status_code=204)


# -- plugins, settings, topics


@router.get("/plugins", response_model=list[PluginStatus])
async def plugins(svc: Svc) -> list[PluginStatus]:
    return list(svc.plugins.statuses)


@router.get("/settings", response_model=SettingsView)
async def get_settings(svc: Svc) -> SettingsView:
    return svc.settings.view()


@router.patch("/settings", response_model=SettingsView)
async def update_settings(svc: Svc, body: SettingsPatch) -> SettingsView:
    if body.sim_default_world is not None and body.sim_default_world not in GENERATORS:
        raise ValidationFailed(f"unknown world {body.sim_default_world!r}", details={"worlds": sorted(GENERATORS)})
    return await svc.settings.update(body)


class TopicInfo(TaasModel):
    topic: str
    payload: str
    """The payload model's name (its schema is in the OpenAPI components)."""


@router.get("/topics", response_model=list[TopicInfo])
async def topics(svc: Svc) -> list[TopicInfo]:
    """Every bus topic the UI websocket (`/ws`) can subscribe to."""
    return [TopicInfo(topic=t, payload=m.__name__) for t, m in sorted(svc.bus.topics.items())]
