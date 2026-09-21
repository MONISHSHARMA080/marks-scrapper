import atexit
import csv
import signal
import sys
import time
import functools
import concurrent.futures
import asyncio
import ddddocr
from playwright.async_api import async_playwright
import threading
import subprocess, json, os
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# Variables for concurrency
CONCURRENT_WORKERS = 10



# ── Graceful shutdown ─────────────────────────────────────────────────────────
_agy_session = None
_shutting_down = False

def _cleanup():
    global _agy_session, _shutting_down
    if _shutting_down:
        return
    _shutting_down = True

    if _agy_session is not None:
        print("[cleanup] Closing Antigravity session…", flush=True)
        try:
            _agy_session.close()
        except Exception:
            pass
        _agy_session = None

def _handle_exit_signal(signum, frame):
    sig_name = signal.Signals(signum).name
    print(f"\n[cleanup] Received {sig_name}. Shutting down…", flush=True)
    _cleanup()
    sys.exit(0)

def _handle_sigtstp(signum, frame):
    print("\n[cleanup] Received SIGTSTP. Cleaning up before suspend…", flush=True)
    _cleanup()
    signal.signal(signal.SIGTSTP, signal.SIG_DFL)
    os.kill(os.getpid(), signal.SIGTSTP)
    signal.signal(signal.SIGTSTP, _handle_sigtstp)

atexit.register(_cleanup)
signal.signal(signal.SIGINT,  _handle_exit_signal)
signal.signal(signal.SIGTERM, _handle_exit_signal)
if hasattr(signal, "SIGTSTP"):
    signal.signal(signal.SIGTSTP, _handle_sigtstp)
# ─────────────────────────────────────────────────────────────────────────────


