"""Student profile task. Only the ticket holder can reserve work and publish a result."""
from __future__ import annotations

import os
import re
from threading import Condition, Event
from time import sleep

import anchor_reader
import engine
import sol_evidence
import sol_publication
import sol_student
import vision
from portfolio_review import check


def _cost_microdollars(model, usage):
    """Uncached Standard US price per receipt. Round up once, in integer arithmetic."""
    check(isinstance(usage, dict))
    inputs, outputs = usage.get("input_tokens"), usage.get("output_tokens")
    cached = usage.get("cached_input_tokens", 0)
    check(type(inputs) is int and 0 < inputs <= 1_050_000 and
          type(cached) is int and 0 <= cached <= inputs)
    # Thousandths of one microdollar per token, including the US 1.1 multiplier.
    if model == anchor_reader.SOL:
        input_price, output_price, limit = 2_200, 11_000, 32_000
    else:
        check(model == anchor_reader.LUNA)
        input_price, output_price, limit = 110, 550, 8_192
    check(type(outputs) is int and 0 < outputs <= limit)
    if inputs > 272_000:
        input_price *= 2
        output_price = output_price * 3 // 2
    charge = (inputs * input_price + outputs * output_price + 999) // 1_000
    check(charge > 0)
    return charge


def _luna_workers():
    value = os.getenv("WRITTEN_STUDENT_LUNA_WORKERS", "1")
    check(value == "1" or (value == "4" and
          os.getenv("WRITTEN_PROFILE_STUDENT_SCHEMA") == "student_private"),
          "Invalid student Luna window")
    return int(value)


def configuration():
    _luna_workers()
    sol_student._format()
    env = os.environ
    key = env.get("WRITTEN_PROFILE_OPENAI_API_KEY", "")
    check(env.get("WRITTEN_STUDENT_SOL") == "breadth-v1" and
          env.get("WRITTEN_PROFILE_MODE") == sol_student.SOL_PIPELINE and
          re.fullmatch(r"[A-Za-z0-9_-]+", env.get("WRITTEN_PROFILE_OPENAI_PROJECT",""))
          and re.fullmatch(r"[!-~]+", key) and not key.startswith("sk-admin-")
          and "OPENAI_ADMIN_KEY" not in env
          and not env.get("WRITTEN_PROFILE_REPLAY"), "Invalid student binding")


