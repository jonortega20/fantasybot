"""Smoke tests for the self-hosted deployment installer."""

import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "deploy" / "install.sh"

# The installer only supports Linux and macOS. On Windows `bash` is usually WSL's
# launcher (or Git Bash, which the installer rejects), so these tests cannot run there.
POSIX_BASH = platform.system() in ("Linux", "Darwin") and shutil.which("bash")


@unittest.skipUnless(POSIX_BASH, "installer runs only on Linux/macOS with bash")
class DeployInstallerTests(unittest.TestCase):
    def test_shell_syntax(self):
        subprocess.run(["bash", "-n", str(INSTALLER)], check=True)

    def _run(self, **overrides):
        """Run the installer against a fake `hermes` that logs every call."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        temp = Path(tmp.name)
        fake_bin = temp / "fake-bin"
        install_bin = temp / "install-bin"
        hermes_home = temp / "hermes-home"
        calls = temp / "hermes-calls.log"
        fake_bin.mkdir()
        install_bin.mkdir()

        hermes = fake_bin / "hermes"
        hermes.write_text(textwrap.dedent(f"""\
            #!/bin/sh
            echo "$*" >> "{calls}"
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
        for key in ("LLM_PROVIDER", "ANTHROPIC_API_KEY", "MODEL"):
            env.pop(key, None)
        env.update({
            "PATH": f"{fake_bin}{os.pathsep}{env['PATH']}",
            "HERMES_HOME": str(hermes_home),
            "BIN_DIR": str(install_bin),
            "ENABLE_LINGER": "0",
        })
        env.update(overrides)
        result = subprocess.run(
            ["bash", str(INSTALLER)],
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            text=True,
            capture_output=True,
            check=False,
        )
        log = calls.read_text(encoding="utf-8") if calls.exists() else ""
        return result, log, install_bin, hermes_home

    def test_preconfigured_install_works_without_network_or_sudo(self):
        result, _, install_bin, hermes_home = self._run(LLM_PROVIDER="preconfigured")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Keeping the existing Hermes provider", result.stdout)
        self.assertTrue((install_bin / "fantasybot").is_file())
        self.assertTrue((hermes_home / "skills" / "fantasy-manager").is_dir())
        self.assertTrue((hermes_home / "scripts" / "bid-run.sh").is_file())

    def test_exported_anthropic_key_selects_anthropic_by_default(self):
        result, log, _, hermes_home = self._run(ANTHROPIC_API_KEY="sk-ant-test")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("(anthropic)", result.stdout)
        self.assertIn("config set model.provider anthropic", log)
        self.assertIn("config set model.default anthropic/claude-sonnet-5", log)
        self.assertNotIn("model\n", log.splitlines(keepends=True))
        env_file = (hermes_home / ".env").read_text(encoding="utf-8")
        self.assertIn("ANTHROPIC_API_KEY=sk-ant-test", env_file)

    def test_without_a_key_defaults_to_codex_login(self):
        # No terminal here, so the Codex OAuth wizard refuses to start: that proves
        # the default path is Codex without opening a real login.
        result, log, _, _ = self._run()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("(openai-codex)", result.stdout)
        self.assertIn("needs an interactive terminal", result.stderr)
        self.assertNotIn("config set model.provider", log)


if __name__ == "__main__":
    unittest.main()
