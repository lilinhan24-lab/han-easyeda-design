"""Include the offline recording-view mocks in the normal unittest discovery run."""
from pathlib import Path
import shutil
import subprocess
import unittest


class RecordingView(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is required for editor mocks")
    def test_cli_recording_view(self):
        test = Path(__file__).with_suffix(".js")
        process = subprocess.run([shutil.which("node"), str(test)], cwd=test.parents[1],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        self.assertEqual(process.returncode, 0, process.stdout.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main()
