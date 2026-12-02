"""Bounded Linux wait for a trusted, finite, read-only child.
Workbench candidate, not a scheduler, job launcher or execution authority.
Caller owns a fresh Popen(start_new_session=True, stdout=PIPE, stderr=PIPE,
stdin=DEVNULL), and must not poll/wait/reap it concurrently.
Does not supervise descendants that escape the process group. Production
isolation/containment remains the responsibility of the existing host.
"""
import math
import os
import selectors
import signal
import subprocess
import time


def _power_ok(observe):
    try:
        return observe() is True
    except Exception:
        return False


def _signal_group(proc, sig):
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        pass


def _stop(proc, grace):
    # Retain the unreaped leader until after group signals; avoid signalling
    # a recycled group ID after wait()/poll() has reaped it.
    _signal_group(proc, signal.SIGTERM)
    try:
        time.sleep(grace)
    finally:
        _signal_group(proc, signal.SIGKILL)
        proc.wait(timeout=grace)


def wait_power_sensitive(proc, *, power_ok, timeout, grace, interval,
                         max_bytes=262144):
    """Return (status, stdout, stderr); non-COMPLETE discards output.
    COMPLETE means transport ended, NOT that the child result succeeded.
    Existing caller must validate exit code and result contract.
    No checkpoint protocol is claimed for a read-only CLI.
    """
    if proc.returncode is not None:
        raise ValueError("caller already reaped child")
    stopped = False
    sel = None
    try:
        if (any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0
                for x in (timeout, grace, interval))
                or type(max_bytes) is not int or max_bytes <= 0):
            raise ValueError("invalid bounds")
        deadline = time.monotonic() + timeout
        buffers = {"out": bytearray(), "err": bytearray()}
        sel = selectors.DefaultSelector()
        sel.register(proc.stdout, selectors.EVENT_READ, "out")
        sel.register(proc.stderr, selectors.EVENT_READ, "err")
        total = 0
        status = None
        while status is None:
            if not _power_ok(power_ok):
                status = "POWER_INTERRUPTED"
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                status = "TIMEOUT"
                break
            if sel.get_map():
                for key, _ in sel.select(min(interval, remaining)):
                    data = os.read(key.fd, min(65536, max_bytes - total + 1))
                    if not data:
                        sel.unregister(key.fileobj)
                        continue
                    total += len(data)
                    if total > max_bytes:
                        status = "OUTPUT_LIMIT"
                        break
                    buffers[key.data].extend(data)
                continue
            # Observe exit without reaping: group identity stays reserved.
            if os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                status = "COMPLETE" if _power_ok(power_ok) else "POWER_INTERRUPTED"
                break
            time.sleep(min(interval, remaining))
        if status != "COMPLETE":
            stopped = True
            _stop(proc, grace)
            return status, "", ""
        # A finite read-only job must not leave ordinary group descendants
        # alive after it exits, including ones that already closed pipes.
        _signal_group(proc, signal.SIGKILL)
        proc.wait(timeout=grace)
        if not _power_ok(power_ok):
            return "POWER_INTERRUPTED", "", ""
        return (status, buffers["out"].decode("utf-8"),
                buffers["err"].decode("utf-8"))
    except BaseException:
        if not stopped and proc.returncode is None:
            # Invalid input still needs a bounded cleanup.
            cleanup_grace = grace if (type(grace) in (int, float)
                                      and math.isfinite(grace) and grace > 0) else 1.0
            _stop(proc, cleanup_grace)
        raise
    finally:
        if sel is not None:
            sel.close()
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()
