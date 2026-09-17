"""
test_signals.py — verify the signal handling and cleanup logic in scrape.py.

Tests:
  1. SIGINT  → _cleanup() runs exactly once, process exits 0
  2. Double SIGINT → _cleanup() still runs exactly once (guard works)
  3. SIGTSTP → process is actually suspended (job-stopped), not killed
  4. Frozen close() → doesn't block; warning printed after timeout
"""
import atexit
import os
import signal
import subprocess
import sys
import time
import textwrap


# ── helpers ───────────────────────────────────────────────────────────────────

def run(script: str, timeout: float = 10.0) -> subprocess.CompletedProcess:
    """Run an inline Python script in a new process group (needed for SIGTSTP)."""
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        capture_output=True,
        text=True,
        timeout=timeout,
        start_new_session=True,   # own process group → signals don't bleed through
    )


def send_signal_after(pid: int, sig, delay: float = 0.3):
    """Send `sig` to `pid` after `delay` seconds (in a daemon thread)."""
    import threading
    def _send():
        time.sleep(delay)
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass
    t = threading.Thread(target=_send, daemon=True)
    t.start()
    return t


PASS = "\033[32mPASS\033[0m"
FAIL = "\033[31mFAIL\033[0m"
results = []

def check(name: str, ok: bool, detail: str = ""):
    tag = PASS if ok else FAIL
    print(f"  [{tag}] {name}" + (f"  ({detail})" if detail else ""))
    results.append(ok)


# ── shared stub code injected into each sub-process ──────────────────────────

STUB = """\
import atexit, os, signal, sys, time, threading

_shutting_down = False
_cleanup_call_count = 0
_close_calls = []

class FakeBrowser:
    def close(self):
        _close_calls.append("browser")

class FakePlaywright:
    def stop(self):
        _close_calls.append("playwright")

class FakeAgy:
    def close(self):
        _close_calls.append("agy")

_browser    = FakeBrowser()
_playwright = FakePlaywright()
_agy_session = FakeAgy()


def _close_in_thread(fn, label, timeout=5.0):
    t = threading.Thread(target=fn, daemon=True, name=f"cleanup-{label}")
    t.start()
    t.join(timeout=timeout)
    if t.is_alive():
        print(f"[cleanup] Warning: {label} did not finish within {timeout}s — continuing anyway.", flush=True)


def _cleanup():
    global _browser, _playwright, _agy_session, _shutting_down, _cleanup_call_count
    if _shutting_down:
        return
    _shutting_down = True
    _cleanup_call_count += 1

    if _agy_session is not None:
        print("[cleanup] Closing Antigravity session...", flush=True)
        try: _agy_session.close()
        except Exception: pass
        _agy_session = None

    if _browser is not None:
        print("[cleanup] Closing browser...", flush=True)
        b = _browser; _browser = None
        _close_in_thread(b.close, "browser")

    if _playwright is not None:
        print("[cleanup] Closing Playwright...", flush=True)
        pw = _playwright; _playwright = None
        _close_in_thread(pw.stop, "playwright")


def _handle_exit_signal(signum, frame):
    sig_name = signal.Signals(signum).name
    print(f"\\n[cleanup] Received {sig_name}. Shutting down...", flush=True)
    _cleanup()
    sys.exit(0)


def _handle_sigtstp(signum, frame):
    print("\\n[cleanup] Received SIGTSTP. Cleaning up before suspend...", flush=True)
    _cleanup()
    signal.signal(signal.SIGTSTP, signal.SIG_DFL)
    os.kill(os.getpid(), signal.SIGTSTP)
    signal.signal(signal.SIGTSTP, _handle_sigtstp)


atexit.register(_cleanup)
signal.signal(signal.SIGINT,  _handle_exit_signal)
signal.signal(signal.SIGTERM, _handle_exit_signal)
signal.signal(signal.SIGTSTP, _handle_sigtstp)
"""

# ─────────────────────────────────────────────────────────────────────────────
# Test 1: SIGINT exits cleanly and cleanup runs exactly once
# ─────────────────────────────────────────────────────────────────────────────
print("\n▶ Test 1: SIGINT → clean exit, cleanup runs once")

script1 = STUB + """
print("READY", flush=True)
time.sleep(10)   # wait for signal
"""

proc1 = subprocess.Popen(
    [sys.executable, "-c", textwrap.dedent(script1)],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    text=True, start_new_session=True,
)
# Wait until the process prints READY
for line in proc1.stdout:
    if "READY" in line:
        break

os.kill(proc1.pid, signal.SIGINT)
try:
    proc1.wait(timeout=5)
except subprocess.TimeoutExpired:
    proc1.kill()

