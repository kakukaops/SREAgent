"""Two CPU training workers with a real process barrier at every Step."""
import datetime as dt
import json
import multiprocessing as mp
import os
import time


def utc(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat()


def train(rank, barrier, healthy):
    weight = 0.0
    for step in range(1, 91):
        step_start = time.perf_counter()
        events = []
        for phase in ("data_load", "compute", "collective"):
            start = time.time()
            timer = time.perf_counter()
            cpu = time.process_time()
            if phase == "data_load":
                time.sleep(1.05 if not healthy and rank == 1 and 21 <= step <= 60 else 0.22)
            elif phase == "compute":
                # One scalar SGD update on this worker's deterministic batch.
                gradient = sum((weight * x - x) * x for x in (0.1, 0.3, 0.7)) / 3
                weight -= 0.1 * gradient
            else:
                barrier.wait(timeout=10)
            events.append({"phase": phase, "phase_start": utc(start), "@timestamp": utc(time.time()),
                           "duration_seconds": time.perf_counter() - timer,
                           "process_cpu_seconds": time.process_time() - cpu})
        duration = time.perf_counter() - step_start
        for event in events:
            line = json.dumps(dict(event, rank=rank, rank_role="worker", step_id=step,
                                   step_duration_seconds=duration))
            os.write(1, (line + "\n").encode())


def main():
    ctx = mp.get_context("fork")
    barrier = ctx.Barrier(2)
    workers = [ctx.Process(target=train, args=(rank, barrier, os.environ.get("HEALTHY") == "1"))
               for rank in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    raise SystemExit(0 if all(worker.exitcode == 0 for worker in workers) else 1)


if __name__ == "__main__":
    main()
