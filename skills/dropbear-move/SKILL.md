---
name: dropbear-move
description: Make the simulated Dropbear humanoid perform a whole-body motion from a sentence (wave, walk, kick, squat, dance), through the dropbear MCP tools. Simulation only. Use when asked to move, demo or test Dropbear in the live session.
---

# Move Dropbear (simulation)

Dropbear runs as a motor twin in dropbear-wbc's live session. You never send joint angles. You send a sentence,
the session turns it into a motion clip, a speed gate checks it against the motors, and the tracking policy
performs it. Read `safety.md` in this folder before the first `perform`.

## Tools (MCP server `mcp_server.py`)

| tool | use |
|---|---|
| `find_motion(text, k)` | see which library clips match before asking for a motion. Offline. |
| `session_status()` | check the session is armed before anything else |
| `perform(text)` | ask for one motion. One prompt in flight at a time. |
| `prompt_status(name)` | follow it: waiting for clip, clip ready, spliced, or refused |
| `robot_pose()` | root position, to check the robot is upright and where it is |
| `run_routine(steps)` | up to 6 motions in a row, with the checks below done for you between steps |

## Procedure

1. `session_status()`. If physics is not armed, stop and tell the user to start the live session
   (`bash tools/live_session.sh` in a dropbear-wbc checkout; it starts the web page too). Do not retry in a loop.
2. Break the request into single motions, one sentence each, in the form the library uses:
   "a person waves hello with the right hand", "a person walks forward", "a person squats down".
3. For each motion, `find_motion(text)` first. A top score from a Kimodo-generated clip of the same action means the
   tracker has seen it. Prefer that wording.
4. `robot_pose()` and note z. Then `perform(text)`.
5. Poll `prompt_status(name)` every 1-2 s. Generation takes 8.5-10.6 s.
6. Verify after it is spliced: note `session_status()` physics `restarts`, wait `splice_len_s` from
   `prompt_status` (about 5 s if it is missing), then check again. A higher `fall` count means the robot fell and
   the simulator reset it, so its z is back at the start. Root z below about half the starting z also means a
   fall. Stop the sequence and report it.
7. Only then send the next motion.

## Routines

For a sequence ("wave, then squat, then walk forward"), check the wording of each step with `find_motion`, then
send the whole list to `run_routine`. It does steps 4-7 above for every step and stops on the first refusal, fall, reset, tool error
or timeout. Report `steps_done` of `steps` and the reason in `stopped`. The number of steps finished in a row is
the routine's task horizon; say it plainly, short or not.

## Stop conditions

- `refused`: the speed gate found a motor over its no-load speed. Report the motor it names. Do not reword the
  same motion to get around the gate.
- A fall (step 6). Do not continue the sequence.
- The session reports finished, or any tool error twice in a row.
- The user says stop.

## What this does not cover

Real hardware. There is no tool here that reaches a motor, and none should be added to this skill.
