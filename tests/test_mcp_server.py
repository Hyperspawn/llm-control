import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import mcp_server as ms


class FakeLive:
    """Stands in for dropbear-wbc tools/live_web.py."""

    def __init__(self, armed=True):
        self.armed = armed
        self.prompts = []
        self.z = 0.95
        self.restarts = {}  # None: an older live_web.py that does not report restarts
        self.state_ok = True
        self.auto = None  # set to a dict to update each new prompt with it (e.g. spliced at once)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def _handler(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj, code=200):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                if self.path == "/events":
                    phys = {"armed": fake.armed, "running": fake.armed, "finished": False}
                    if fake.restarts is not None:
                        phys["restarts"] = dict(fake.restarts)
                    self._send({"prompts": fake.prompts, "physics": phys})
                elif self.path == "/state" and fake.state_ok:
                    self._send({"seq": 4, "t": 12.5, "p": [0.1, 0.2, fake.z, 0, 0, 0], "q": []})
                else:
                    self._send({}, 404)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                text = json.loads(self.rfile.read(n))["text"]
                name = f"web_{len(fake.prompts) + 1}"
                fake.prompts.append({"name": name, "text": text, "clip": None, "spliced": None, "gate": None,
                                     "refused": False})
                if fake.auto:
                    fake.prompts[-1].update(fake.auto(len(fake.prompts)) if callable(fake.auto) else fake.auto)
                self._send({"name": name})

        return H

    def close(self):
        self.srv.shutdown()


class StubRanker:
    how = "stub"

    def rank(self, text, k):
        clips = [{"clip": "wave_ts1.19_v6", "description": "a person waves hello", "seconds": 4.0,
                  "source": "kimodo_gen"},
                 {"clip": "kick_ts1.19_v6", "description": "a person kicks a ball", "seconds": 3.0,
                  "source": "kimodo_gen"}]
        return [(0.9 - 0.1 * i, c) for i, c in enumerate(clips[:k])]


@pytest.fixture
def live():
    f = FakeLive()
    yield f
    f.close()


def server(url):
    return ms.Server(ms.Live(url), ranker_factory=StubRanker)


def call(srv, tool, **args):
    out = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}})
    return out["result"]


def test_remote_host_refused():
    with pytest.raises(ValueError):
        ms.Live("http://10.0.0.5:8765")
    ms.Live("http://10.0.0.5:8765", allow_remote=True)


