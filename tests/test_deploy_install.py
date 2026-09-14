"""Smoke tests for the self-hosted deployment installer."""

import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "deploy" / "install.sh"


class DeployInstallerTests(unittest.TestCase):
    def test_shell_syntax(self):
        subprocess.run(["bash", "-n", str(INSTALLER)], check=True)

    def test_preconfigured_install_works_without_network_or_sudo(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            fake_bin = temp / "fake-bin"
            install_bin = temp / "install-bin"
            hermes_home = temp / "hermes-home"
            fake_bin.mkdir()
            install_bin.mkdir()

            hermes = fake_bin / "hermes"
            hermes.write_text(textwrap.dedent("""\
                #!/bin/sh
                if [ "$1" = "cron" ] && [ "$2" = "list" ]; then
                  echo "Name: fantasy-daily"
                  echo "Name: fantasy-bids"
                  echo "Schedule: test"
                  echo "Next run: test"
                elif [ "$1" = "gateway" ]; then
                  echo "gateway installed"
                elif [ "$1" = "model" ]; then
                  echo "model wizard must not run" >&2
                  exit 99
                fi
            """), encoding="utf-8")
            hermes.chmod(0o755)

            env = os.environ.copy()
            env.update({
                "PATH": f"{fake_bin}:{env['PATH']}",
                "HERMES_HOME": str(hermes_home),
                "BIN_DIR": str(install_bin),
                "LLM_PROVIDER": "preconfigured",
                "ENABLE_LINGER": "0",
            })
            result = subprocess.run(
                ["bash", str(INSTALLER)],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Keeping the existing Hermes provider", result.stdout)
            self.assertTrue((install_bin / "fantasybot").is_file())
            self.assertTrue((hermes_home / "skills" / "fantasy-manager").is_dir())
            self.assertTrue((hermes_home / "scripts" / "bid-run.sh").is_file())


if __name__ == "__main__":
    unittest.main()
