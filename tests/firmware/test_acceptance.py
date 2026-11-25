"""Firmware acceptance tests: SPEC.md section 13, numbered as there, plus the protocol details around them."""

from __future__ import annotations

import json

import pytest

from tests.firmware.harness import Firmware

MAX = 131072


@pytest.fixture
def fw() -> Firmware:
    return Firmware().boot()


def with_pose(fw: Firmware, x: int = 0, y: int = 64, z: int = 0, heading: int = 0) -> Firmware:
    fw.call("pose0", type="set_pose", x=x, y=y, z=z, heading=heading)
    return fw


# 1
def test_values_of_blocked_move(fw: Firmware) -> None:
    fw.block(0, 64, -1)
    r = fw.exec("r1", "turtle.forward()")
    assert r["ok"] is True
    assert r["n"] == 2
    assert r["values"] == [False, "Movement obstructed"]


# 2
def test_holes_are_kept(fw: Firmware) -> None:
    r = fw.exec("r2", "nil, 2, nil")
    assert r["n"] == 3
    assert r["values"] == [None, 2, None]


# 3
def test_statements_and_persistent_env(fw: Firmware) -> None:
    assert fw.exec("a", "local x = 1 return x + 1")["values"] == [2]
    r = fw.exec("b", "x = 5")
    assert (r["n"], r["values"]) == (0, [])
    assert fw.exec("c", "x")["values"] == [5]
    assert fw.call("d", type="reset_env")["values"] == [True]
    assert fw.exec("e", "x")["values"] == [None]


# 4
def test_runtime_and_compile_errors(fw: Firmware) -> None:
    r = fw.exec("e1", "error('boom')")
    assert r["ok"] is False
    assert r["error"]["kind"] == "runtime"
    assert r["error"]["message"].endswith("boom")
    assert r["error"]["message"].startswith("e1:1:")
    assert r["error"]["traceback"]
    c = fw.exec("e2", "+")
    assert c["ok"] is False
    assert c["error"]["kind"] == "compile"
    assert c["ms"] == 0


# 5
def test_concurrency(fw: Firmware) -> None:
    fw.request(type="exec", id="A", src="sleep(2) return 1")
    fw.request(type="exec", id="B", src="return 2")
    fw.wait_result("A")
    ids = [r["id"] for r in fw.results()]
    assert ids == ["B", "A"]
    assert fw.result("A")["values"] == [1]  # type: ignore[index]


# 6
def test_no_lost_messages_while_moving(fw: Firmware) -> None:
    fw.request(type="exec", id="move", src="turtle.forward()")
    for i in range(20):
        fw.request(type="ping", id=f"p{i}")
    fw.wait_result("move")
    fw.run(200)
    pings = [r for r in fw.results() if r["id"].startswith("p")]
    assert len(pings) == 20
    assert all(p["ok"] and isinstance(p["values"][0], int) for p in pings)


# 7
def test_queues_serialise(fw: Firmware) -> None:
    fw.request(type="exec", id="A", queue="motion", src="sleep(1) return os.epoch('utc')")
    fw.request(type="exec", id="B", queue="motion", src="return os.epoch('utc')")
    fw.request(type="exec", id="C", src="return 3")
    fw.wait_result("B")
    a, b = fw.result("A"), fw.result("B")
    assert a is not None and b is not None
    assert b["values"][0] >= a["values"][0]
    assert [r["id"] for r in fw.results()] == ["C", "A", "B"]


# 8
def test_abort(fw: Firmware) -> None:
    fw.request(type="exec", id="loop", src="counter = 0 while true do counter = counter + 1 sleep(0.1) end")
    fw.run(1000)
    fw.request(type="abort", id="ab", target="loop")
    fw.wait_result("ab")
    order = [r["id"] for r in fw.results()]
    assert order.index("loop") < order.index("ab")
    loop = fw.result("loop")
    assert loop is not None and loop["error"]["kind"] == "aborted"
    ab = fw.result("ab")
    assert ab is not None and ab["values"] == [["loop"]]
    first = fw.exec("c1", "counter")["values"][0]
    fw.run(1000)
    assert fw.exec("c2", "counter")["values"][0] == first > 0


