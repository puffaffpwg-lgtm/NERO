"""Payload-free observations of discord.py's existing DAVE negotiation.

This does not initiate, modify or retry a DAVE session. Counters belong to
one voice client and are discarded when it disconnects.
"""
from collections import Counter
import logging

from discord.ext.voice_recv import VoiceRecvClient
from discord.ext.voice_recv.gateway import hook as receive_hook
from discord.voice_state import VoiceConnectionState

log = logging.getLogger("nero.discord.dave")

TEXT_EVENTS = {
    2: "gateway_ready", 4: "session_description", 9: "resumed",
    21: "prepare_transition", 22: "execute_transition", 24: "prepare_epoch",
}
BINARY_EVENTS = {
    25: "external_sender", 27: "proposals", 29: "commit",
    30: "welcome",
}


class DiagnosticConnectionState(VoiceConnectionState):
    def _log_snapshot(self, event):
        session = self.dave_session
        status = str(session.status).split(".")[-1] if session else "absent"
        log.info(
            "DAVE_HANDSHAKE event=%s protocol=%d session=%s ready=%s can_encrypt=%s "
            "participants=%d pending=%d",
            event,
            self.dave_protocol_version,
            status,
            bool(session and session.ready),
            bool(self.can_encrypt),
            len(session.get_user_ids()) if session and session.ready else 0,
            len(self.dave_pending_transitions),
        )

    async def _execute_transition(self, transition_id):
        # discord.py 2.7.1 updates its own pending-transition map but does
        # not forward the transition to davey. davey therefore remains
        # inactive/ready=False even after Discord has accepted TRANSITION_READY.
        session = self.dave_session
        if session is not None and transition_id in self.dave_pending_transitions:
            try:
                session.execute_transition(transition_id)
                self.voice_client.dave_events["session_execute_transition"] += 1
                self._log_snapshot("session_execute_transition")
            except Exception:
                self.voice_client.dave_events["session_execute_error"] += 1
                raise
        await super()._execute_transition(transition_id)

    async def _connect_websocket(self, resume):
        ws = await super()._connect_websocket(resume)
        # discord.py does not invoke its text hook for binary MLS messages.
        # Observe the result of its normal handler, without reading payloads.
        original = ws.received_binary_message
        original_text = ws.received_message

        async def observe_text(message):
            if message.get("op") == 21:
                data = message.get("d") or {}
                session = self.dave_session
                if session is not None:
                    try:
                        session.prepare_transition(
                            int(data.get("transition_id", 0)),
                            int(data.get("protocol_version", self.dave_protocol_version)),
                        )
                        self.voice_client.dave_events["session_prepare_transition"] += 1
                        self._log_snapshot("session_prepare_transition")
                    except Exception:
                        self.voice_client.dave_events["session_prepare_error"] += 1
                        raise
            return await original_text(message)

        ws.received_message = observe_text

        async def observe_binary(message):
            event = BINARY_EVENTS.get(message[2]) if len(message) > 2 else None
            transition_id = int.from_bytes(message[3:5], "big") if event in {"welcome", "commit"} and len(message) >= 5 else None
            try:
                result = await original(message)
                if event in {"welcome", "commit"} and transition_id is not None:
                    session = self.dave_session
                    if session is not None:
                        try:
                            session.prepare_transition(transition_id, self.dave_protocol_version)
                            self.voice_client.dave_events["session_prepare_transition"] += 1
                            self._log_snapshot(f"{event}_prepare_transition")
                            if transition_id == 0:
                                session.execute_transition(0)
                                self.voice_client.dave_events["session_execute_transition"] += 1
                                self._log_snapshot(f"{event}_execute_transition")
                        except Exception:
                            # A commit can be ignored by davey when there is
                            # no queued proposal. Do not turn that into a
                            # receive shutdown; the normal discord.py handler
                            # has already processed the frame.
                            self.voice_client.dave_events["session_prepare_error"] += 1
                            self._log_snapshot(f"{event}_prepare_error")
                return result
            except Exception:
                if event:
                    self.voice_client.dave_events[f"{event}_error"] += 1
                raise
            finally:
                if event:
                    self.voice_client.dave_events[event] += 1
                    self._log_snapshot(event)

        ws.received_binary_message = observe_binary
        return ws


async def diagnostic_hook(ws, message):
    try:
        return await receive_hook(ws, message)
    finally:
        event = TEXT_EVENTS.get(message.get("op"))
        if event:
            ws._connection.voice_client.dave_events[event] += 1
            ws._connection._log_snapshot(event)


class DiagnosticVoiceRecvClient(VoiceRecvClient):
    def __init__(self, client, channel):
        super().__init__(client, channel)
        self.dave_events = Counter()

    def create_connection_state(self):
        return DiagnosticConnectionState(self, hook=diagnostic_hook)


def session_snapshot(voice):
    connection = voice._connection
    session = connection.dave_session
    ready = bool(session and session.ready)
    return {
        "session_exists": session is not None,
        "ready": ready,
        "can_encrypt": bool(connection.can_encrypt),
        "protocol": connection.dave_protocol_version,
        "status": str(session.status).split(".")[-1] if session else "absent",
        "participants": len(session.get_user_ids()) if ready else 0,
        "pending_transitions": len(connection.dave_pending_transitions),
    }