class Session:
    def __init__(self, store, ticket, data, guard, *, active):
        sol_student.validate(data)
        self.store, self.ticket, self.data, self.guard = store, ticket, data, guard
        # Local graph traversal rechecks cancellation at every simulated edge.
        # The lease heartbeat, actual reads, sends and commits use the database.
        self.active = active
        self.spent = data["sol_spent"]
        check(type(self.spent) is int and 0 <= self.spent <= engine.CAP)
        self.used = False
        self.units = 0
        self.images = {}
        self.usage = {"input_tokens":0,"output_tokens":0,"calls":0}
        self.settle = os.getenv("WRITTEN_PROFILE_STUDENT_SCHEMA") == "student_private"
        self.pending_luna = {}
        self.luna_lock = Condition()
        self.luna_failed = Event()
        self.luna_slots = _luna_workers()
        self.parallel = (vision.Parallel(self.luna_slots, self._luna_active, self._abort_luna)
                         if self.luna_slots > 1 else None)
        self.previewed = False

    def count(self, usage):
        for key in ("input_tokens","output_tokens"):
            check(type(usage[key]) is int and usage[key] >= 0)
            self.usage[key] += usage[key]
        self.usage["calls"] += 1

    def _luna_active(self):
        return not self.luna_failed.is_set() and self.active()

    def _abort_luna(self):
        self.luna_failed.set()
        with self.luna_lock:
            self.luna_lock.notify_all()

    def _reserve_parallel(self, binding):
        # Called under luna_lock. Serialize the numbered holds, never the HTTP
        # requests. Only a definite refusal for transient headroom can wait.
        while True:
            check(self._luna_active() and not self.used and binding not in self.images)
            if len(self.pending_luna) >= self.luna_slots:
                self.luna_lock.wait(timeout=0.2)
                continue
            ordinal = len(self.images) + 1
            granted = self.store.guard(self.ticket, f"luna_send:{ordinal}", None)
            if granted is True:
                return ordinal
            # No request or reservation was made. Shrink the window for the
            # rest of this ticket, and wait for a receipt to free a slot.
            check(granted is False and self.pending_luna)
            self.luna_slots = len(self.pending_luna)

    def reserve(self, owner, binding, *, model, image_count, max_output_tokens, body_bytes):
        with self.luna_lock:
            check(not self.used and self.data.get("kind") != "source" and owner == self.data["owner"]
                  and model == anchor_reader.LUNA and 0 < image_count <= 25 and body_bytes > 0
                  and max_output_tokens > 0 and binding not in self.images and self._luna_active())
            if self.settle:
                check(type(max_output_tokens) is int and max_output_tokens <= 8_192)
            if self.parallel is None:
                check(not self.settle or (not self.pending_luna and all(self.images.values())))
                check(self.guard("send") is True)
                ordinal = len(self.images) + 1
            else:
                check(len(self.pending_luna) < self.parallel.workers)
                try:
                    ordinal = self._reserve_parallel(binding)
                except BaseException:
                    self._abort_luna()
                    raise
            self.images[binding] = None
            if self.settle:
                self.pending_luna[binding] = (ordinal, max_output_tokens)
            return True

    def record(self, owner, binding, receipt, usage):
        with self.luna_lock:
            check(owner == self.data["owner"] and binding in self.images and self.images[binding] is None)
            try:
                if self.settle:
                    # Bind settlement to the original reservation, not completion
                    # order. Consume the handle even on a lost acknowledgement.
                    check(binding in self.pending_luna)
                    ordinal, limit = self.pending_luna.pop(binding)
                    check(self.guard() and isinstance(receipt, dict) and receipt)
                    charge = _cost_microdollars(anchor_reader.LUNA, usage)
                    check(usage["output_tokens"] <= limit)
                    check(self.guard(f"luna_cost:{ordinal}", charge) is True)
                else:
                    check(self.guard())
                self.count(usage)
                self.images[binding] = receipt
                return True
            except BaseException:
                self.luna_failed.set()
                raise
            finally:
                self.luna_lock.notify_all()

    def read(self, prompt, schema, *, stream_piece=None):
        check(not self.used and not self.luna_failed.is_set() and not self.pending_luna
              and all(self.images.values()) and prompt.startswith(engine.BREADTH_PREFIX)
              and self.guard() is True)
        self.used = True
        # Count locally. No second provider request, including under budget pressure.
        hold = engine.reservation(prompt,schema,self.spent / engine.UNITS,32000,self.guard,
                                  streaming=stream_piece is not None,source=self.data.get("source","combined"))
        limit = hold["output_cap"]
        if self.settle:
            check(type(limit) is int and 0 < limit <= 32_000)
        reserved = hold["input_bound"] * engine.INPUT_RATE + limit * engine.OUTPUT_RATE
        sent = False
        def reserve(**request):
            nonlocal sent
            check(not sent and self.active() and request == dict(model=anchor_reader.SOL, image_count=0,
                  body_bytes=hold["body_bytes"],max_output_tokens=limit))
            sent = True
            return self.store.sol_reserve(self.ticket, reserved) is True
        reply, usage = anchor_reader.call(prompt,schema,model=anchor_reader.SOL,transport="api",
                                         reserve=reserve,max_output_tokens=limit,timeout=400,
                                         stream_piece=stream_piece)
        check(sent and usage["input_tokens"] <= hold["input_bound"] and usage["output_tokens"] <= limit)
        charge = _cost_microdollars(anchor_reader.SOL, usage) if self.settle else None
        units = engine.INPUT_RATE * usage["input_tokens"] + engine.OUTPUT_RATE * usage["output_tokens"]
        check(self.guard() is True and 0 < units <= reserved)
        if self.settle:
            check(self.guard(f"sol_cost:{self.usage['calls'] + 1}", charge) is True)
        self.count(usage)
        self.units = units
        return reply

    def preview(self, deck, keys):
        """Publish a validated graph under the current paid lease, exactly once."""
        check(self.settle and self.used and not self.previewed and self.active() and self.guard())
        self.previewed = True
        proposal = dict(deck=deck, keys=keys)
        if self.data.get("kind") == "source":
            check(self.store.sol_preview(self.ticket, proposal) is True)
        elif deck["root"]:
            check(self.store.sol_joint(self.ticket, proposal) == {"state": "waiting"})

    def answer(self, deck, keys):
        # A live, renewable lease is the only authority to finish. Never
        # assume a swipe duration or silently turn a missing vote into a Yes.
        pending = None if self.previewed else dict(deck=deck,keys=keys)
        while self.guard():
            result = self.store.sol_joint(self.ticket, pending)
            if result["state"] == "complete":
                return result["path"]
            check(result["state"] == "waiting")
            pending = None
            sleep(1)
        raise PermissionError

    def generate(self, storage=None):
        publish = self.preview if self.settle else None
        if self.data.get("kind") == "source":
            stage = sol_evidence.source_stage(self.data,self.guard)
            result = sol_student.source(self.data,stage,self.read,self.active,publish=publish)
        else:
            check(self.guard("phase",2))
            stages, meta = sol_evidence.full_stages(self.data,storage,self.guard,
                                                    reserve=self.reserve,record=self.record,parallel=self.parallel)
            check(self._luna_active() and not self.pending_luna and all(self.images.values()))
            check(self.guard("phase",3))
            reviews = sol_student.joint(self.data,stages,self.read,self.active,self.answer,publish=publish)
            check(self.guard("phase",4))
            result = sol_publication.publish(self.data,meta,reviews,
                                             directory=self.store.directory(self.ticket))
        check(self.guard() is True)
        return dict(result,sol_units=self.units)
