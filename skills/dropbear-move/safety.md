# Safety: dropbear-move

- Simulation only. The MCP server refuses a live session on another machine unless it was started with
  `--allow-remote`. Nothing in this skill commands a motor.
- One motion at a time. `perform` refuses a new prompt while one is in flight.
- The speed gate is the authority. A refused motion stays refused; rewording it to slip past the gate is not allowed.
- A fall ends the sequence. Report it with the motion and the time.
- Before any of this goes near the physical robot: the hardware gate (`tools/telemetry_issue_scan.py`) must pass on
  the same policy and motion, the firmware comms-timeout must be fixed, and a person must be at the e-stop.
  Those are outside what an agent decides.