class AntigravitySession:
    """Manages a persistent, warm agy CLI process over NDJSON streaming pipes with schema enforcement.

    Features:
    - Uses gemini-3.8-flash-low with enforced JSON schema for sub-8s structured text extraction.
    - Eliminates conversational filler, tool-investigation loops, and markdown formatting.
    - Auto-recycles session every 5 queries to prevent context token growth.
    - Hard-terminates and respawns on timeout or IPC pipe error to prevent stream desynchronization.
    - Includes atomic fallback execution if stream fails.
    """
    SCHEMA = json.dumps({
        "type": "object",
        "properties": {
            "raw_text": {
                "type": "string",
                "description": "The exact visible text characters from the screenshot, no commentary."
            }
        },
        "required": ["raw_text"]
    })

    def __init__(self, model: str = "gemini-3.8-flash-medium", max_queries_per_session: int = 5):
        self.model = model
        self.max_queries_per_session = max_queries_per_session
        self.proc = None
        self.query_count = 0
        self._start_process()

    def _start_process(self):
        self.close()
        self.query_count = 0
        try:
            print(" [agy] Warming up Antigravity CLI persistent session...", flush=True)
            self.proc = subprocess.Popen(
                [
                    "agy",
                    "--dangerously-skip-permissions",
                    "--disable-slash-commands",
                    "--model", self.model,
                    "--input-format", "stream-json",
                    "--output-format", "stream-json",
                    "--json-schema", self.SCHEMA,
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            # Read init handshake event
            while True:
                line = self.proc.stdout.readline()
                if not line:
                    break
                line_str = line.strip()
                if not line_str:
                    continue
                try:
                    ev = json.loads(line_str)
                    if ev.get("event") == "init":
                        print(" [agy] Antigravity CLI warm session ready! (queries take ~5s)", flush=True)
                        return
                except Exception:
                    pass
        except Exception as e:
            print(f" [-] Failed to start agy persistent session: {e}", flush=True)
            self.proc = None

    def query(self, abs_image_path: str, timeout: float = 40.0) -> str:
        """Query text extraction from an image. Recycles and self-heals on failure."""
        if self.query_count >= self.max_queries_per_session:
            print(" [agy] Recycling warm session to reset context memory...", flush=True)
            self._start_process()

        if self.proc is None or self.proc.poll() is not None:
            self._start_process()
            if self.proc is None:
                return self._atomic_fallback(abs_image_path)

        prompt = f"Extract all text from {abs_image_path}. Put into raw_text."
        msg = {
            "event": "user",
            "message": {
                "content": [{"type": "text", "text": prompt}]
            }
        }

        try:
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()

            t_start = time.time()
            while True:
                if time.time() - t_start > timeout:
                    print(" [-] agy query timed out; terminating session to avoid desync", flush=True)
                    self.close()
                    return self._atomic_fallback(abs_image_path)

                line = self.proc.stdout.readline()
                if not line:
                    break
                line_str = line.strip()
                if not line_str:
                    continue
                try:
                    ev = json.loads(line_str)
                    if ev.get("event") == "result":
                        res = ev.get("result", {})
                        raw_text = res.get("structured_output", {}).get("raw_text")
                        if raw_text is not None:
                            self.query_count += 1
                            return raw_text.strip()
                        resp = res.get("response", "").strip()
                        self.query_count += 1
                        return resp
                except Exception:
                    pass
        except Exception as e:
            print(f" [-] Error communicating with agy session: {e}", flush=True)
            self.close()

        return self._atomic_fallback(abs_image_path)

    def _atomic_fallback(self, abs_image_path: str) -> str:
        """Stateless fallback using agy -p if persistent streaming fails."""
        print(" [agy] Running atomic fallback extraction...", flush=True)
        try:
            cmd = [
                "agy",
                "--dangerously-skip-permissions",
                "--disable-slash-commands",
                "--model", self.model,
                "--output-format", "json",
                "--json-schema", self.SCHEMA,
                "-p",
                f"Extract all text from {abs_image_path}. Put into raw_text."
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
            if res.returncode == 0:
                data = json.loads(res.stdout)
                return data.get("structured_output", {}).get("raw_text", "").strip()
        except Exception as e:
            print(f" [-] Atomic fallback failed: {e}", flush=True)
        return ""

    def close(self):
        """Idempotent process cleanup."""
        if self.proc is not None:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
                self.proc.terminate()
                self.proc.wait(timeout=2)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None


def extract_text_from_image_with_antigravity(image_path: str) -> str:
    """Extract visible text characters from an image file using Antigravity CLI."""
    global _agy_session
    abs_path = os.path.abspath(image_path)
    print(f" [agy] Sending screenshot to Antigravity CLI: {abs_path}")

    if _agy_session is None:
        _agy_session = AntigravitySession()

    text = _agy_session.query(abs_path)
    print(f" [agy] Extracted text: {text!r}")
    return text



_ocr_default = None
_ocr_beta = None
_ocr_lock = threading.Lock()

def extract_text_with_ocr(image_path: str) -> str:
    """Multi-model consensus captcha solver using ddddocr.

    Runs both default and beta models on the raw image to produce two
    candidate readings, then picks the best answer using these rules:
      1. If both agree (case-insensitive), use that answer.
      2. Prefer whichever candidate has exactly 5 characters (the known
         captcha length on this portal).
      3. If both have 5 chars but disagree, do character-level voting.
      4. Fallback: return whichever is longer.
    """
    global _ocr_default, _ocr_beta
    
    abs_path = os.path.abspath(image_path)
    print(f" [ocr] Running multi-model consensus captcha solver on {abs_path}")

    ALLOWED_CHARS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    EXPECTED_LEN = 5

    # Initialize models once globally
    if _ocr_default is None:
        with _ocr_lock:
            if _ocr_default is None:
                print(" [ocr] Initializing ddddocr models into memory...")
                _ocr_default = ddddocr.DdddOcr(show_ad=False)
                _ocr_default.set_ranges(ALLOWED_CHARS)
                _ocr_beta = ddddocr.DdddOcr(show_ad=False, beta=True)
                _ocr_beta.set_ranges(ALLOWED_CHARS)

    try:
        with open(abs_path, "rb") as f:
            img_bytes = f.read()

        # ── Run both models ──────────────────────────────────────────
        result_default = _ocr_default.classification(img_bytes).strip()
        result_beta = _ocr_beta.classification(img_bytes).strip()

        print(f" [ocr]   default model: {result_default!r} (len={len(result_default)})")
        print(f" [ocr]   beta model:    {result_beta!r} (len={len(result_beta)})")

        # ── Consensus logic ──────────────────────────────────────────
        # Rule 1: Both agree (case-insensitive) → high confidence
        if result_default.lower() == result_beta.lower():
            # Return the BETA model's result here! 
            # The default model forces lowercase, so we MUST use beta to preserve case.
            winner = result_beta
            print(f" [ocr]   consensus: both models agree → {winner!r}")
            return winner

        # Rule 2: Prefer whichever has the expected length (5 chars)
        def_ok = len(result_default) == EXPECTED_LEN
        beta_ok = len(result_beta) == EXPECTED_LEN
        if def_ok and not beta_ok:
            winner = result_default  # Default is lowercase, but it's the only one with 5 chars
            print(f" [ocr]   consensus: default has {EXPECTED_LEN} chars, beta doesn't → {winner!r}")
            return winner
        if beta_ok and not def_ok:
            winner = result_beta
            print(f" [ocr]   consensus: beta has {EXPECTED_LEN} chars, default doesn't → {winner!r}")
            return winner

        # Rule 3: Both have 5 chars but disagree → character-level vote
        if def_ok and beta_ok:
            voted = []
            for d_ch, b_ch in zip(result_default, result_beta):
                if d_ch.lower() == b_ch.lower():
                    # They agree on the letter, but Beta has the correct case
                    voted.append(b_ch)
                else:
                    # They disagree on the character entirely. Default is often better at shapes.
                    voted.append(d_ch)
            winner = "".join(voted)
            print(f" [ocr]   consensus: char-level vote → {winner!r}")
            return winner

        # Rule 4: Neither has correct length → return the longer one
        if len(result_default) >= len(result_beta):
            winner = result_default
        else:
            winner = result_beta
        print(f" [ocr]   consensus: fallback (longer result) → {winner!r}")
        return winner

    except Exception as e:
        return f"[ddddocr error: {e}]"



URL = "https://rnsit-results.contineo.in:4041"
CSV_RESULTS_FILE = os.path.join("results", "results.csv")

CSV_HEADERS = [
    "usn",
    "name",
    "branch_sem",
    "credits_registered",
    "credits_earned",
    "sgpa",
    "cgpa",
    "course_code",
    "course_name",
    "cie",
    "see",
    "total",
    "credits_reg",
    "credits_earned_course",
    "grade_point",
    "grade"
]

def load_usns(csv_path: str):
    usns = []
    if not os.path.exists(csv_path):
        print(f"[-] CSV file not found: {csv_path}")
        return usns

    with open(csv_path, mode="r", encoding="utf-8") as f:
        reader = csv.reader(f)
        for row in reader:
            if not row:
                continue
            val = row[0].strip()
            if val.lower() in ("usn", "student_id", "id", "reg_no"):
                continue
            if val:
                usns.append(val)
    return usns

def init_csv():
    os.makedirs("results", exist_ok=True)
    if not os.path.exists(CSV_RESULTS_FILE):
        with open(CSV_RESULTS_FILE, mode="w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(CSV_HEADERS)


async def extract_and_append_data(page, usn: str, csv_lock: asyncio.Lock):
    data = await page.evaluate("""() => {
        const text = document.body.innerText;
        let name = "";
        let branchSem = "";
        const lines = text.split('\\n').map(l => l.trim()).filter(Boolean);
        for (let i = 0; i < lines.length; i++) {
            if (lines[i].toUpperCase().includes('SEARCH AGAIN') && i + 1 < lines.length) {
                name = lines[i + 1];
            }
            if (lines[i].includes('Semester')) {
                branchSem = lines[i];
            }
        }
        const getValAfter = (label) => {
            const idx = lines.findIndex(l => l.toLowerCase() === label.toLowerCase());
            return idx !== -1 && idx + 1 < lines.length ? lines[idx + 1] : "";
        };
        const creditsRegistered = getValAfter("Credits Registered");
        const creditsEarned = getValAfter("Credits Earned");
        const sgpa = getValAfter("SGPA");
        const cgpa = getValAfter("CGPA");
        const rows = [];
        const tables = document.querySelectorAll("table");
        for (const tbl of tables) {
            const trs = tbl.querySelectorAll("tr");
            for (const tr of trs) {
                const tds = Array.from(tr.querySelectorAll("td")).map(td => td.innerText.trim());
                if (tds.length >= 8) {
                    rows.push(tds);
                }
            }
        }
        return { name, branchSem, creditsRegistered, creditsEarned, sgpa, cgpa, rows };
    }""")

    name = data.get("name", "")
    branch_sem = data.get("branchSem", "")
    credits_reg = data.get("creditsRegistered", "")
    credits_earned = data.get("creditsEarned", "")
    sgpa = data.get("sgpa", "")
    cgpa = data.get("cgpa", "")
    rows = data.get("rows", [])

    async with csv_lock:
        existing_rows = []
        if os.path.exists(CSV_RESULTS_FILE):
            with open(CSV_RESULTS_FILE, mode="r", newline="", encoding="utf-8") as f:
                reader = csv.reader(f)
                for r in reader:
                    if not r: continue
                    if r[0].strip().lower() != usn.strip().lower():
                        existing_rows.append(r)

        temp_file = CSV_RESULTS_FILE + ".tmp"
        with open(temp_file, mode="w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            for r in existing_rows:
                writer.writerow(r)
            if not rows:
                # If page loaded but no subjects were found, record the student data anyway
                writer.writerow([usn, name, branch_sem, credits_reg, credits_earned, sgpa, cgpa] + [""] * 9)
            else:
                for row in rows:
                    writer.writerow([
                        usn, name, branch_sem, credits_reg, credits_earned, sgpa, cgpa,
                        row[0] if len(row) > 0 else "", row[1] if len(row) > 1 else "",
                        row[2] if len(row) > 2 else "", row[3] if len(row) > 3 else "",
                        row[4] if len(row) > 4 else "", row[5] if len(row) > 5 else "",
                        row[6] if len(row) > 6 else "", row[7] if len(row) > 7 else "",
                        row[8] if len(row) > 8 else ""
                    ])
        os.replace(temp_file, CSV_RESULTS_FILE)
    print(f"[+] Updated {len(rows)} subject rows for {usn} in {CSV_RESULTS_FILE}")

async def append_failed_usn(usn: str, csv_lock: asyncio.Lock):
    async with csv_lock:
        existing_rows = []
        if os.path.exists(CSV_RESULTS_FILE):
            with open(CSV_RESULTS_FILE, mode="r", newline="", encoding="utf-8") as f:
                reader = csv.reader(f)
                for r in reader:
                    if not r: continue
                    if r[0].strip().lower() != usn.strip().lower():
                        existing_rows.append(r)
        temp_file = CSV_RESULTS_FILE + ".tmp"
        with open(temp_file, mode="w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            for r in existing_rows:
                writer.writerow(r)
            writer.writerow([usn] + ["NULL"] * 15)
        os.replace(temp_file, CSV_RESULTS_FILE)
    print(f"[+] Recorded {usn} as NULL in {CSV_RESULTS_FILE}")

def _run_agy(target_image_path: str) -> str:
    return extract_text_from_image_with_antigravity(target_image_path)

async def process_usn(usn, page, dialog_state, csv_lock, worker_id):
    success = False
    for attempt in range(1, 100):
        dialog_state["message"] = None
        if attempt > 1:
            print(f"[Worker {worker_id}] [*] Retry attempt {attempt} for USN: {usn}")

        try:
            await page.goto(URL, wait_until="domcontentloaded")
            await page.wait_for_selector("#usn", timeout=15000)
            await page.fill("#usn", usn)
            print(f"[Worker {worker_id}] [+] Filled USN: {usn}")

            await page.wait_for_selector("#captcha", timeout=15000)
            img_elem = page.locator("#captcha")
            target_image_path = os.path.join("results", f"img_{usn}_attempt{attempt}.png")
            await img_elem.screenshot(path=target_image_path)
            print(f"[Worker {worker_id}] [+] Saved captcha image to {target_image_path}")

            extracted_text = await asyncio.to_thread(extract_text_with_ocr, target_image_path)

            try:
                os.remove(target_image_path)
            except OSError:
                pass

            print(f"[Worker {worker_id}] [+] Using ddddocr consensus solver for security code: {extracted_text!r}")
            await page.focus("#securityCode")
            if extracted_text:
                await page.fill("#securityCode", extracted_text, timeout=1000)

            await page.wait_for_timeout(2500)
            result_button_selector = "#result_form > div.uk-margin.uk-text-right > button"
            await page.wait_for_selector(result_button_selector, timeout=10000)
            await page.evaluate(f"document.querySelector('{result_button_selector}').click()")

            print(f"[Worker {worker_id}] Waiting for results table to load for USN: {usn}...")
            await page.wait_for_timeout(2500)
            
            if dialog_state["message"]:
                print(f"[Worker {worker_id}] [-] Form rejected with alert for {usn}: {dialog_state['message']}. Retrying...")
                continue
                
            page_text = await page.evaluate("document.body.innerText")
            if "your USN could not be found" in page_text:
                print(f"[Worker {worker_id}] [-] USN {usn} not found in database. Recording to a.txt and skipping.")
                with open("a.txt", "a") as f:
                    f.write(usn + "\n")
                break

            try:
                await page.wait_for_selector("table, .cn-result-card", timeout=15000)
            except Exception as e:
                if not await page.locator("table, .cn-result-card").count():
                    print(f"[Worker {worker_id}] [-] Results table didn't load for {usn} (captcha might failed). Retrying...")
                    continue
                else:
                    raise e

            print(f"[Worker {worker_id}] [+] Results loaded for {usn}!")
            await page.wait_for_timeout(700)

            details_link_selector = "body > div.uk-container > div.uk-padding-small.cn-result-card.uk-margin-small-top.uk-margin-medium-bottom > div > div:nth-child(2) > div > div.uk-text-right.cnv-align > a"
            try:
                await page.wait_for_selector(details_link_selector, timeout=10000)
                async with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
                    await page.click(details_link_selector)
                await page.wait_for_timeout(1500)
            except Exception as link_err:
                print(f"[Worker {worker_id}] [-] Notice: Could not click detail link for {usn}: {link_err}")

            await extract_and_append_data(page, usn, csv_lock)
            result_screenshot_path = os.path.join("results", f"img_{usn}.png")
            await page.screenshot(path=result_screenshot_path, full_page=True)
            
            success = True
            break

        except Exception as e:
            print(f"[Worker {worker_id}] [-] Error processing {usn} on attempt {attempt}: {e}")

    if not success:
        print(f"[Worker {worker_id}] [-] Exhausted all attempts for {usn}.")
        await append_failed_usn(usn, csv_lock)

async def worker(worker_id: int, queue: asyncio.Queue, browser, csv_lock: asyncio.Lock):
    context = await browser.new_context(ignore_https_errors=True)
    page = await context.new_page()

    dialog_state = {"message": None, "usn": None}
    async def handle_dialog(dialog):
        dialog_state["message"] = dialog.message
        current_usn = dialog_state.get("usn", "unknown")
        print(f"  [Worker {worker_id}] [-] Alert intercepted for {current_usn}: {dialog.message}")
        try:
            await dialog.accept()
        except Exception:
            pass

    page.on("dialog", handle_dialog)

    while True:
        try:
            usn = queue.get_nowait()
        except asyncio.QueueEmpty:
            break
            
        dialog_state["usn"] = usn
        
        # Check if we should skip this USN because it already has valid data
        should_skip = False
        async with csv_lock:
            if os.path.exists(CSV_RESULTS_FILE):
                with open(CSV_RESULTS_FILE, mode="r", newline="", encoding="utf-8") as f:
                    reader = csv.reader(f)
                    for r in reader:
                        if r and r[0].strip().lower() == usn.strip().lower():
                            # If the row doesn't have "NULL" in the name column, it's a valid entry
                            if len(r) > 1 and r[1] != "NULL":
                                should_skip = True
                                break

        if should_skip:
            print(f"[Worker {worker_id}] [>] Skipping USN: {usn} (already has valid data in CSV)")
            queue.task_done()
            continue

        print(f"\n[Worker {worker_id}] [*] Processing USN: {usn}")
        try:
            await process_usn(usn, page, dialog_state, csv_lock, worker_id)
        except Exception as e:
            print(f"[Worker {worker_id}] [-] Unhandled error on {usn}: {e}")
        finally:
            queue.task_done()
            
    await context.close()

async def scrape_marks():
    csv_file = sys.argv[1] if len(sys.argv) > 1 else "refined_usn.csv"
    usn_list = load_usns(csv_file)

    if not usn_list:
        print(f"[-] No USNs found in {csv_file}. Please add USNs and rerun.")
        return

    init_csv()
    print(f"[*] Loaded {len(usn_list)} USN(s) from {csv_file}")
    print(f"[*] Starting {CONCURRENT_WORKERS} worker coroutines")

    queue = asyncio.Queue()
    for usn in usn_list:
        queue.put_nowait(usn)

    csv_lock = asyncio.Lock()

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            proxy={"server": "socks5://127.0.0.1:4000"}
        )
        workers = []
        for i in range(CONCURRENT_WORKERS):
            workers.append(asyncio.create_task(worker(i+1, queue, browser, csv_lock)))
            
        await queue.join()

    print("\n[*] Finished processing all USNs.")
    _cleanup()

if __name__ == "__main__":
    asyncio.run(scrape_marks())
