import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from power_wait import wait_power_sensitive


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux-only candidate")
class PowerWaitTests(unittest.TestCase):
    def run_child(self, code, *, power=lambda: True, timeout=3, max_bytes=262144):
        p = subprocess.Popen([sys.executable, "-c", code],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, start_new_session=True)
        try:
            r = wait_power_sensitive(p, power_ok=power, timeout=timeout,
                                     grace=0.15, interval=0.02, max_bytes=max_bytes)
            self.assertIsNotNone(p.returncode)
            return r, p.returncode
        finally:
            if p.returncode is None:
                os.killpg(p.pid, 9)
                p.wait(timeout=2)
            for f in (p.stdout, p.stderr):
                f.close()

    def test_success(self):
        r, rc = self.run_child("print('result')")
        self.assertEqual((r, rc), (("COMPLETE", "result\n", ""), 0))

    def test_nonzero_is_transport_only(self):
        r, rc = self.run_child("raise SystemExit(3)")
        self.assertEqual(r[0], "COMPLETE")
        self.assertEqual(rc, 3)

    def test_power_loss_discards_partial_output(self):
        t = time.monotonic()
        r, rc = self.run_child("import time; print('partial',flush=True); time.sleep(20)",
                               power=lambda: time.monotonic()-t < 0.12)
        self.assertEqual(r, ("POWER_INTERRUPTED", "", ""))
        self.assertNotEqual(rc, 0)
        self.assertLess(time.monotonic()-t, 2)

    def test_unknown_and_exception(self):
        def bad():
            raise OSError("fixture")
        for observer in (lambda: 1, lambda: None, bad):
            r, _ = self.run_child("import time; time.sleep(10)", power=observer)
            self.assertEqual(r, ("POWER_INTERRUPTED", "", ""))

    def test_timeout(self):
        r, _ = self.run_child("import time; time.sleep(10)", timeout=0.2)
        self.assertEqual(r, ("TIMEOUT", "", ""))

    def test_output_bound(self):
        r, _ = self.run_child("print('x'*100000)", max_bytes=1024)
        self.assertEqual(r, ("OUTPUT_LIMIT", "", ""))

    def test_power_returns_during_shutdown_does_not_resume(self):
        t = time.monotonic()
        def power():
            elapsed = time.monotonic()-t
            return elapsed < 0.10 or elapsed > 0.18
        r, _ = self.run_child("import time; time.sleep(10)", power=power)
        self.assertEqual(r, ("POWER_INTERRUPTED", "", ""))

    def test_parent_exits_while_grandchild_holds_pipe(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            grand = ("import time; from pathlib import Path; "
                     "Path("+repr(str(p/"ready"))+").write_text('ready'); "
                     "time.sleep(1.2); Path("+repr(str(p/"survived"))+").touch()")
            parent = ("import subprocess,sys; "
                      "subprocess.Popen([sys.executable,'-c',"+repr(grand)+"])")
            r, _ = self.run_child(parent, timeout=0.5)
            self.assertTrue((p/"ready").exists())
            self.assertEqual(r, ("TIMEOUT", "", ""))
            time.sleep(0.8)
            self.assertFalse((p/"survived").exists())

    def test_grandchild_closes_pipes_before_parent_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            grand = ("import time; from pathlib import Path; "
                     "Path("+repr(str(p/"ready"))+").touch(); "
                     "time.sleep(1.0); Path("+repr(str(p/"survived"))+").touch()")
            parent = ("import subprocess,sys,time; from pathlib import Path; "
                      "subprocess.Popen([sys.executable,'-c',"+repr(grand)+"],"
                      "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); "
                      "deadline=time.monotonic()+2; "
                      "\nwhile not Path("+repr(str(p/"ready"))+").exists():"
                      "\n if time.monotonic()>deadline: raise SystemExit(2)"
                      "\n time.sleep(.01)")
            r, rc = self.run_child(parent)
            self.assertEqual((r[0],rc), ("COMPLETE",0))
            self.assertTrue((p/"ready").exists())
            time.sleep(1.1)
            self.assertFalse((p/"survived").exists())


if __name__ == "__main__":
    unittest.main()
