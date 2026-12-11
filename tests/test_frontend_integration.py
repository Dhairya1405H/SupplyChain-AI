"""Wrapper running the Node.js frontend integration tests under unittest."""

import subprocess
import unittest

from backend.config import ROOT_DIR


class FrontendIntegrationTests(unittest.TestCase):
    def test_desk_frontend_integration(self) -> None:
        completed = subprocess.run(
            ["node", "--test", str(ROOT_DIR / "tests" / "frontend_desk.test.mjs")],
            capture_output=True,
            text=True,
        )
        if completed.returncode != 0:
            self.fail(
                f"Node.js frontend tests failed (exit {completed.returncode}):\n"
                f"{completed.stdout}\n{completed.stderr}"
            )


if __name__ == "__main__":
    unittest.main()
