"""Reusable in-process session for PairGate; no model transport or new record format.

Old Run remains the independent cold replay oracle. The same durable log can be
opened by either implementation, including a run with an outstanding ticket.
"""
from __future__ import annotations

from contextlib import contextmanager

from .base import Fault, check, fingerprint
from .pairgate import Run
from .provider import SYSTEM


class LiveRun(Run):
    """Single-writer session; after conflict/I/O ambiguity open a new snapshot.

    Exclusive event creation provides the write lease. In-process state is
    usable only after that write and its bookkeeping both complete. Object
    abandonment does not abandon a reserved provider ticket.
    """

    def __init__(self,folder):
        super().__init__(folder)
        self._live_ok=True

    def _usable(self):
        check(self._live_ok,"uncertain session; reopen the durable run before continuing")

    @contextmanager
    def _mutation(self):
        # Protect callers from using a partially applied fail-closed snapshot.
        # Invalid input detected before this stage leaves it usable.
        self._live_ok=False
        try:
            yield
        except BaseException:
            raise
        else:
            self._live_ok=True

    def _persist(self,kind,data):
        head=self._append(kind,data)
        self.serial+=1
        self.previous=head
        self._wrote=False
        return head

    def reserve(self):
        self._usable()
        check(self.pending is None,"one ticket is already pending; do not reissue")
        check(self.index<len(self.slots),"run exhausted")
        with self._mutation():
            try:
                packet,ticket=self._run_request()
            except Fault as ex:
                if str(ex)!="mandatory envelope exceeds registered capacity":
                    raise
                self._persist("envelope-fault",self.slots[self.index])
                self._finish_lane("envelope-fault","mandatory envelope exceeds registered capacity")
                return None
            self._persist("reserve",ticket)
            # Return a detached copy of mutable metadata. A caller can edit
            # the serialized response; it cannot edit the live reservation.
            from copy import deepcopy
            self.pending=ticket
            self.reservations+=1
            return dict(ticket=deepcopy(ticket),prompt=packet.prompt,schema=packet.schema,system=SYSTEM)

    def accept(self,receipt):
        self._usable()
        call,spent=self._check_receipt(receipt)
        with self._mutation():
            row=self._get().accept(call)
            head=self._persist("accept",dict(receipt=receipt,step_sha256=fingerprint(row)))
            self.threads.add(call["thread_sha256"])
            self.settled_tokens+=spent
            self.pending=None
            if self.host.finished:
                self._finish_lane("completed" if self.host.job.done else "turn-limit")
            return head

    def abandon(self,ticket,reason):
        self._usable()
        p=self.pending
        check(p is not None and ticket==p["id"],"wrong outstanding ticket")
        check(reason in ("provider-unconfirmed","meter-invalid"),"unknown stop reason")
        with self._mutation():
            head=self._persist("abandon",dict(ticket=ticket,reason=reason))
            hold=p["max_input_tokens"]+p["max_output_tokens"]
            self.settled_tokens+=hold
            self.unobserved_tokens+=hold
            self._finish_lane("unobserved",reason)
            return head

    def report(self):
        self._usable()
        # Match the read-only Run inspection semantics without exposing a
        # mutable alias to the pending reservation or previous outcomes.
        from copy import deepcopy
        return deepcopy(super().report())