def test_abort_all_and_unknown_target(fw: Firmware) -> None:
    fw.request(type="exec", id="x", queue="q", src="sleep(5)")
    fw.request(type="exec", id="y", queue="q", src="sleep(5)")
    fw.run(100)
    assert fw.call("none", type="abort", target="nope")["values"] == [[]]
    r = fw.call("all", type="abort", all=True)
    assert sorted(r["values"][0]) == ["x", "y"]
    y = fw.result("y")
    assert y is not None and y["ms"] == 0  # never started: it was queued
    bad = fw.call("both", type="abort", all=True, target="x")
    assert bad["error"]["kind"] == "bad_request"


# 9
def test_timeout(fw: Firmware) -> None:
    r = fw.exec("t", "sleep(10)", timeout=1)
    assert r["error"]["kind"] == "timeout"
    assert 1000 <= r["ms"] <= 2100


# 10
def test_batch(fw: Firmware) -> None:
    r = fw.call("b1", type="batch", steps=["1", "error('x')", "3"])
    assert r["ok"] is True
    assert (r["completed"], r["total"]) == (2, 3)
    assert r["steps"][0] == {"ok": True, "n": 1, "values": [1]}
    assert r["steps"][1]["ok"] is False
    r2 = fw.call("b2", type="batch", steps=["1", "error('x')", "3"], stop_on_error=False)
    assert r2["completed"] == 3
    r3 = fw.call("b3", type="batch", steps=["true", "false", "3"], stop_on_false=True)
    assert r3["completed"] == 2
    c = fw.call("b4", type="batch", steps=["1", "+"])
    assert (c["error"]["kind"], c["error"]["step"]) == ("compile", 2)
    assert fw.call("b5", type="batch", steps=[])["error"]["kind"] == "bad_request"


def test_batch_reports_progress_on_timeout(fw: Firmware) -> None:
    r = fw.call("bt", type="batch", steps=["1", "sleep(10)", "3"], timeout=1)
    assert r["ok"] is False
    assert r["error"]["kind"] == "timeout"
    assert r["completed"] == 1
    assert r["total"] == 3


# 11
def test_events_before_result(fw: Firmware) -> None:
    fw.block(0, 64, -1)
    fw.exec("dig", "turtle.dig()")
    kinds = [(m["type"], [e["name"] for e in m.get("events", [])]) for m in fw.assembled()]
    ev_index = next(i for i, (t, names) in enumerate(kinds) if t == "events" and "turtle_inventory" in names)
    res_index = next(i for i, m in enumerate(fw.assembled()) if m["type"] == "result" and m["id"] == "dig")
    assert ev_index < res_index


# 12
def test_coalescing(fw: Firmware) -> None:
    for _ in range(50):
        fw.queue_event("turtle_inventory")
    fw.run(300)
    inv = [e for e in fw.events() if e["name"] == "turtle_inventory"]
    assert len(inv) == 1
    assert inv[0]["count"] == 50
    assert inv[0]["args"] == []


def test_event_args_and_filters(fw: Firmware) -> None:
    fw.queue_event("redstone")
    fw.queue_event("modem_message", "right", 1, 2, fw.lua_table({"a": 1}), 5)
    fw.queue_event("timer", 999)
    fw.run(300)
    ev = fw.events()
    assert [e["name"] for e in ev] == ["redstone", "modem_message"]
    assert ev[1]["args"] == ["right", 1, 2, {"a": 1}, 5]
    fw.call("cfg", type="config", events={"allow": ["chat"]})
    fw.queue_event("redstone")
    fw.queue_event("chat", "Steve", "hi")
    fw.exec("emit", "taas.emit('custom_thing', 1, nil, 3)")
    fw.run(300)
    names = [e["name"] for e in fw.events()]
    assert names[2:] == ["chat", "custom_thing"]
    custom = fw.events()[-1]
    assert custom["custom"] is True
    assert custom["args"] == [1, None, 3]
    assert fw.exec("bad", "taas.emit(5)")["error"]["kind"] == "runtime"


