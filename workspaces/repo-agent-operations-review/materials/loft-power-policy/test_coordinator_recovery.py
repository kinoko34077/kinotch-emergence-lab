"""Offline integration proof: existing Coordinator, no real claims or GitHub calls."""
import json
import unittest
from datetime import datetime, timedelta, timezone

from execution_coordinator import engine, snapshot
from execution_coordinator.model import CoordinatorState, ExecutionState, Role, WaitReason
from power_policy import Power, Decision, decide


class CoordinatorRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.t = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.state = CoordinatorState.empty()

    def gate(self, power, **changes):
        args = dict(active=False, draining=False, deadline_elapsed=False,
                    recovery_verified=True, battery_critical=False)
        args.update(changes)
        return decide(power, **args)

    def claim(self, state, worker, key, now):
        return engine.claim(state, task="fixture-owner/fixture-repo#1",
                            role=Role.IMPLEMENTER, worker_id=worker,
                            conflict_keys=("fixture-repo",), now=now,
                            idempotency_key=key, lease_minutes=5)

    def started(self):
        r = self.claim(self.state, "fixture-worker-a", "claim-a", self.t)
        return engine.acknowledge(r.state, claim_id=r.claim_id,
                                  generation=r.generation, now=self.t,
                                  idempotency_key="ack-a")

    def waiting(self, r):
        # In the actual supervisor this follows verified local job termination
        # and durable checkpoint, not merely an AC signal.
        return engine.wait(r.state, claim_id=r.claim_id, generation=r.generation,
                           now=self.t + timedelta(seconds=10),
                           reason=WaitReason.EXTERNAL, evidence_ref="fixture:checkpoint",
                           idempotency_key="wait-a")

    def restored(self, r):
        return snapshot.state_from_data(json.loads(json.dumps(snapshot.state_to_data(r.state))))

    def test_no_new_claim_on_loss_or_unknown(self):
        for power in (Power.AC_ABSENT, Power.UNKNOWN):
            self.assertIs(self.gate(power), Decision.HOLD)
        self.assertFalse(self.state.claims)

    def test_wait_keeps_original_lease_and_conflict(self):
        r = self.started()
        w = self.waiting(r)
        state = self.restored(w)
        old = r.state.claims[r.claim_id]
        parked = state.claims[r.claim_id]
        self.assertIs(parked.state, ExecutionState.WAITING)
        self.assertIs(parked.wait_reason, WaitReason.EXTERNAL)
        self.assertEqual(parked.lease_until, old.lease_until)
        with self.assertRaises(engine.ClaimConflict):
            self.claim(state, "fixture-worker-b", "claim-b", self.t + timedelta(seconds=20))

    def test_wait_replay_preserves_state(self):
        r = self.started()
        w = self.waiting(r)
        replay = engine.wait(self.restored(w), claim_id=r.claim_id, generation=r.generation,
                             now=self.t + timedelta(seconds=20), reason=WaitReason.EXTERNAL,
                             evidence_ref="fixture:checkpoint", idempotency_key="wait-a")
        self.assertTrue(replay.replayed)
        self.assertEqual(snapshot.state_to_data(replay.state), snapshot.state_to_data(w.state))

    def test_recovery_must_be_verified_before_resume(self):
        r = self.waiting(self.started())
        self.assertIs(self.gate(Power.AC_PRESENT, draining=True), Decision.HOLD)
        self.assertIs(self.gate(Power.AC_PRESENT, recovery_verified=False), Decision.HOLD)
        # This is a synthetic verified recovery, not a real authorization.
        self.assertIs(self.gate(Power.AC_PRESENT), Decision.ALLOW_EXISTING_GATES)
        resume = engine.resume(self.restored(r), claim_id=r.claim_id, generation=r.generation,
                               now=self.t + timedelta(seconds=30), idempotency_key="resume-a")
        self.assertIs(resume.state.claims[r.claim_id].state, ExecutionState.RUNNING)

    def test_expired_lease_rejects_resume(self):
        r = self.waiting(self.started())
        with self.assertRaises(engine.LeaseExpired):
            engine.resume(self.restored(r), claim_id=r.claim_id, generation=r.generation,
                          now=self.t + timedelta(minutes=5), idempotency_key="resume-expired")

    def test_expiry_new_generation_fences_old_claim(self):
        r = self.waiting(self.started())
        now = self.t + timedelta(minutes=6)
        expired = engine.expire(self.restored(r), now=now, idempotency_key="expire-a")
        other = self.claim(expired.state, "fixture-worker-b", "claim-b", now)
        self.assertGreater(other.generation, r.generation)
        with self.assertRaises(engine.StaleGeneration):
            engine.resume(other.state, claim_id=r.claim_id, generation=r.generation,
                          now=now, idempotency_key="resume-stale")
        self.assertNotIn(r.claim_id, other.state.claims)

    def test_historical_resume_replay_is_not_live_authority(self):
        r = self.waiting(self.started())
        resumed = engine.resume(self.restored(r), claim_id=r.claim_id, generation=r.generation,
                                now=self.t + timedelta(seconds=30), idempotency_key="resume-a")
        now = self.t + timedelta(minutes=6)
        expired = engine.expire(resumed.state, now=now, idempotency_key="expire-a")
        other = self.claim(expired.state, "fixture-worker-b", "claim-b", now)
        replay = engine.resume(other.state, claim_id=r.claim_id, generation=r.generation,
                               now=now, idempotency_key="resume-a")
        self.assertTrue(replay.replayed)
        self.assertNotIn(r.claim_id, replay.state.claims)
        self.assertIn(other.claim_id, replay.state.claims)


if __name__ == "__main__":
    unittest.main()
