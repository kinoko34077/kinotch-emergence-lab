"""Read-only Linux power observation and pure job-admission experiment.

This is a workbench candidate, not an installed service or execution authority.
No subprocess, scheduler, AI call, sleep operation or persistent state.
"""
from enum import Enum
from pathlib import Path


class Power(Enum):
    AC_PRESENT = "AC_PRESENT"
    AC_ABSENT = "AC_ABSENT"
    UNKNOWN = "UNKNOWN"


class Decision(Enum):
    ALLOW_EXISTING_GATES = "ALLOW_EXISTING_GATES"
    HOLD = "HOLD"
    REQUEST_CHECKPOINT = "REQUEST_CHECKPOINT"
    WAIT_FOR_CHECKPOINT = "WAIT_FOR_CHECKPOINT"
    STOP_JOB = "STOP_JOB"


def observe_mains(root=Path("/sys/class/power_supply")):
    """Read Mains supplies; absence of a usable reading is UNKNOWN.

    AC_ABSENT means all observed Mains inputs are offline, not a proof of
    battery health. Hosts with other input types need a verified OS adapter.
    """
    try:
        devices = tuple(root.iterdir())
    except OSError:
        return Power.UNKNOWN
    readings = []
    incomplete = False
    for device in devices:
        try:
            kind = (device / "type").read_text().strip()
            if not kind:
                incomplete = True
            if kind != "Mains":
                continue
            online = (device / "online").read_text().strip()
            if online not in ("0", "1"):
                incomplete = True
                continue
            readings.append(online)
        except (OSError, UnicodeError):
            incomplete = True
    if "1" in readings:
        return Power.AC_PRESENT
    if readings and not incomplete:
        return Power.AC_ABSENT
    return Power.UNKNOWN


def decide(power, *, active, draining, deadline_elapsed,
           recovery_verified, battery_critical):
    """Decision for a power-sensitive job only.

    The existing supervisor owns the draining latch, checkpoint deadline,
    job identity, result state and authority checks. It must latch draining
    when requesting a checkpoint and retain it until the old job terminates
    and reconciliation is complete. STOP_JOB addresses that job only.
    Passing the power gate never grants execution/Claim authority.
    """
    if not isinstance(power, Power):
        raise ValueError("unverified power state")
    if any(type(x) is not bool for x in
           (active, draining, deadline_elapsed, recovery_verified,
            battery_critical)):
        raise ValueError("invalid observation")
    permitted = (power is Power.AC_PRESENT and recovery_verified
                 and not draining and not battery_critical)
    if not active:
        return Decision.ALLOW_EXISTING_GATES if permitted else Decision.HOLD
    if permitted:
        return Decision.ALLOW_EXISTING_GATES
    if deadline_elapsed or battery_critical:
        return Decision.STOP_JOB
    return (Decision.WAIT_FOR_CHECKPOINT if draining
            else Decision.REQUEST_CHECKPOINT)
