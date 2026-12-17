# llm-control

Language to motion for Dropbear: type a sentence, the robot moves.

[Dropbear](https://github.com/Hyperspawn/Dropbear) › [Learning and control](https://github.com/Hyperspawn/dropbear-wbc) › **llm-control**

[![code: PolyForm Noncommercial](https://img.shields.io/badge/code-PolyForm%20Noncommercial%201.0-1f6feb)](LICENSE) [![assets: CC BY-NC-SA 4.0](https://img.shields.io/badge/assets-CC%20BY--NC--SA%204.0-8250df)](LICENSE-ASSETS)

Type what Dropbear should do; it moves. This repository is the language end of Dropbear's motion stack. A sentence
picks or generates a motion, a tracking policy trained on the robot's motor twin performs it, and the live session
does this while the simulated robot keeps running.

<p align="center"><img src="docs/live_text_demo.gif" width="100%" alt="Live session: wave hello, walk forward, kick the ball, spliced into the running robot"></p>

*The live session in simulation: each prompt is spliced into the running reference and the motor-twin robot
performs it. The right panel shows every motor's torque against its datasheet.*

## Quick start (no GPU, no simulator)

```bash
git clone https://github.com/Hyperspawn/llm-control && cd llm-control
python ask.py "do a golf swing"            # the 5 best clips from Dropbear's 138-clip motion library
python ask.py "kick the ball" --fetch      # + download the best clip (Hugging Face) into clips/
python ask.py --interactive
pip install sentence-transformers          # optional: semantic ranking (all-MiniLM-L6-v2) instead of word overlap
```

`data/clips.json` describes every clip in [dropbear_motions](https://github.com/Hyperspawn/dropbear_motions): the
Kimodo prompt that generated it, or a description of the source motion. Preview a fetched clip with that repository's
`tools/preview.py`.

## The live session

| Stage | What | Where |
|---|---|---|
| text → motion | retrieval (this repository's `ask.py`, the live tool's `text_to_motion.py`) or generation with NVIDIA Kimodo-G1 | dropbear-wbc `tools/text_to_motion.py`, `tools/kimodo_live_service.py` |
| G1 → Dropbear | generated G1 motion retargeted onto Dropbear | dropbear-wbc `dropbear_wbc.motion.g1_to_dropbear` |
| live reference | each clip spliced into the running reference, cross-faded, placed where the robot is | dropbear-wbc `MotionStream` |
| tracking | the motion-library tracker trained on the motor twin | [dropbear-wbc policies](https://huggingface.co/Hyperspawn/dropbear-wbc) |
| physics | Isaac Lab on the CPU at real time for one robot | `tools/live_session.sh` + the browser page at :8765 |

Measured: 8.5-10.6 s from prompt to motion with generation, 10-18 ms with retrieval. The full write-up, with every
number and what is next, is [docs/TEXT_TO_MOTION.md](docs/TEXT_TO_MOTION.md). GR00T integration notes:
[docs/GROOT.md](docs/GROOT.md). Run the live session from a [dropbear-wbc](https://github.com/Hyperspawn/dropbear-wbc)
checkout (Isaac Lab 2.2).

## For coding agents (MCP)

`mcp_server.py` puts the live session behind six bounded tools, so Claude Code, Codex or any MCP client can drive
the simulated robot by sentence. Standard library only.

```bash
claude mcp add dropbear -- python /path/to/llm-control/mcp_server.py --live http://127.0.0.1:8765
```

| tool | does |
|---|---|
| `find_motion` | ranks the 138 library clips for a sentence, offline |
| `session_status` | whether physics is armed and what prompts are in flight |
| `perform` | sends one sentence to the live session. Refused unless physics is armed, and one at a time |
| `prompt_status` | waiting for clip, clip ready, spliced, or refused by the speed gate (with the motor it names) |
| `robot_pose` | root position and sim time from the live session |
| `run_routine` | up to 6 motions in a row; stops on a refusal, a fall or reset, a tool error or a timeout and says how many steps finished |

No tool sends joint angles or reaches a motor. The server refuses a live session on another machine unless started
with `--allow-remote`. The procedure, checks and stop conditions an agent should follow are in
[skills/dropbear-move/SKILL.md](skills/dropbear-move/SKILL.md) and [safety.md](skills/dropbear-move/safety.md), in
the Agent Skills format Unitree uses for unitree_robotskills. Tests: `python -m pytest tests`.

## What this does not prove

- Everything here runs in simulation, on a motor twin built from datasheets. Nothing has run on the real robot.
- Retrieval picks from clips the tracker already handles; generated motions can still fall. The live tool refuses
  clips the real-motor tracker could not hold.

## How it fits

Part of **Learning and control** (Training, policies, teleop and the control stack). Hub: [dropbear-wbc](https://github.com/Hyperspawn/dropbear-wbc). Neighbours: [dropbear-wbc](https://github.com/Hyperspawn/dropbear-wbc), [dropbear_motions](https://github.com/Hyperspawn/dropbear_motions), [dropbear-locomotion](https://github.com/Hyperspawn/dropbear-locomotion), [dropbear-research](https://github.com/Hyperspawn/dropbear-research), [dropbear_control](https://github.com/Hyperspawn/dropbear_control), [dropbear_teleop](https://github.com/Hyperspawn/dropbear_teleop), [dropbear_sim2real](https://github.com/Hyperspawn/dropbear_sim2real), [dropbear_testing](https://github.com/Hyperspawn/dropbear_testing).
The whole ecosystem: [Dropbear](https://github.com/Hyperspawn/Dropbear) (start there) · docs: [dropbear_docs](https://github.com/Hyperspawn/dropbear_docs).

## Credits

Text-to-motion generation: NVIDIA Kimodo-G1. Sentence embeddings: all-MiniLM-L6-v2. The live session, retargeting and trackers: dropbear-wbc.

## Licence

Code: [PolyForm Noncommercial 1.0.0](LICENSE). Everything else (CAD, models, docs, images, video, data, weights): [CC BY-NC-SA 4.0](LICENSE-ASSETS). Noncommercial use, sharing and remixing are welcome; commercial use needs a license from [Hyperspawn](https://hyperspawn.co) (priyanshu@hyperspawn.co). Files published here before 2026-11-30 keep the MIT licence they were published under (LICENSE-2025). "Dropbear" and "Hyperspawn" are trademarks: see [TRADEMARKS.md](TRADEMARKS.md).
