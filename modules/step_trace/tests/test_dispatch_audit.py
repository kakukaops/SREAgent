"""Local tests of audit behavior and the proposed dispatch contract, no device."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import local

from modules.step_trace.lab.dispatch_audit import CHECKS, audit


def test_missing_and_reordered_anchors(tmp_path):
    assert all(v["status"] == "unavailable" for v in audit(tmp_path).values())
    name, *anchors = CHECKS["launch"]
    src = tmp_path / name
    src.parent.mkdir(parents=True)
    src.write_text("\n".join(anchors))
    assert audit(tmp_path)["launch"]["lines"] == list(range(1, len(anchors)+1))
    src.write_text("\n".join(reversed(anchors)))
    assert audit(tmp_path)["launch"]["status"] == "review_required"


@dataclass(frozen=True)
class Handle:
    ticket: int


def test_thread_context_and_reversed_consumption():
    context = local()

    def dispatch(handle):
        # The submitter thread's context is not visible to the worker.
        previous = getattr(context, "ticket", None)
        try:
            context.ticket = handle.ticket
            return previous, context.ticket
        finally:
            context.ticket = previous

    with ThreadPoolExecutor(max_workers=1) as worker:
        context.ticket = 101
        first = Handle(context.ticket)
        context.ticket = 102
        second = Handle(context.ticket)
        assert worker.submit(dispatch, second).result() == (None, 102)
        assert worker.submit(dispatch, first).result() == (None, 101)
        assert worker.submit(lambda: context.ticket).result() is None
        assert context.ticket == 102