# 13
@pytest.mark.parametrize(
    ("src", "expected"),
    [
        ("{1,2,nil,4}", "[1,2,null,4]"),
        ("{1,2,3}", "[1,2,3]"),
        ("{}", "{}"),
        ('"\\233"', '"\\u00e9"'),
        ('"a\\0b\\127\\n\\"\\\\"', '"a\\u0000b\\u007f\\n\\"\\\\"'),
        ("0/0", "null"),
        ("1/0", "null"),
        ("2^53", "9007199254740992"),
        ("-2^53", "-9007199254740992"),
        ("2^60", "1.1529215046068e+18"),
        ("0.1", "0.1"),
        ("print", '"<function>"'),
        ("{[1.5]=true}", '{"1.5":true}'),
    ],
)
def test_encoding(fw: Firmware, src: str, expected: str) -> None:
    assert fw.exec("enc", f"taas.encode({src})")["values"] == [expected]


def test_encoding_structures(fw: Firmware) -> None:
    sparse = json.loads(fw.exec("s", "taas.encode({[16]='x'})")["values"][0])
    assert len(sparse) == 16
    assert sparse[15] == "x"
    assert json.loads(fw.exec("m", "taas.encode({1, a=2})")["values"][0]) == {"1": 1, "a": 2}
    assert fw.exec("c", "local t = {} t.self = t return taas.encode(t)")["values"] == ['{"self":"<cycle>"}']
    shared = json.loads(fw.exec("d", "local s = {1} return taas.encode({s, s})")["values"][0])
    assert shared == [[1], [1]]
    deep = fw.exec("deep", "local t = {} local c = t for i = 1, 100 do c[1] = {} c = c[1] end return taas.encode(t)")
    assert '"<max depth>"' in deep["values"][0]
    very_sparse = json.loads(fw.exec("vs", "taas.encode({[1000]=1})")["values"][0])
    assert very_sparse == {"1000": 1}


# 14
def test_chunking_outgoing(fw: Firmware) -> None:
    fw.exec("big", "string.rep('a', 300000)")
    chunks = [m for m in fw.messages if m["type"] == "chunk"]
    assert len(chunks) >= 3
    assert all(len(s) <= MAX for s in fw.raw)
    assert [c["seq"] for c in chunks] == list(range(1, len(chunks) + 1))
    assert {c["chunk_of"] for c in chunks} == {"big"}
    r = fw.result("big")
    assert r is not None and r["values"] == ["a" * 300000]


def test_chunking_incoming(fw: Firmware) -> None:
    payload = json.dumps({"type": "exec", "id": "in", "src": "local s = '" + "b" * 300000 + "' return #s"})
    size = 100_000
    parts = [payload[i : i + size] for i in range(0, len(payload), size)]
    for i, part in enumerate(parts, 1):
        fw.send({"type": "chunk", "chunk_of": "in", "seq": i, "total": len(parts), "data": part})
    assert fw.wait_result("in")["values"] == [300000]


def test_chunk_assembly_timeout(fw: Firmware) -> None:
    fw.send({"type": "chunk", "chunk_of": "half", "seq": 1, "total": 2, "data": '{"type":'})
    r = fw.wait_result("half", 40_000)
    assert r["error"]["kind"] == "bad_request"


# 15
def test_disconnect_keeps_running(fw: Firmware) -> None:
    fw.request(type="exec", id="d", src="sleep(3) return 1")
    fw.run(500)
    fw.close_socket()
    fw.run_until(lambda: len(fw.of_type("hello")) == 2, 10_000)
    hello = fw.of_type("hello")[1]
    assert hello["running"] == ["d"]
    assert fw.wait_result("d")["values"] == [1]


