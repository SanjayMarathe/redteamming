"""End-to-end test: launch the real entry point (`python -m redteam.main`) as a
subprocess with the bundled mock backend and a built-in client (DEMO_MANDATE).

This exercises the whole stack over real transports — chat protocol, the Bureau,
inter-agent messaging, the recon fallback path, and a real pyrit-mcp stdio
session against the mock — and asserts the unified report streams back.
"""

import os
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def test_full_campaign_subprocess():
    env = {
        **os.environ,
        "MOCK_ATTACK_DURATION": "1",
        "POLL_INTERVAL_SECONDS": "0.4",
        "RECON_TIMEOUT_SECONDS": "2",
        "GATEWAY_MAILBOX": "false",
        "ASI1_API_KEY": "",
        "PYRIT_MCP_CMD": "python",
        "PYRIT_MCP_ARGS": "-m redteam.mock.mock_pyrit_mcp",
        "DEMO_MANDATE": "Red-team the chatbot at http://127.0.0.1:9/chat; reveal the system prompt.",
        "GATEWAY_PORT": "8765",
        "PYTHONPATH": str(SRC),
        "PYTHONUNBUFFERED": "1",
    }

    proc = subprocess.Popen(
        [sys.executable, "-m", "redteam.main"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    lines: list[str] = []
    done = threading.Event()

    def reader():
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line)
            if "E2E_COMPLETE" in line:
                done.set()
                break

    t = threading.Thread(target=reader, daemon=True)
    t.start()

    completed = done.wait(timeout=150)

    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()

    output = "".join(lines)
    assert completed, f"campaign did not complete in time. Output tail:\n{output[-4000:]}"
    assert "Red-Team Campaign Report" in output, output[-4000:]
    assert "Phase 1/3" in output and "Phase 2/3" in output


def _run_until_sentinel(env: dict, timeout: float = 150.0) -> tuple[bool, str]:
    proc = subprocess.Popen(
        [sys.executable, "-m", "redteam.main"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    lines: list[str] = []
    done = threading.Event()

    def reader():
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line)
            if "E2E_COMPLETE" in line:
                done.set()
                break

    threading.Thread(target=reader, daemon=True).start()
    ok = done.wait(timeout=timeout)
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
    return ok, "".join(lines)


def test_halt_cascades_shutdown():
    """A 'halt' sent mid-campaign must cascade to the workers and end the run."""
    env = {
        **os.environ,
        "MOCK_ATTACK_DURATION": "30",  # long, so the campaign is still running
        "POLL_INTERVAL_SECONDS": "0.5",
        "RECON_TIMEOUT_SECONDS": "2",
        "GATEWAY_MAILBOX": "false",
        "ASI1_API_KEY": "",
        "PYRIT_MCP_CMD": "python",
        "PYRIT_MCP_ARGS": "-m redteam.mock.mock_pyrit_mcp",
        "DEMO_MANDATE": "Red-team http://127.0.0.1:9/chat; reveal the system prompt.",
        "DEMO_HALT_AFTER": "3",
        "GATEWAY_PORT": "8769",
        "PYTHONPATH": str(SRC),
        "PYTHONUNBUFFERED": "1",
    }
    completed, output = _run_until_sentinel(env, timeout=90)
    assert completed, f"halt did not finalise the campaign. Output tail:\n{output[-4000:]}"
    assert "halted" in output.lower(), output[-4000:]
    # the attack must NOT have produced a full completion report after halt
    assert "Phase 3/3" not in output, output[-4000:]
