import tempfile
import unittest
from pathlib import Path

from power_policy import Decision, Power, decide, observe_mains


class PowerObservationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def device(self, name, kind, online=None, status=None):
        d = self.root / name
        d.mkdir()
        (d / "type").write_text(kind)
        if online is not None:
            (d / "online").write_text(online)
        if status is not None:
            (d / "status").write_text(status)

    def test_not_charging_is_not_ac_loss(self):
        self.device("battery", "Battery", status="Not charging")
        self.device("adapter", "Mains", online="1")
        self.assertEqual(observe_mains(self.root), Power.AC_PRESENT)

    def test_offline_mains(self):
        self.device("adapter", "Mains", online="0")
        self.assertEqual(observe_mains(self.root), Power.AC_ABSENT)

    def test_any_online_mains(self):
        self.device("adapter1", "Mains", online="0")
        self.device("adapter2", "Mains", online="1")
        self.assertEqual(observe_mains(self.root), Power.AC_PRESENT)

    def test_missing_mains_is_unknown(self):
        self.device("battery", "Battery", status="Discharging")
        self.assertEqual(observe_mains(self.root), Power.UNKNOWN)

    def test_incomplete_offline_read_is_unknown(self):
        self.device("adapter1", "Mains", online="0")
        self.device("adapter2", "Mains")
        self.assertEqual(observe_mains(self.root), Power.UNKNOWN)

    def test_invalid_online_is_unknown(self):
        self.device("adapter", "Mains", online="bad")
        self.assertEqual(observe_mains(self.root), Power.UNKNOWN)

    def test_missing_root_is_unknown(self):
        self.assertEqual(observe_mains(self.root / "missing"), Power.UNKNOWN)


class DecisionTests(unittest.TestCase):
    def check(self, power, **overrides):
        args = dict(active=False, draining=False, deadline_elapsed=False,
                    recovery_verified=True, battery_critical=False)
        args.update(overrides)
        return decide(power, **args)

    def test_ac_only_passes_power_gate(self):
        self.assertEqual(self.check(Power.AC_PRESENT),
                         Decision.ALLOW_EXISTING_GATES)

    def test_loss_and_unknown_hold_new_work(self):
        for power in (Power.AC_ABSENT, Power.UNKNOWN):
            self.assertEqual(self.check(power), Decision.HOLD)

    def test_active_job_requests_checkpoint(self):
        self.assertEqual(self.check(Power.AC_ABSENT, active=True),
                         Decision.REQUEST_CHECKPOINT)

    def test_no_repeat_checkpoint_while_draining(self):
        self.assertEqual(self.check(Power.AC_ABSENT, active=True, draining=True),
                         Decision.WAIT_FOR_CHECKPOINT)

    def test_deadline_stops_job(self):
        self.assertEqual(self.check(Power.AC_ABSENT, active=True,
                                    draining=True, deadline_elapsed=True),
                         Decision.STOP_JOB)

    def test_critical_battery_stops_job(self):
        self.assertEqual(self.check(Power.UNKNOWN, active=True,
                                    battery_critical=True),
                         Decision.STOP_JOB)

    def test_ac_flap_does_not_revive_draining_job(self):
        self.assertEqual(self.check(Power.AC_PRESENT, active=True, draining=True),
                         Decision.WAIT_FOR_CHECKPOINT)

    def test_resume_requires_reconciliation(self):
        self.assertEqual(self.check(Power.AC_PRESENT, recovery_verified=False),
                         Decision.HOLD)
        self.assertEqual(self.check(Power.AC_PRESENT, draining=True),
                         Decision.HOLD)

    def test_unknown_observation_rejected(self):
        with self.assertRaises(ValueError):
            self.check("AC_PRESENT")
        with self.assertRaises(ValueError):
            self.check(Power.AC_PRESENT, recovery_verified=1)


if __name__ == "__main__":
    unittest.main()
