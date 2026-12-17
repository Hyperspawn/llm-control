"""Dropbear as tools for a coding agent: an MCP server over stdio, standard library only.

Claude Code, Codex or any MCP client can find a motion in Dropbear's clip library and ask the live session to
perform it. The agent gets bounded tools, never joint commands: a sentence goes in, the live session generates the
motion with Kimodo, its speed gate can refuse it, and the motor-twin tracker performs it. Same idea as Unitree's
RobotSkills (Dec 2026): skills are folders an agent reads (`skills/`), the robot side only exposes safe verbs.

Tools
  find_motion(text, k)     rank the 138-clip library for a sentence (offline, no simulator)
  session_status()         is the live session up, armed, finished
  perform(text)            send a sentence to the live session (one at a time)
  prompt_status(name)      clip ready? spliced? refused by the speed gate?
  robot_pose()             root position and time of the simulated robot
  run_routine(steps)       a short sequence of motions, each checked for refusal and falls before the next

Simulation only. `perform` talks to dropbear-wbc's `tools/live_web.py` (default http://127.0.0.1:8765) and refuses
any host that is not this machine, unless started with --allow-remote. Nothing here can reach a motor.

  python mcp_server.py                             # stdio; register it in your MCP client
  claude mcp add dropbear -- python /path/to/llm-control/mcp_server.py
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PROTOCOL = "2025-06-18"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
IN_FLIGHT_TIMEOUT_S = 60.0
ROUTINE_MAX_STEPS = 6
DEFAULT_HOLD_S = 4.8  # hold when /events has no spliced length: a 4.0 s generated clip plus a small speed-gate stretch
FALL_Z_FRACTION = 0.5  # root z under this share of the starting z counts as a fall (same as the skill)


class ToolError(Exception):
    pass


class Live:
    """Thin client for dropbear-wbc tools/live_web.py."""

    def __init__(self, url: str, allow_remote: bool = False, timeout: float = 5.0):
        host = urllib.parse.urlparse(url).hostname or ""
        if host not in LOCAL_HOSTS and not allow_remote:
            raise ValueError(f"live session host {host!r} is not this machine; start with --allow-remote to allow it")
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.last: dict | None = None  # {"name", "sent"} of the prompt in flight

    def _req(self, path: str, body: dict | None = None) -> dict:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method="POST" if data else "GET",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise ToolError(f"live session answered {e.code}: {e.read()[:200].decode(errors='replace')}") from e
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise ToolError(f"live session not reachable at {self.url} ({e}). Start it from a dropbear-wbc "
                            "checkout: bash tools/live_session.sh (it starts tools/live_web.py too)") from e

    def events(self) -> dict:
        return self._req("/events")

    def find(self, name: str) -> dict | None:
        return next((p for p in self.events().get("prompts", []) if p.get("name") == name), None)

    def busy(self) -> str | None:
        """Name of the prompt still in flight, or None. A prompt is done once spliced, refused or stale."""
        if not self.last:
            return None
        if time.time() - self.last["sent"] > IN_FLIGHT_TIMEOUT_S:
            self.last = None
            return None
        rec = self.find(self.last["name"])
        if rec and (rec.get("spliced") is not None or rec.get("refused")):
            self.last = None
            return None
        return self.last["name"]

    def send(self, text: str) -> str:
        name = self._req("/prompt", {"text": text}).get("name")
        if not name:
            raise ToolError("live session did not return a prompt name")
        self.last = {"name": name, "sent": time.time()}
        return name


def _ranker():
    import ask  # noqa: PLC0415  (loads data/clips.json; optional sentence-transformers)
    return ask.Ranker()


TOOLS = [
    {"name": "find_motion",
     "description": "Rank Dropbear's motion library for a sentence. Returns the best clips with score, length in "
                    "seconds and source (Kimodo-generated or retargeted mocap). Offline; no simulator needed.",
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string", "description": "what the robot should do, e.g. 'wave hello with the right hand'"},
         "k": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5}}, "required": ["text"]}},
    {"name": "session_status",
     "description": "State of the live simulation session: running, armed, finished, and the last prompts.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "perform",
     "description": "Ask the simulated Dropbear to perform a motion described in one sentence (1-300 chars). The "
                    "live session generates the clip; its speed gate may refuse it. One prompt at a "
                    "time: call prompt_status until it is spliced or refused before sending the next.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "prompt_status",
     "description": "Progress of a prompt sent with perform: clip ready, spliced into the running robot, or refused "
                    "by the motor speed gate (with the motor and the reason).",
     "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "robot_pose",
     "description": "Simulation time and root position (x, y, z in m) of the simulated robot.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "run_routine",
     "description": "Perform up to 6 motions in order, one sentence each. Each step is sent, followed until spliced, "
                    "held for its spliced length, then checked: a refusal, a fall or reset of the robot, root z under half "
                    "the start, a tool error or a timeout stops the routine. Returns a log per step and how many steps finished. Blocks until "
                    "done, about 15-25 s per generated step.",
     "inputSchema": {"type": "object", "properties": {
         "steps": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": ROUTINE_MAX_STEPS},
         "hold_s": {"type": "number", "minimum": 0, "maximum": 20,
                    "description": "seconds to wait after each splice; default the spliced clip length"},
         "timeout_s": {"type": "number", "minimum": 5, "maximum": 60, "default": 30,
                       "description": "per step, from send to splice"}},
         "required": ["steps"]}},
]


class Server:
    def __init__(self, live: Live, ranker_factory=_ranker, sleep=time.sleep, clock=time.monotonic):
        self.live = live
        self._sleep, self._clock = sleep, clock
        self._ranker_factory = ranker_factory
        self._ranker = None

    def ranker(self):
        if self._ranker is None:
            self._ranker = self._ranker_factory()
        return self._ranker

    # tools -------------------------------------------------------------------------------------------------------
    def find_motion(self, text: str, k: int = 5) -> dict:
        text = str(text).strip()
        if not text:
            raise ToolError("text is empty")
        k = max(1, min(20, int(k)))
        r = self.ranker()
        return {"ranking": getattr(r, "how", "?"),
                "clips": [{"clip": c["clip"], "score": round(float(s), 4), "description": c.get("description"),
                           "seconds": c.get("seconds"), "source": c.get("source")} for s, c in r.rank(text, k)]}

    def session_status(self) -> dict:
        ev = self.live.events()
        return {"physics": ev.get("physics", {}), "prompts": ev.get("prompts", [])[-4:]}

    def perform(self, text: str) -> dict:
        text = str(text).strip()
        if not text or len(text) > 300:
            raise ToolError("text must be 1-300 characters")
        phys = self.live.events().get("physics", {})
        if not phys.get("armed") or phys.get("finished"):
            raise ToolError(f"live session is not armed (physics: {phys}). Nothing was sent.")
        busy = self.live.busy()
        if busy:
            raise ToolError(f"prompt {busy} is still in flight; wait for prompt_status to show spliced or refused")
        name = self.live.send(text)
        return {"name": name, "next": "call prompt_status with this name until spliced or refused"}

    def prompt_status(self, name: str) -> dict:
        rec = self.live.find(str(name))
        if rec is None:
            raise ToolError(f"no prompt named {name!r} in the last 8 prompts")
        state = ("refused" if rec.get("refused") else "spliced" if rec.get("spliced") is not None
                 else "clip ready" if rec.get("clip") else "waiting for clip")
        return {"state": state} | rec

    def robot_pose(self) -> dict:
        st = self.live._req("/state")
        p = st.get("p") or []
        if len(p) < 3:
            raise ToolError("no physics state published yet")
        return {"t_s": st.get("t"), "seq": st.get("seq"), "root_xyz_m": p[:3]}

    def _restarts(self) -> dict | None:
        """Reference restarts by reason ("fall", "time-out") from /events, or None if live_web.py does not report them."""
        r = self.live.events().get("physics", {}).get("restarts")
        return None if r is None else {str(k): int(v) for k, v in r.items()}

    def run_routine(self, steps: list, hold_s: float | None = None, timeout_s: float = 30.0) -> dict:
        if not isinstance(steps, list) or not 1 <= len(steps) <= ROUTINE_MAX_STEPS:
            raise ToolError(f"steps must be a list of 1-{ROUTINE_MAX_STEPS} sentences")
        steps = [str(x).strip() for x in steps]
        if any(not x or len(x) > 300 for x in steps):
            raise ToolError("each step must be 1-300 characters")
        timeout_s = max(5.0, min(60.0, float(timeout_s)))
        z0 = self.robot_pose()["root_xyz_m"][2]
        log, t_start, stopped = [], self._clock(), None
        for i, text in enumerate(steps):
            rec = {"step": i + 1, "text": text}
            log.append(rec)
            try:
                before = self._restarts()
                name = self.perform(text)["name"]
            except ToolError as e:
                rec["result"], stopped = "not sent", str(e)
                break
            rec["name"], t0 = name, self._clock()
            try:
                while True:
                    st = self.prompt_status(name)
                    if st["state"] in ("spliced", "refused"):
                        break
                    if self._clock() - t0 > timeout_s:
                        st = {"state": "timeout"}
                        break
                    self._sleep(1.0)
                rec["result"] = st["state"]
                if st["state"] == "refused":
                    rec["gate"], stopped = st.get("gate"), f"step {i + 1} refused by the speed gate"
                    break
                if st["state"] == "timeout":
                    stopped = f"step {i + 1} not spliced within {timeout_s:.0f} s"
                    break
                # generated clips are 4.0 s before the speed gate stretches them; live_web.py reports the spliced length
                hold = float(hold_s) if hold_s is not None else float(st.get("splice_len_s") or DEFAULT_HOLD_S)
                self._sleep(max(0.0, min(20.0, hold)))
                after = self._restarts()
                z = self.robot_pose()["root_xyz_m"][2]
            except ToolError as e:
                rec["result"], stopped = "error", f"step {i + 1}: {e}"
                break
            rec["root_z_m"] = round(float(z), 3)
            reset = [k for k in (after or {}) if (after or {}).get(k, 0) > (before or {}).get(k, 0)]
            if reset:  # the env reset the robot; its root z is back at the start, so z alone would miss this
                rec["result"] = "fell" if "fall" in reset else "reset"
                stopped = f"robot {'fell' if 'fall' in reset else 'was reset (' + ', '.join(reset) + ')'} during step {i + 1}"
                break
            if z < FALL_Z_FRACTION * z0:
                rec["result"], stopped = "fell", f"robot fell during step {i + 1} (root z {z:.2f} m, start {z0:.2f} m)"
                break
            rec["result"] = "done"
        done = sum(r["result"] == "done" for r in log)
        return {"steps_done": done, "steps": len(steps), "completed": done == len(steps), "stopped": stopped,
                "start_root_z_m": round(float(z0), 3), "seconds": round(self._clock() - t_start, 1), "log": log}

    # JSON-RPC ----------------------------------------------------------------------------------------------------
    def call(self, name: str, args: dict) -> dict:
        fn = {"find_motion": self.find_motion, "session_status": self.session_status, "perform": self.perform,
              "prompt_status": self.prompt_status, "robot_pose": self.robot_pose,
              "run_routine": self.run_routine}.get(name)
        if fn is None:
            return {"content": [{"type": "text", "text": f"unknown tool {name}"}], "isError": True}
        try:
            out = fn(**(args or {}))
            return {"content": [{"type": "text", "text": json.dumps(out)}], "structuredContent": out}
        except (ToolError, TypeError) as e:
            return {"content": [{"type": "text", "text": str(e)}], "isError": True}

    def handle(self, msg: dict) -> dict | None:
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:  # notification
            return None
        if method == "initialize":
            res = {"protocolVersion": (msg.get("params") or {}).get("protocolVersion") or PROTOCOL,
                   "capabilities": {"tools": {}},
                   "serverInfo": {"name": "dropbear-llm-control", "version": "0.1.0"},
                   "instructions": "Simulation only. Read skills/dropbear-move/SKILL.md and safety.md first."}
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            p = msg.get("params") or {}
            res = self.call(p.get("name", ""), p.get("arguments") or {})
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": res}

    def serve(self, fin=sys.stdin, fout=sys.stdout) -> None:
        for line in fin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
            else:
                out = self.handle(msg)
            if out is not None:
                fout.write(json.dumps(out) + "\n")
                fout.flush()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--live", default="http://127.0.0.1:8765", help="dropbear-wbc tools/live_web.py address")
    ap.add_argument("--allow-remote", action="store_true", help="allow a live session on another machine")
    args = ap.parse_args(argv)
    Server(Live(args.live, args.allow_remote)).serve()
    return 0


if __name__ == "__main__":
    sys.exit(main())
