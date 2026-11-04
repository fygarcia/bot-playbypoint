"""Idempotency: detect an existing booking for the target date and skip it.

Two independent sources:
  1. Site data: the booking modal's React props carry `sessions` (id, lesson_date)
     and `lesson_attendances` (the user's bookings, by clinic_lesson_id).
  2. Local state file (state/booked.json) written after a confirmed booking.
"""
from __future__ import annotations

import json
from pathlib import Path


def session_for_date(props: dict, target_iso: str) -> dict | None:
    for s in props.get("sessions") or []:
        if s.get("lesson_date") == target_iso and not s.get("deleted_at"):
            return s
    return None


def already_booked_on_site(props: dict, target_iso: str) -> bool:
    s = session_for_date(props, target_iso)
    if not s:
        return False
    for a in props.get("lesson_attendances") or []:
        if (
            a.get("clinic_lesson_id") == s.get("id")
            and not a.get("deleted_at")
            and not a.get("waitlist")
            and not a.get("admin_cancel")
        ):
            return True
    return False


class LocalState:
    def __init__(self, path: Path):
        self.path = path

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def is_booked(self, program: str, target_iso: str) -> bool:
        return f"{program}:{target_iso}" in self._load()

    def mark_booked(self, program: str, target_iso: str, info: str) -> None:
        d = self._load()
        d[f"{program}:{target_iso}"] = info
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(d, indent=1))