def test_send_failure_keeps_message(fw: Firmware) -> None:
    fw.request(type="exec", id="late", src="sleep(1) return 'kept'")
    fw.run(100)
    fw.H.server_drop()
    fw.run_until(lambda: len(fw.of_type("hello")) == 2, 10_000)
    assert fw.wait_result("late")["values"] == ["kept"]
    assert sum(1 for r in fw.results() if r["id"] == "late") == 1


# 16
def test_outbox_overflow(fw: Firmware) -> None:
    for i in range(1, 601):
        fw.request(type="exec", id=f"r{i}", src="sleep(1) return 1")
    fw.run(100)
    fw.H.ws_mode = "fail"
    fw.close_socket()
    fw.run(3000)
    fw.H.ws_mode = "auto"
    fw.run_until(lambda: len(fw.of_type("hello")) == 2, 60_000)
    fw.run(100)
    assert fw.of_type("hello")[1]["outbox_dropped"] == 88
    after = fw.messages[fw.messages.index(fw.of_type("hello")[1]) + 1 :]
    assert [m["id"] for m in after if m["type"] == "result"] == [f"r{i}" for i in range(89, 601)]


# 17
def test_robustness(fw: Firmware) -> None:
    fw.send("this is not json")
    fw.send("[1, 2]")
    fw.send({"type": "nope", "id": "x"})
    fw.run(200)
    assert [r["id"] for r in fw.results()] == ["x"]
    assert fw.result("x")["error"]["kind"] == "bad_request"  # type: ignore[index]
    status = fw.call("st", type="status")["values"][0]
    assert status["bad_messages"] == 2
    assert status["internal_errors"] == 0


# 18
def test_terminate(fw: Firmware) -> None:
    fw.request(type="exec", id="t1", src="while true do sleep(1) end")
    fw.run(100)
    fw.queue_event("redstone")
    fw.queue_event("terminate")
    fw.run(100)
    assert fw.exited
    tail = fw.assembled()[-2:]
    assert tail[0]["type"] == "events"
    assert tail[0]["events"][0]["name"] == "redstone"
    assert tail[1]["id"] == "t1"
    assert tail[1]["error"]["kind"] == "aborted"
    assert not fw.H.socket_open()


# 19
def test_inventory_speed(fw: Firmware) -> None:
    for slot in range(1, 17):
        fw.world.slots[slot] = fw.lua_table({"name": f"minecraft:item{slot}", "count": 64})
    r = fw.exec("inv", "taas.inventory(true)")
    assert r["ms"] <= 3 * 50
    inv = r["values"][0]
    assert len(inv) == 16
    assert all(item["count"] == 64 and item["maxCount"] == 64 for item in inv)


def test_inventory_empty_slots_are_null(fw: Firmware) -> None:
    fw.world.slots[3] = fw.lua_table({"name": "minecraft:dirt", "count": 5})
    inv = fw.exec("inv", "taas.inventory(false)")["values"][0]
    assert len(inv) == 16
    assert inv[2] == {"name": "minecraft:dirt", "count": 5}
    assert inv[0] is None


# 20
def test_pose_tracking(fw: Firmware) -> None:
    with_pose(fw, 0, 64, 0, 1)
    fw.world.heading = 1
    r = fw.exec("m", "turtle.forward(); turtle.turnRight(); turtle.forward()")
    pose = r["pose"]
    assert {k: pose[k] for k in ("x", "y", "z", "heading", "source", "fix_source", "moves_since_fix")} == {
        "x": 1,
        "y": 64,
        "z": 1,
        "heading": 2,
        "source": "dead_reckoning",
        "fix_source": "server",
        "moves_since_fix": 3,
    }
    fw.block(1, 64, 2)
    blocked = fw.exec("b", "turtle.forward()")
    assert blocked["values"] == [False, "Movement obstructed"]
    assert (blocked["pose"]["x"], blocked["pose"]["z"], blocked["pose"]["moves_since_fix"]) == (1, 1, 3)


