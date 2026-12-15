"""Check the packaged grammars in a real ttt editor when ttt is installed.

The test starts ttt in a throwaway config directory with the generated grammars
registered through ``editor.grammars``, opens a small docassemble interview and
checks that ttt loaded the ``Docassemble`` language without reporting grammar
errors. It skips loudly on machines without ttt or a POSIX pty.
"""

from __future__ import annotations

import json
import os
import select
import shutil
import sys
import tempfile
import time
from pathlib import Path

PACK = Path(__file__).resolve().parents[1]
PROBE = """\
question: |
  Hello ${ client_name }
  {{ jinja_var }} and {% if flag %}yes{% endif %}
code: |
  def greet(name):
      return "Hello " + name
script: |
  var total = 1 + 2;
"""
EXEC_TIMEOUT = 15.0


def _run_ttt(ttt: str, config_dir: Path, probe: Path, screenshot: Path, state: Path):
    import pty

    script = f"wait 1500; screenshot {screenshot}; debug {state}; quit"
    env = dict(os.environ)
    env["TTT_CONFIG_DIR"] = str(config_dir)
    env["TERM"] = "xterm-256color"
    env.pop("VIRTUAL_ENV", None)
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe(ttt, [ttt, "--exec", script, str(probe)], env)
    deadline = time.monotonic() + EXEC_TIMEOUT
    status = None
    try:
        while time.monotonic() < deadline:
            if fd is not None:
                ready, _, _ = select.select([fd], [], [], 0.1)
                if ready:
                    try:
                        if not os.read(fd, 65536):
                            os.close(fd)
                            fd = None
                    except OSError:
                        os.close(fd)
                        fd = None
            else:
                time.sleep(0.05)
            waited, child_status = os.waitpid(pid, os.WNOHANG)
            if waited:
                status = child_status
                break
        if status is None:
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)
            raise RuntimeError(f"ttt did not exit within {EXEC_TIMEOUT:g}s")
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
    if not os.WIFEXITED(status) or os.WEXITSTATUS(status) != 0:
        raise RuntimeError(f"ttt exited with status {status}")


def main() -> int:
    ttt = shutil.which("ttt")
    if ttt is None:
        print("skip: ttt is not installed")
        return 0
    if os.name != "posix":
        print("skip: real-ttt smoke check requires a POSIX pty")
        return 0

    with tempfile.TemporaryDirectory(prefix="ttt-docassemble-") as tmp:
        root = Path(tmp)
        config_dir = root / "config"
        grammars_dir = config_dir / "grammars" / "docassemble"
        grammars_dir.mkdir(parents=True)
        for source in (PACK / "syntaxes").glob("*.tmLanguage.json"):
            shutil.copyfile(source, grammars_dir / source.name)
        settings = {
            "version": 1,
            "editor": {
                "wordWrap": True,
                "grammars": [
                    {
                        "path": "grammars/docassemble/docassemble.tmLanguage.json",
                        "language": "Docassemble",
                        "fileTypes": ["yml", "yaml"],
                    },
                    {
                        "path": "grammars/docassemble/mako.tmLanguage.json",
                        "language": "mako",
                    },
                    {
                        "path": "grammars/docassemble/jinja.tmLanguage.json",
                        "language": "jinja",
                    },
                ],
            },
        }
        (config_dir / "settings.json").write_text(json.dumps(settings))
        probe = root / "probe.yml"
        probe.write_text(PROBE)
        screenshot = root / "screen.txt"
        state_file = root / "state.json"
        _run_ttt(ttt, config_dir, probe, screenshot, state_file)

        state = json.loads(state_file.read_text())
        errors = [
            line
            for line in (state.get("output") or [])
            if "grammar" in line.lower() or "error" in line.lower()
        ]
        if errors:
            raise SystemExit("ttt reported grammar errors: " + "; ".join(errors))
        if "Docassemble" not in screenshot.read_text():
            raise SystemExit(
                "ttt did not select the Docassemble grammar; screenshot:\n"
                + screenshot.read_text()
            )
    print(f"ok: ttt loaded the Docassemble grammars via {ttt}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