def test_initialize_and_list():
    srv = server("http://127.0.0.1:1")
    init = srv.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
    assert init["result"]["capabilities"] == {"tools": {}}
    names = {t["name"] for t in srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    assert names == {"find_motion", "session_status", "perform", "prompt_status", "robot_pose", "run_routine"}
    assert srv.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert srv.handle({"jsonrpc": "2.0", "id": 2, "method": "nope"})["error"]["code"] == -32601


def test_find_motion_offline():
    r = call(server("http://127.0.0.1:1"), "find_motion", text="wave", k=1)
    assert not r.get("isError")
    assert r["structuredContent"]["clips"][0]["clip"] == "wave_ts1.19_v6"


def test_perform_flow_and_one_at_a_time(live):
    srv = server(live.url)
    r = call(srv, "perform", text="a person waves hello")
    name = r["structuredContent"]["name"]
    assert call(srv, "prompt_status", name=name)["structuredContent"]["state"] == "waiting for clip"
    second = call(srv, "perform", text="a person kicks")
    assert second["isError"] and "in flight" in second["content"][0]["text"]
    live.prompts[-1]["spliced"] = 3.2
    assert call(srv, "prompt_status", name=name)["structuredContent"]["state"] == "spliced"
    assert not call(srv, "perform", text="a person kicks").get("isError")


def test_refused_prompt_frees_the_slot(live):
    srv = server(live.url)
    name = call(srv, "perform", text="a person does a backflip")["structuredContent"]["name"]
    live.prompts[-1].update(refused=True, gate="refused: LL_knee would need 1.4x its no-load speed")
    st = call(srv, "prompt_status", name=name)["structuredContent"]
    assert st["state"] == "refused" and "LL_knee" in st["gate"]
    assert not call(srv, "perform", text="a person waves").get("isError")


def test_not_armed_sends_nothing():
    f = FakeLive(armed=False)
    try:
        r = call(server(f.url), "perform", text="a person waves")
        assert r["isError"] and "not armed" in r["content"][0]["text"]
        assert f.prompts == []
    finally:
        f.close()


def test_unreachable_session_is_a_tool_error():
    r = call(server("http://127.0.0.1:1"), "session_status")
    assert r["isError"] and "not reachable" in r["content"][0]["text"]


def test_text_bounds(live):
    srv = server(live.url)
    assert call(srv, "perform", text="")["isError"]
    assert call(srv, "perform", text="x" * 301)["isError"]


def test_robot_pose(live):
    r = call(server(live.url), "robot_pose")["structuredContent"]
    assert r["root_xyz_m"] == [0.1, 0.2, 0.95] and r["t_s"] == 12.5


def test_stdio_loop():
    srv = server("http://127.0.0.1:1")
    fin = io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\nnot json\n\n')
    fout = io.StringIO()
    srv.serve(fin, fout)
    lines = [json.loads(x) for x in fout.getvalue().splitlines()]
    assert lines[0]["result"] == {} and lines[1]["error"]["code"] == -32700


def test_real_ranker_word_overlap():
    import ask
    r = ask.Ranker()
    best = r.rank("kick the ball", 3)
    assert len(best) == 3 and all("clip" in c for _, c in best)


class FakeTime:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def sleep(self, s):
        self.slept.append(s)
        self.t += s

    def clock(self):
        return self.t


def routine_server(url, ft):
    return ms.Server(ms.Live(url), ranker_factory=StubRanker, sleep=ft.sleep, clock=ft.clock)


def test_routine_runs_every_step(live):
    live.auto = {"clip": "c", "spliced": 1.0, "splice_len_s": 5.6}
    ft = FakeTime()
    r = call(routine_server(live.url, ft), "run_routine", steps=["a person waves hello", "a person kicks a ball"])
    out = r["structuredContent"]
    assert out["completed"] and out["steps_done"] == 2 and out["stopped"] is None
    assert [x["result"] for x in out["log"]] == ["done", "done"]
    assert ft.slept == [5.6, 5.6]  # held for the spliced length live_web.py reports
    assert [p["text"] for p in live.prompts] == ["a person waves hello", "a person kicks a ball"]


def test_routine_stops_on_refusal(live):
    live.auto = lambda n: ({"refused": True, "gate": "refused: LL_knee would need 1.4x its no-load speed"}
                           if n == 2 else {"clip": "c", "spliced": 1.0})
    out = call(routine_server(live.url, FakeTime()), "run_routine",
               steps=["a person waves", "a person does a backflip", "a person squats"])["structuredContent"]
    assert out["steps_done"] == 1 and not out["completed"] and "refused" in out["stopped"]
    assert out["log"][1]["result"] == "refused" and "LL_knee" in out["log"][1]["gate"]
    assert len(live.prompts) == 2  # the third step was never sent


def test_routine_stops_on_fall(live):
    def auto(n):
        if n == 1:
            live.z = 0.3
        return {"clip": "c", "spliced": 1.0}
    live.auto = auto
    out = call(routine_server(live.url, FakeTime()), "run_routine", steps=["a person dances", "a person waves"],
               hold_s=0)["structuredContent"]
    assert out["log"][0]["result"] == "fell" and "fell" in out["stopped"] and len(live.prompts) == 1


def test_routine_times_out(live):
    ft = FakeTime()
    out = call(routine_server(live.url, ft), "run_routine", steps=["a person waves"], timeout_s=5)["structuredContent"]
    assert out["log"][0]["result"] == "timeout" and out["steps_done"] == 0


def test_routine_bounds(live):
    srv = routine_server(live.url, FakeTime())
    assert call(srv, "run_routine", steps=[])["isError"]
    assert call(srv, "run_routine", steps=["a"] * 7)["isError"]
    assert call(srv, "run_routine", steps=["ok", ""])["isError"]
    assert live.prompts == []


def test_routine_default_hold_without_splice_length(live):
    live.auto = {"clip": "c", "spliced": 1.0}
    ft = FakeTime()
    call(routine_server(live.url, ft), "run_routine", steps=["a person waves"])
    assert ft.slept == [ms.DEFAULT_HOLD_S]


def test_routine_sees_a_fall_after_the_reset(live):
    # a fall resets the env: the root is back up at the start height, only the restart count shows it
    def auto(n):
        live.restarts = {"fall": 1}
        return {"clip": "c", "spliced": 1.0}
    live.auto = auto
    out = call(routine_server(live.url, FakeTime()), "run_routine", steps=["a person dances", "a person waves"],
               hold_s=0)["structuredContent"]
    assert out["log"][0]["result"] == "fell" and out["log"][0]["root_z_m"] == 0.95
    assert "fell" in out["stopped"] and len(live.prompts) == 1


def test_routine_stops_on_time_out_reset(live):
    live.restarts = {"fall": 2}
    def auto(n):
        live.restarts = {"fall": 2, "time-out": 1}
        return {"clip": "c", "spliced": 1.0}
    live.auto = auto
    out = call(routine_server(live.url, FakeTime()), "run_routine", steps=["a person walks", "a person waves"],
               hold_s=0)["structuredContent"]
    assert out["log"][0]["result"] == "reset" and "time-out" in out["stopped"]


def test_routine_keeps_its_log_on_a_tool_error(live):
    def auto(n):
        live.state_ok = False  # /state goes away after the first step is sent
        return {"clip": "c", "spliced": 1.0}
    live.auto = auto
    r = call(routine_server(live.url, FakeTime()), "run_routine", steps=["a person waves", "a person squats"], hold_s=0)
    out = r["structuredContent"]
    assert not r.get("isError") and out["log"][0]["result"] == "error" and "step 1" in out["stopped"]
    assert out["steps_done"] == 0 and len(live.prompts) == 1