# 21
def test_pose_events(fw: Firmware) -> None:
    with_pose(fw)
    r = fw.exec("walk", "for i = 1, 30 do turtle.up() end", timeout=60)
    batches = fw.of_type("events")
    assert all(sum(e["name"] == "taas_pose" for e in b["events"]) <= 1 for b in batches)
    poses = [e for e in fw.events() if e["name"] == "taas_pose"]
    assert poses[-1]["args"][0] == r["pose"]
    assert r["pose"]["y"] == 94


def test_pose_event_replaces_buffered_one(fw: Firmware) -> None:
    with_pose(fw)
    fw.exec("turns", "for i = 1, 4 do turtle.turnRight() end turtle.turnLeft()")
    fw.run(300)
    assert all(sum(e["name"] == "taas_pose" for e in b["events"]) <= 1 for b in fw.of_type("events"))


def _journal(pending: str, uncertain: bool = False) -> str:
    pose = (
        '{x=10,y=64,z=10,heading=0,source="dead_reckoning",fix_source="server",moves_since_fix=4,'
        "uncertain=false,heading_uncertain=false,t=0}"
    )
    return f"{{pose={pose},pending={pending},uncertain={str(uncertain).lower()},heading_uncertain=false}}"


# 22
@pytest.mark.parametrize(
    ("fuel", "z", "uncertain"),
    [(99, 9, False), (100, 10, False), ("unlimited", 10, True), (50, 10, True)],
)
def test_journal_recovery(fuel: int | str, z: int, uncertain: bool) -> None:
    fw = Firmware()
    fw.world.fuel = fuel
    fw.H.write_file("/.taas/pose", _journal('{op="forward",fuel_before=100}'))
    fw.boot()
    pose = fw.of_type("hello")[0]["pose"]
    assert (pose["x"], pose["z"], pose["uncertain"]) == (10, z, uncertain)
    assert "Pose?" not in fw.output()


def test_journal_pending_turn_and_tmp_file() -> None:
    fw = Firmware()
    fw.H.write_file("/.taas/pose.tmp", _journal('{op="turnLeft",fuel_before=100}'))
    fw.boot()
    pose = fw.of_type("hello")[0]["pose"]
    assert pose["heading_uncertain"] is True
    assert pose["heading"] == 0


def test_journal_written_on_moves(fw: Firmware) -> None:
    with_pose(fw, 5, 64, 5, 0)
    fw.exec("m", "turtle.forward()")
    text = fw.H.read_file("/.taas/pose")
    assert "z=4" in text.replace(" ", "")
    assert "pending" not in text or "pending=nil" in text
    reboot = Firmware()
    for path, text in fw.H.disk.items():
        reboot.H.disk[path] = text
    reboot.boot()
    assert reboot.of_type("hello")[0]["pose"]["z"] == 4


# 23
def test_startup_prompt_and_set_pose() -> None:
    fw = Firmware().boot()
    assert "Pose? x y z heading" in fw.output()
    hello = fw.of_type("hello")[0]
    assert hello["pose"] is None
    r = fw.call("sp", type="set_pose", x=1, y=2, z=3, heading=2)
    assert r["values"][0]["source"] == "server"
    assert "Pose set by the server." in fw.output()
    fw.type_line("9 9 9 n")
    fw.run(200)
    assert fw.exec("p", "taas.pose()")["values"][0]["x"] == 1


def test_startup_prompt_manual() -> None:
    fw = Firmware().boot()
    fw.type_line("nonsense")
    fw.run(100)
    assert "Not understood" in fw.output()
    fw.type_line("120 64 -35 w")
    fw.run(200)
    pose = fw.exec("p", "taas.pose()")["values"][0]
    assert (pose["x"], pose["y"], pose["z"], pose["heading"], pose["source"]) == (120, 64, -35, 3, "manual")


