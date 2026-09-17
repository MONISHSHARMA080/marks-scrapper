import atexit
import csv
import signal
import sys
import time
import functools
import concurrent.futures
import ddddocr
from playwright.sync_api import sync_playwright
import subprocess, json, os
from dotenv import load_dotenv

try:
    load_dotenv()
except ImportError:
    pass  # dotenv optional — set GEMINI_API_KEY in your shell env instead


# ── Graceful shutdown ─────────────────────────────────────────────────────────
# Holds the active Playwright browser instance and persistent agy session.
_browser   = None
_playwright = None
_agy_session = None
_shutting_down = False  # ensures _cleanup() is idempotent across atexit + signals


def _close_in_thread(fn, label: str, timeout: float = 5.0):
    """Run a blocking close() call in a daemon thread with a timeout.

    Playwright's browser.close() and playwright.stop() can hang if the
    browser process is frozen. Running them off the main thread lets us
    move on after `timeout` seconds instead of blocking forever.
    """
    import threading
    t = threading.Thread(target=fn, daemon=True, name=f"cleanup-{label}")
    t.start()
    t.join(timeout=timeout)
    if t.is_alive():
        print(f"[cleanup] Warning: {label} did not finish within {timeout}s — continuing anyway.", flush=True)


def _cleanup():
    """Release all resources: agy subprocess, Playwright browser, and runtime.

    Safe to call multiple times; only the first call does any work.
    """
    global _browser, _playwright, _agy_session, _shutting_down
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

    if _browser is not None:
        print("[cleanup] Closing browser…", flush=True)
        browser = _browser
        _browser = None
        _close_in_thread(browser.close, "browser")

    if _playwright is not None:
        print("[cleanup] Closing Playwright…", flush=True)
        pw = _playwright
        _playwright = None
        _close_in_thread(pw.stop, "playwright")


def _handle_exit_signal(signum, frame):
    """SIGINT / SIGTERM: clean up and exit."""
    sig_name = signal.Signals(signum).name
    print(f"\n[cleanup] Received {sig_name}. Shutting down…", flush=True)
    _cleanup()
    sys.exit(0)


def _handle_sigtstp(signum, frame):
    """SIGTSTP (Ctrl-Z): clean up, then actually suspend the process.

    Re-raising SIGTSTP after restoring the default handler lets the terminal
    do the right thing (suspend us). Without this, catching the signal and
    calling sys.exit() fights the terminal on every subsequent Ctrl-Z.
    After a `fg` resume, SIGTSTP is re-registered so Ctrl-Z still works.
    """
    print("\n[cleanup] Received SIGTSTP. Cleaning up before suspend…", flush=True)
    _cleanup()
    # Restore default and re-raise so the OS actually suspends the process.
    signal.signal(signal.SIGTSTP, signal.SIG_DFL)
    os.kill(os.getpid(), signal.SIGTSTP)
    # Re-register after the process resumes (SIGCONT received).
    signal.signal(signal.SIGTSTP, _handle_sigtstp)


atexit.register(_cleanup)
signal.signal(signal.SIGINT,  _handle_exit_signal)
signal.signal(signal.SIGTERM, _handle_exit_signal)
if hasattr(signal, "SIGTSTP"):
    signal.signal(signal.SIGTSTP, _handle_sigtstp)
# ─────────────────────────────────────────────────────────────────────────────


