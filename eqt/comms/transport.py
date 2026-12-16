"""Outbound messages. LocalOutbox writes files; nothing leaves this machine."""
from __future__ import annotations

from typing import Protocol

from eqt.config import state_dir


class Transport(Protocol):
    def send(self, case_id: str, to: str, subject: str, body: str) -> str: ...


class LocalOutbox:
    def send(self, case_id: str, to: str, subject: str, body: str) -> str:
        folder = state_dir() / "outbox"
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{case_id}-{len(list(folder.glob(case_id + '-*.txt'))) + 1:02d}.txt"
        (folder / name).write_text(f"To: {to}\nSubject: {subject}\n\n{body}\n")
        return name

    @staticmethod
    def simulated_record(thread, message, event):
        """Return the local receipt for atomic storage with the conversation."""
        approval = message["approval"]
        if (approval["decision"] != "approved" or message["status"] != "approved"
                or approval["revision"] != message["revision"]):
            raise ValueError("No matching approval")
        return dict(to=thread["merchant"], case_id=thread["case_id"], plan_id=message["plan_id"],
                    subject=message["subject"], body=message["body"], message_id=message["id"],
                    approval=approval, dispatch=event, simulated=True)