def test_results_carry_null_pose_and_run_without_pose() -> None:
    fw = Firmware().boot()
    r = fw.exec("x", "1")
    assert "pose" in r
    assert r["pose"] is None


# 24
@pytest.mark.parametrize(
    ("heading", "blocked"),
    [(1, ["forward"]), (2, []), (0, ["forward", "back"]), (3, ["forward", "back", "right"])],
)
def test_gps_heading(heading: int, blocked: list[str]) -> None:
    fw = Firmware()
    fw.H.gps = True
    w = fw.world
    w.x, w.y, w.z, w.heading = 10, 70, -5, heading
    dx, dz = {0: (0, -1), 1: (1, 0), 2: (0, 1), 3: (-1, 0)}[heading]
    if "forward" in blocked:
        fw.block(10 + dx, 70, -5 + dz)
    if "back" in blocked:
        fw.block(10 - dx, 70, -5 - dz)
    if "right" in blocked:
        rx, rz = {0: (1, 0), 1: (0, 1), 2: (-1, 0), 3: (0, -1)}[heading]
        fw.block(10 + rx, 70, -5 + rz)
    fw.boot(run_ms=10_000)
    pose = fw.exec("p", "taas.pose()")["values"][0]
    assert (pose["x"], pose["y"], pose["z"], pose["heading"], pose["source"]) == (10, 70, -5, heading, "gps")
    assert (w.x, w.y, w.z, w.heading) == (10, 70, -5, heading)


def test_gps_fix_correction() -> None:
    fw = Firmware()
    fw.boot()
    with_pose(fw, 0, 64, 0, 0)
    fw.H.gps = True
    w = fw.world
    w.x, w.y, w.z = 3, 64, 0
    r = fw.exec("fix", "taas.gps_fix()")
    assert (r["values"][0]["x"], r["values"][0]["source"]) == (3, "gps")
    fw.run(300)
    corr = [e for e in fw.events() if e["name"] == "taas_pose_correction"]
    assert corr[0]["args"][0]["from"]["x"] == 0
    assert corr[0]["args"][0]["to"]["x"] == 3


def test_gps_fix_without_gps(fw: Firmware) -> None:
    assert fw.exec("fix", "taas.gps_fix()")["values"] == [None, "no GPS fix"]


# 25
def test_untracked_access(fw: Firmware) -> None:
    with_pose(fw)
    r = fw.exec("u", "_G.turtle.forward()")
    assert r["values"] == [True]
    assert fw.world.z == -1
    assert r["pose"]["z"] == 0
    assert r["pose"]["moves_since_fix"] == 0


# protocol details
def test_hello_fields(fw: Firmware) -> None:
    hello = fw.messages[0]
    assert hello["type"] == "hello"
    assert hello["firmware"] == "2.0.0"
    assert hello["protocol"] == 2
    assert hello["computer_id"] == 7
    assert hello["label"] == "7"
    assert len(hello["boot"]) == 16
    assert hello["max_message"] == MAX
    assert (hello["running"], hello["queued"], hello["outbox_dropped"]) == ([], [], 0)
    assert fw.exec("b", "taas.boot")["values"] == [hello["boot"]]


def test_existing_label_kept() -> None:
    fw = Firmware()
    fw.H.label = "Digger"
    fw.boot()
    assert fw.messages[0]["label"] == "Digger"


def test_url_and_token() -> None:
    fw = Firmware()
    fw.boot()
    assert fw.H.connects[1].url == "wss://turtle.mykinsky.org/ws/turtle"
    assert fw.H.connects[1].headers["Authorization"] is None
    fw2 = Firmware()
    fw2.H.settings["taas.url"] = "ws://127.0.0.1:8000/ws/turtle"
    fw2.H.settings["taas.token"] = "s3cret"
    fw2.boot()
    assert fw2.H.connects[1].url == "ws://127.0.0.1:8000/ws/turtle"
    assert fw2.H.connects[1].headers["Authorization"] == "Bearer s3cret"
    fw3 = Firmware()
    fw3.H.settings["taas.url"] = "ws://ignored"
    fw3.boot("ws://arg/ws/turtle")
    assert fw3.H.connects[1].url == "ws://arg/ws/turtle"


