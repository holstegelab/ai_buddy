from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from ai_buddy import runner


class RunnerTests(unittest.TestCase):
    def test_combined_memory_and_threads_are_counted(self):
        for usage in (b"VmRSS: 600000 kB", b"Threads: 33"):
            status = Mock()
            status.read_bytes.return_value = usage
            with patch.object(Path, "glob", return_value=[status, status]), \
                    self.assertRaises(SystemExit) as failure:
                runner._check_group()
            self.assertEqual(failure.exception.code, runner.LIMIT_EXIT)

    def test_refuse_truncated_diagnostics_and_leftover_children(self):
        with patch("ai_buddy.runner.subprocess.Popen") as popen:
            child = popen.return_value.__enter__.return_value
            child.returncode = 1
            child.poll.return_value = 1
            with patch.object(Path, "glob", side_effect=[[], [Path("/proc/3")]]), \
                    self.assertRaisesRegex(ValueError, "unfinished subprocess"):
                runner._run(["example"])
            with patch.object(Path, "glob", return_value=[]), \
                    patch("ai_buddy.runner.os.fstat", return_value=Mock(st_size=8193)), \
                    self.assertRaisesRegex(ValueError, "incomplete diagnostic"):
                runner._run(["example"])