class AntigravitySession:
    """Manages a persistent, warm agy CLI process over NDJSON streaming pipes.
    
    Avoids the 15-25s cold-start penalty per captcha, eliminates repeated
    tool/plugin scans, and prevents terminal signal suspension (SIGTTIN/do_signal_stop).
    """
    def __init__(self, model: str = "gemini-3.8-flash", effort: str = "medium"):
        self.model = model
        self.effort = effort
        self.proc = None
        self._start_process()

    def _start_process(self):
        try:
            print(" [agy] Warming up Antigravity CLI persistent session...", flush=True)
            self.proc = subprocess.Popen(
                [
                    "agy",
                    "--dangerously-skip-permissions",
                    "--disable-slash-commands",
                    "--model", self.model,
                    "--effort", self.effort,
                    "--input-format", "stream-json",
                    "--output-format", "stream-json",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            # Read init handshake event
            for line in self.proc.stdout:
                line_str = line.strip()
                if not line_str:
                    continue
                try:
                    ev = json.loads(line_str)
                    if ev.get("event") == "init":
                        print(" [agy] Antigravity CLI warm session ready! (queries take ~3s)", flush=True)
                        break
                except Exception:
                    pass
        except Exception as e:
            print(f" [-] Failed to start agy persistent session: {e}", flush=True)
            self.proc = None

    def query(self, prompt: str, timeout: float = 25.0) -> str:
        if self.proc is None or self.proc.poll() is not None:
            self._start_process()
            if self.proc is None:
                return ""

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
            for line in self.proc.stdout:
                if time.time() - t_start > timeout:
                    print(" [-] agy query timed out", flush=True)
                    break
                line_str = line.strip()
                if not line_str:
                    continue
                try:
                    ev = json.loads(line_str)
                    if ev.get("event") == "result":
                        res = ev.get("result", {})
                        return res.get("response", "").strip()
                except Exception:
                    pass
        except Exception as e:
            print(f" [-] Error communicating with agy session: {e}", flush=True)
        return ""

    def close(self):
        if self.proc is not None:
            try:
                self.proc.stdin.close()
                self.proc.terminate()
                self.proc.wait(timeout=2)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None

def extract_text_from_image_with_antigravity(
    image_path: str,
    instruction: str = (
        "Extract all text exactly as written. "
        "Strictly preserve letter capitalization (differentiate uppercase and "
        "lowercase characters carefully, do not convert uppercase letters to  pay attention I want you to be corect, it is like captach "
        "lowercase). , I want exact text make no mistakes. Reply with only the text."
    ),
) -> str:
    global _agy_session
    abs_path = os.path.abspath(image_path)
    prompt = f"Read the image file at {abs_path}. {instruction}"
    print(f" [agy] Sending image to persistent Antigravity CLI session: {abs_path}")

    if _agy_session is None:
        _agy_session = AntigravitySession()

    text = _agy_session.query(prompt)
    print(f" [agy] Extracted text: {text!r}")
    return text



def extract_text_with_ocr(image_path: str) -> str:
    abs_path = os.path.abspath(image_path)
    print(F' in the ocr ')

    try:
        # Use beta=True to enable the case-sensitive model
        ocr = ddddocr.DdddOcr(show_ad=False, beta=True)
        # BUG in ddddocr 1.6.1: Passing an integer to set_ranges slices the Chinese charset
        # and breaks OCR. Must pass a string of allowed characters explicitly.
        ocr.set_ranges("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
        with open(abs_path, "rb") as f:
            return ocr.classification(f.read()).strip()
    except Exception as e:
        return f"[ddddocr error: {e}]"



URL = "https://rnsit-results.contineo.in"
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

def extract_and_append_data(page, usn: str):
    # Extract student info, SGPA, CGPA, and table rows using page evaluation
    data = page.evaluate("""() => {
        const text = document.body.innerText;
        
        // Extract student name and branch/sem from banner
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

        // Extract Summary cards
        const getValAfter = (label) => {
            const idx = lines.findIndex(l => l.toLowerCase() === label.toLowerCase());
            return idx !== -1 && idx + 1 < lines.length ? lines[idx + 1] : "";
        };

        const creditsRegistered = getValAfter("Credits Registered");
        const creditsEarned = getValAfter("Credits Earned");
        const sgpa = getValAfter("SGPA");
        const cgpa = getValAfter("CGPA");

        // Extract Courses table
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

        return {
            name,
            branchSem,
            creditsRegistered,
            creditsEarned,
            sgpa,
            cgpa,
            rows
        };
    }""")

    # Append extracted records to CSV
    name = data.get("name", "")
    branch_sem = data.get("branchSem", "")
    credits_reg = data.get("creditsRegistered", "")
    credits_earned = data.get("creditsEarned", "")
    sgpa = data.get("sgpa", "")
    cgpa = data.get("cgpa", "")
    rows = data.get("rows", [])

    # Read existing rows and filter out the current USN to avoid duplicates
    existing_rows = []
    if os.path.exists(CSV_RESULTS_FILE):
        with open(CSV_RESULTS_FILE, mode="r", newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            for r in reader:
                if not r:
                    continue
                # Keep the row if it's not the current USN
                if r[0].strip().lower() != usn.strip().lower():
                    existing_rows.append(r)

    # Write back all other rows and then append the new ones for this USN
    with open(CSV_RESULTS_FILE, mode="w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        for r in existing_rows:
            writer.writerow(r)
            
        for row in rows:
            # COURSE CODE, COURSE NAME, CIE, SEE, TOTAL, CREDITS REG, CREDITS EARNED, GRADE POINT, GRADE
            writer.writerow([
                usn,
                name,
                branch_sem,
                credits_reg,
                credits_earned,
                sgpa,
                cgpa,
                row[0] if len(row) > 0 else "",
                row[1] if len(row) > 1 else "",
                row[2] if len(row) > 2 else "",
                row[3] if len(row) > 3 else "",
                row[4] if len(row) > 4 else "",
                row[5] if len(row) > 5 else "",
                row[6] if len(row) > 6 else "",
                row[7] if len(row) > 7 else "",
                row[8] if len(row) > 8 else ""
            ])

    print(f"[+] Updated {len(rows)} subject rows for {usn} in {CSV_RESULTS_FILE}")

def append_failed_usn(usn: str):
    existing_rows = []
    if os.path.exists(CSV_RESULTS_FILE):
        with open(CSV_RESULTS_FILE, mode="r", newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            for r in reader:
                if not r:
                    continue
                # Keep the row if it's not the current USN
                if r[0].strip().lower() != usn.strip().lower():
                    existing_rows.append(r)

    # Write back all other rows and then append the NULL row for this USN
    with open(CSV_RESULTS_FILE, mode="w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        for r in existing_rows:
            writer.writerow(r)
            
        writer.writerow([usn] + ["NULL"] * 15)

    print(f"[+] Recorded {usn} as NULL in {CSV_RESULTS_FILE}")

def handle_dialog(dialog_state, dialog):
    dialog_state["message"] = dialog.message
    print(f"  [-] Alert intercepted: {dialog.message}")
    try:
        dialog.accept()
    except Exception:
        pass


def _run_agy(target_image_path: str) -> str:
    return extract_text_from_image_with_antigravity(target_image_path)

def scrape_marks():
    global _browser, _playwright

    csv_file = sys.argv[1] if len(sys.argv) > 1 else "usns.csv"
    usn_list = load_usns(csv_file)

    if not usn_list:
        print(f"[-] No USNs found in {csv_file}. Please add USNs and rerun.")
        return

    init_csv()
    print(f"[*] Loaded {len(usn_list)} USN(s) from {csv_file}")

    # Warm up Pattern A (persistent Antigravity session) in background
    global _agy_session
    if _agy_session is None:
        _agy_session = AntigravitySession()

    p = sync_playwright().start()
    _playwright = p
    browser = p.chromium.launch(headless=False)
    _browser = browser
    context = browser.new_context(ignore_https_errors=True)
    page = context.new_page()

    # --- SETUP DIALOG INTERCEPTION ---
    dialog_state = {"message": None}
    page.on("dialog", functools.partial(handle_dialog, dialog_state))
    # ---------------------------------

    for idx, usn in enumerate(usn_list, 1):
        print("\n" + "=" * 60)
        print(f"[{idx}/{len(usn_list)}] Processing USN: {usn}")
        print("=" * 60)

        success = False
        for attempt in range(1, 5):  # Retry up to 4 times
            dialog_state["message"] = None  # Reset dialog state for this attempt
            if attempt > 1:
                print(f"[*] Retry attempt {attempt} for USN: {usn}")

            try:
                page.goto(URL, wait_until="domcontentloaded")

                # Wait for USN field and auto-fill it
                page.wait_for_selector("#usn", timeout=15000)
                page.fill("#usn", usn)
                print(f"[+] Filled USN: {usn}")

                page.wait_for_selector("#captcha", timeout=15000)
                img_elem = page.locator("#captcha")
                target_image_path = os.path.join("results", f"img_{usn}_attempt{attempt}.png")
                img_elem.screenshot(path=target_image_path)
                print(f"[+] Saved image to {target_image_path}")

                # Run agy
                agy_text = _run_agy(target_image_path)

                # Delete captcha screenshot — no longer needed after OCR
                try:
                    os.remove(target_image_path)
                    print(f"[~] Deleted captcha image: {target_image_path}")
                except OSError:
                    pass

                print("-" * 40)
                print(f"  Antigravity CLI : {agy_text!r}")
                print("-" * 40 + "\n")

                # Prioritize Pattern A (Antigravity CLI persistent session)
                extracted_text = agy_text 
                
                # Convert to lowercase since this portal uses lowercase captchas
                if extracted_text:
                    extracted_text = extracted_text.lower()
                    
                print(f"[+] Using Pattern A (Antigravity CLI persistent session) for security code: {extracted_text!r}")

                # Auto-focus the input box and prefill extracted security code
                page.focus("#securityCode")
                if extracted_text:
                    page.fill("#securityCode", extracted_text, timeout=1000)

                # Click Result button
                result_button_selector = "#result_form > div.uk-margin.uk-text-right > button"
                print(f"[*] Clicking Result button: {result_button_selector}")
                page.wait_for_selector(result_button_selector, timeout=10000)
                
                # Click using JavaScript to ensure it fires reliably
                page.evaluate(f"document.querySelector('{result_button_selector}').click()")

                print("Waiting for results table to load (or page to change)...")
                
                # Wait briefly to allow any dialogs to appear
                page.wait_for_timeout(1500)
                
                if dialog_state["message"]:
                    print(f"[-] Form rejected with alert: {dialog_state['message']}. Retrying...")
                    continue  # Jump to the next attempt in the loop
                    
                try:
                    # Wait for results or summary card to render
                    page.wait_for_selector("table, .cn-result-card", timeout=15000)
                except Exception as e:
                    # If it timed out, check if the table is still missing (page might have reloaded without alert)
                    if not page.locator("table, .cn-result-card").count():
                        print("[-] Results table didn't load (captcha might have failed without alert). Retrying...")
                        continue
                    else:
                        raise e

                print("[+] Results loaded!")
                page.wait_for_timeout(700)

                # Link selector to open the full detailed page
                details_link_selector = "body > div.uk-container > div.uk-padding-small.cn-result-card.uk-margin-small-top.uk-margin-medium-bottom > div > div:nth-child(2) > div > div.uk-text-right.cnv-align > a"

                try:
                    print(f"[*] Looking for detailed grade card link...")
                    page.wait_for_selector(details_link_selector, timeout=10000)
                    print(f"[+] Found link, clicking to navigate to detail page...")

                    with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
                        page.click(details_link_selector)

                    print(f"[+] Successfully navigated to detailed page: {page.url}")
                    page.wait_for_timeout(1500)
                except Exception as link_err:
                    print(f"[-] Notice: Could not click detail link (or already on page): {link_err}")

                # Extract structured table and write directly to CSV
                extract_and_append_data(page, usn)

                # Save a screenshot of the results page — fixed name so re-runs overwrite
                result_screenshot_path = os.path.join("results", f"img_{usn}.png")
                page.screenshot(path=result_screenshot_path, full_page=True)
                print(f"[+] Saved results page screenshot: {result_screenshot_path}")
                
                success = True
                break  # Successful, break out of the retry loop!

            except Exception as e:
                print(f"[-] Error processing {usn} on attempt {attempt}: {e}")

        if not success:
            print(f"[-] Exhausted all 4 attempts for {usn}. Moving to the next...")
            append_failed_usn(usn)

        if idx < len(usn_list):
            print("\nProceeding to next USN in 1 seconds...")
            time.sleep(1)

    print("\n[*] Finished processing all USNs.")
    _cleanup()

if __name__ == "__main__":
    scrape_marks()