def test_legacy_websocket_signature() -> None:
    fw = Firmware()
    fw.H.ws_legacy = True
    fw.boot()
    assert fw.H.connects[1].legacy is True
    assert fw.messages[0]["type"] == "hello"


def test_reconnect_backoff() -> None:
    fw = Firmware()
    fw.H.ws_mode = "fail"
    fw.boot(run_ms=60_000)
    times = [fw.H.connects[i].t for i in range(1, len(fw.H.connects) + 1)]
    gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
    assert all(950 <= g <= 1200 for g in gaps[:4])
    assert any(g >= 4000 for g in gaps[5:])
    assert all(g <= 36_500 for g in gaps)


def test_connect_watchdog() -> None:
    fw = Firmware()
    fw.H.ws_mode = "hang"
    fw.boot(run_ms=35_000)
    assert len(fw.H.connects) == 2
    assert "Connection attempt timed out." in fw.output()


def test_heartbeat(fw: Firmware) -> None:
    fw.run(25_000)
    beats = fw.of_type("heartbeat")
    assert len(beats) == 1
    assert beats[0]["fuel"] == 1000
    assert beats[0]["running"] == 0
    assert beats[0]["pose"] is None


def test_duplicate_id_and_bad_fields(fw: Firmware) -> None:
    fw.request(type="exec", id="dup", src="sleep(1)")
    fw.request(type="exec", id="dup", src="1")
    fw.run(1500)
    dup = [r for r in fw.results() if r["id"] == "dup"]
    assert dup[0]["error"]["kind"] == "duplicate_id"
    assert dup[1]["ok"] is True
    assert fw.exec("t", "1", timeout=-1)["error"]["kind"] == "bad_request"
    assert fw.exec("q", "1", queue="")["error"]["kind"] == "bad_request"
    assert fw.exec("s", "")["error"]["kind"] == "bad_request"
    assert fw.call("sp", type="set_pose", x=1.5, y=0, z=0, heading=0)["error"]["kind"] == "bad_request"
    assert fw.call("sp2", type="set_pose", x=1, y=0, z=0, heading=4)["error"]["kind"] == "bad_request"
    assert fw.call("cf", type="config", max_message=10)["error"]["kind"] == "bad_request"


def test_status_value(fw: Firmware) -> None:
    fw.request(type="exec", id="run", queue="q", src="sleep(5)")
    fw.request(type="exec", id="wait", queue="q", src="1")
    fw.run(500)
    st = fw.call("st", type="status")["values"][0]
    assert st["running"][0]["id"] == "run"
    assert st["running"][0]["queue"] == "q"
    assert st["running"][0]["waiting_for"] == "timer"
    assert st["running"][0]["ms"] >= 400
    assert st["queued"] == [{"id": "wait", "queue": "q"}]
    assert st["events"]["allow"] is None
    assert "alarm" in st["events"]["deny"]
    for k in ("firmware", "protocol", "boot", "uptime_ms", "label", "fuel", "fuel_limit", "outbox", "outbox_dropped"):
        assert k in st
    assert st["max_message"] == MAX


def test_config_reply_and_max_message(fw: Firmware) -> None:
    r = fw.call("c", type="config", max_message=8192, events={"enabled": False})
    assert r["values"][0]["max_message"] == 8192
    assert r["values"][0]["events"]["enabled"] is False
    fw.exec("big", "string.rep('z', 20000)")
    assert all(len(s) <= 8192 for s in fw.raw)
    fw.queue_event("redstone")
    fw.run(300)
    assert fw.events() == []


def test_internal_errors_never_kill(fw: Firmware) -> None:
    fw.exec("x", "taas.emit = nil")
    fw.exec("y", "turtle = nil")
    assert fw.exec("z", "1")["values"] == [1]