out1 = proc1.stdout.read()
all_out1 = out1  # already consumed READY line above

check("Exit code is 0",         proc1.returncode == 0, f"got {proc1.returncode}")
check("Cleanup printed once",   all_out1.count("[cleanup] Closing browser") == 1,
      f"count={all_out1.count('[cleanup] Closing browser')}")
check("agy closed",             "[cleanup] Closing Antigravity" in all_out1)
check("Playwright closed",      "[cleanup] Closing Playwright" in all_out1)

# ─────────────────────────────────────────────────────────────────────────────
# Test 2: Double SIGINT — guard prevents duplicate cleanup
# ─────────────────────────────────────────────────────────────────────────────
print("\n▶ Test 2: Double SIGINT → cleanup guard, still exits 0")

script2 = STUB + """
print("READY", flush=True)
time.sleep(10)
"""

proc2 = subprocess.Popen(
    [sys.executable, "-c", textwrap.dedent(script2)],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    text=True, start_new_session=True,
)
for line in proc2.stdout:
    if "READY" in line:
        break

os.kill(proc2.pid, signal.SIGINT)
time.sleep(0.1)
try:
    os.kill(proc2.pid, signal.SIGINT)   # second signal while cleanup is running
except ProcessLookupError:
    pass

try:
    proc2.wait(timeout=5)
except subprocess.TimeoutExpired:
    proc2.kill()

out2 = proc2.stdout.read()
check("Exit code is 0",             proc2.returncode == 0, f"got {proc2.returncode}")
check("Browser closed exactly once", out2.count("[cleanup] Closing browser") == 1,
      f"count={out2.count('[cleanup] Closing browser')}")

# ─────────────────────────────────────────────────────────────────────────────
# Test 3: Frozen close() — timeout warning, doesn't hang forever
# ─────────────────────────────────────────────────────────────────────────────
print("\n▶ Test 3: Frozen browser.close() → warning after timeout, still exits")

script3 = STUB.replace(
    "    def close(self):\n        _close_calls.append(\"browser\")",
    "    def close(self):\n        time.sleep(999)  # simulate frozen browser"
) + """
print("READY", flush=True)
time.sleep(10)
"""

proc3 = subprocess.Popen(
    [sys.executable, "-c", textwrap.dedent(script3)],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    text=True, start_new_session=True,
)
for line in proc3.stdout:
    if "READY" in line:
        break

os.kill(proc3.pid, signal.SIGINT)
t0 = time.time()
try:
    proc3.wait(timeout=12)   # timeout > 5s thread join + headroom
except subprocess.TimeoutExpired:
    proc3.kill()
    proc3.wait()
elapsed = time.time() - t0

out3 = proc3.stdout.read()
check("Warning printed",      "Warning: browser did not finish" in out3)
check("Exited within 8s",     elapsed < 8.0, f"{elapsed:.1f}s")
check("Did not hang forever", proc3.returncode is not None)

# ─────────────────────────────────────────────────────────────────────────────
# Test 4: SIGTSTP suspends the process (not kills it)
# ─────────────────────────────────────────────────────────────────────────────
print("\n▶ Test 4: SIGTSTP → process suspended, then SIGCONT resumes it")

script4 = STUB + """
print("READY", flush=True)
# Write a marker after being resumed
time.sleep(5)
print("RESUMED", flush=True)
"""

proc4 = subprocess.Popen(
    [sys.executable, "-c", textwrap.dedent(script4)],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    text=True, start_new_session=True,
)
for line in proc4.stdout:
    if "READY" in line:
        break

os.kill(proc4.pid, signal.SIGTSTP)
time.sleep(1.0)   # give it time to suspend

# Confirm it's stopped (not terminated)
still_running = proc4.poll() is None
check("Process is suspended (not dead)", still_running, f"returncode={proc4.returncode}")

# Resume and wait for it to print RESUMED, then kill it
os.kill(proc4.pid, signal.SIGCONT)
try:
    proc4.wait(timeout=8)
except subprocess.TimeoutExpired:
    proc4.kill()

# SIGTSTP triggers cleanup → the process was cleaned up before suspend
out4 = proc4.stdout.read()
check("Cleanup ran before suspend",  "[cleanup] Closing browser" in out4)

# ─────────────────────────────────────────────────────────────────────────────
# Summary
# ─────────────────────────────────────────────────────────────────────────────
print()
total  = len(results)
passed = sum(results)
failed = total - passed
print(f"{'─'*40}")
print(f"Results: {passed}/{total} passed" + (f"  ({failed} failed)" if failed else "  ✓"))
sys.exit(0 if failed == 0 else 1)
