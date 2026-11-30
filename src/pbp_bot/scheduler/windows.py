"""Windows Task Scheduler backend (schtasks + task XML).

Defaults: runs only while the user is logged on (a locked screen is fine). That is
what lets the bot read the password from Windows Credential Manager. Option
`logged_off=True` registers the task with a stored Windows password ("Run whether
user is logged on or not"); schtasks then asks the human to type that Windows
password. WakeToRun is on, but the PC must be allowed to wake: Control Panel ->
Power Options -> Change plan settings -> Advanced -> Sleep -> Allow wake timers -> Enable.
"""
from __future__ import annotations

import getpass
import os
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from .base import SchedState, ScheduleSpec, local_triggers, run

NAME = "windows-task-scheduler"
DAY_TAGS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _quote_arg(a: str) -> str:
    return f'"{a}"' if (" " in a or not a) else a


def render(spec: ScheduleSpec, logged_off: bool = False) -> str:
    today = date.today().isoformat()
    triggers = []
    for (hh, mm), days in sorted(local_triggers(spec).items()):
        tags = "".join(f"<{DAY_TAGS[d]} />" for d in sorted(days))
        triggers.append(
            "    <CalendarTrigger>\n"
            f"      <StartBoundary>{today}T{hh:02d}:{mm:02d}:00</StartBoundary>\n"
            "      <Enabled>true</Enabled>\n"
            f"      <ScheduleByWeek><DaysOfWeek>{tags}</DaysOfWeek><WeeksInterval>1</WeeksInterval>"
            "</ScheduleByWeek>\n"
            "    </CalendarTrigger>")
    logon = "Password" if logged_off else "InteractiveToken"
    args = " ".join(_quote_arg(a) for a in spec.command[1:])
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>bot-playbypoint: books PlayByPoint sessions at {spec.hour:02d}:{spec.minute:02d} {escape(spec.club_tz)} (club time)</Description>
  </RegistrationInfo>
  <Triggers>
{chr(10).join(triggers)}
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>{logon}</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>false</StartWhenAvailable>
    <WakeToRun>true</WakeToRun>
    <ExecutionTimeLimit>PT1H</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(spec.command[0])}</Command>
      <Arguments>{escape(args)}</Arguments>
      <WorkingDirectory>{escape(str(spec.workdir))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def install(spec: ScheduleSpec, logged_off: bool = False, xml_dir: Path | None = None) -> str:
    xml_dir = xml_dir or spec.log_path.parent
    xml_dir.mkdir(parents=True, exist_ok=True)
    xml_path = xml_dir / f"{spec.name}.task.xml"
    xml_path.write_text(render(spec, logged_off), encoding="utf-16")
    cmd = ["schtasks", "/Create", "/TN", spec.name, "/XML", str(xml_path), "/F"]
    if logged_off:
        user = f"{os.environ.get('USERDOMAIN', '')}\\{getpass.getuser()}".lstrip("\\")
        cmd += ["/RU", user, "/RP"]  # no value -> schtasks prompts the HUMAN for the Windows password
        import subprocess  # interactive: inherit the console so the human can type
        rc = subprocess.call(cmd)
        if rc != 0:
            raise RuntimeError(f"schtasks /Create failed (exit {rc})")
    else:
        r = run(cmd)
        if r.returncode != 0:
            raise RuntimeError(f"schtasks /Create failed: {(r.stderr or r.stdout).strip()}")
    return (f"Installed Windows scheduled task '{spec.name}'. The PC must be on (sleep is OK if "
            "wake timers are allowed) at the booking time.")


def remove(spec: ScheduleSpec) -> str:
    r = run(["schtasks", "/Delete", "/TN", spec.name, "/F"])
    if r.returncode != 0:
        return f"no task '{spec.name}' to remove ({(r.stderr or r.stdout).strip()})"
    return f"Removed Windows scheduled task '{spec.name}'."


def query(spec: ScheduleSpec) -> SchedState:
    r = run(["schtasks", "/Query", "/TN", spec.name, "/FO", "LIST", "/V"])
    if r.returncode != 0:
        return SchedState(NAME, False, "not installed")
    info = {}
    for line in r.stdout.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            info.setdefault(k.strip(), v.strip())
    status = info.get("Status", "?")
    return SchedState(NAME, True, f"task '{spec.name}' status={status}, last result={info.get('Last Result', '?')}",
                      info.get("Next Run Time"))
