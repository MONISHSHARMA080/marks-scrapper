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
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

_browser   = None
_playwright = None
_agy_session = None
_shutting_down = False

def _close_in_thread(fn, label: str, timeout: float = 5.0):
    import threading
    t = threading.Thread(target=fn, daemon=True, name=f"cleanup-{label}")
    t.start()
    t.join(timeout=timeout)

def _cleanup():
    global _browser, _playwright, _agy_session, _shutting_down
    if _shutting_down: return
    _shutting_down = True
    if _agy_session: _agy_session.close()
    if _browser: _close_in_thread(_browser.close, "browser")
    if _playwright: _close_in_thread(_playwright.stop, "playwright")

def _handle_exit_signal(signum, frame):
    _cleanup()
    sys.exit(0)

atexit.register(_cleanup)
signal.signal(signal.SIGINT,  _handle_exit_signal)
signal.signal(signal.SIGTERM, _handle_exit_signal)

class AntigravitySession:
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

    def __init__(self, model: str = "gemini-3.8-flash-low", max_queries_per_session: int = 5):
        self.model = model
        self.max_queries_per_session = max_queries_per_session
        self.proc = None
        self.query_count = 0
        self._start_process()

    def _start_process(self):
        self.close()
        self.query_count = 0
        try:
            self.proc = subprocess.Popen(
                ["agy", "--dangerously-skip-permissions", "--disable-slash-commands", "--model", self.model, "--input-format", "stream-json", "--output-format", "stream-json", "--json-schema", self.SCHEMA],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1,
            )
            while True:
                line = self.proc.stdout.readline()
                if not line: break
                line_str = line.strip()
                if not line_str: continue
                try:
                    ev = json.loads(line_str)
                    if ev.get("event") == "init": return
                except Exception: pass
        except Exception as e:
            self.proc = None

    def query(self, abs_image_path: str, custom_prompt: str = None, timeout: float = 40.0) -> str:
        if self.query_count >= self.max_queries_per_session:
            self._start_process()
        if self.proc is None or self.proc.poll() is not None:
            self._start_process()
            if self.proc is None: return ""

        prompt = custom_prompt if custom_prompt else f"Extract all text exactly from {abs_image_path}. Keep the exact case. Put into raw_text."
        msg = {"event": "user", "message": {"content": [{"type": "text", "text": prompt}]}}

        try:
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()
            t_start = time.time()
            while True:
                if time.time() - t_start > timeout:
                    self.close()
                    return ""
                line = self.proc.stdout.readline()
                if not line: break
                line_str = line.strip()
                if not line_str: continue
                try:
                    ev = json.loads(line_str)
                    if ev.get("event") == "result":
                        res = ev.get("result", {})
                        raw_text = res.get("structured_output", {}).get("raw_text")
                        if raw_text is not None:
                            self.query_count += 1
                            return raw_text.strip()
                except Exception: pass
        except Exception as e:
            self.close()
        return ""

    def close(self):
        if self.proc is not None:
            try:
                if self.proc.stdin: self.proc.stdin.close()
                self.proc.terminate()
                self.proc.wait(timeout=2)
            except Exception:
                try: self.proc.kill()
                except: pass
            self.proc = None

def handle_dialog(dialog_state, dialog):
    dialog_state["message"] = dialog.message
    try: dialog.accept()
    except: pass

URL = "https://rnsit-results.contineo.in"

def scrape_marks():
    global _browser, _playwright, _agy_session

    strategy = sys.argv[1] if len(sys.argv) > 1 else "B" # A, B, or C
    print(f"[*] Starting benchmark for Strategy {strategy}")

    usn_list = ["1RN24CI098", "1RN24CI044"] # Limit to 2 USNs for benchmark
    
    if strategy in ["A", "C"]:
        _agy_session = AntigravitySession()

    p = sync_playwright().start()
    _playwright = p
    # Use headless=True for benchmarking to avoid window focus stealing
    browser = p.chromium.launch(headless=True)
    _browser = browser
    context = browser.new_context(ignore_https_errors=True)
    page = context.new_page()

    dialog_state = {"message": None}
    page.on("dialog", functools.partial(handle_dialog, dialog_state))

    successes = 0
    total_attempts = 0

    for usn in usn_list:
        success = False
        for attempt in range(1, 6): # 5 attempts max
            total_attempts += 1
            dialog_state["message"] = None
            try:
                page.goto(URL, wait_until="domcontentloaded")
                page.wait_for_selector("#usn", timeout=15000)
                page.fill("#usn", usn)
                page.wait_for_selector("#captcha", timeout=15000)
                img_elem = page.locator("#captcha")
                target_image_path = os.path.abspath(f"scratch/img_{strategy}_{usn}_{attempt}.png")
                img_elem.screenshot(path=target_image_path)

                extracted_text = ""
                
                if strategy == "A":
                    extracted_text = _agy_session.query(target_image_path)
                    print(f"[Strategy A - agy] OCR: {extracted_text}")
                
                elif strategy == "B":
                    ocr = ddddocr.DdddOcr(show_ad=False, beta=True)
                    ocr.set_ranges("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
                    with open(target_image_path, "rb") as f:
                        extracted_text = ocr.classification(f.read()).strip()
                    print(f"[Strategy B - ddddocr] OCR: {extracted_text}")
                
                elif strategy == "C":
                    ocr = ddddocr.DdddOcr(show_ad=False, beta=True)
                    ocr.set_ranges("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
                    with open(target_image_path, "rb") as f:
                        ddocr_text = ocr.classification(f.read()).strip()
                    
                    prompt = f"Here is a captcha image and a rough OCR extraction: '{ddocr_text}'. Correct the casing and fix misread characters. The text MUST be exactly 5 alphanumeric characters. Reply ONLY with the final 5-character case-sensitive string."
                    extracted_text = _agy_session.query(target_image_path, custom_prompt=prompt)
                    print(f"[Strategy C - Hybrid] ddocr: {ddocr_text} -> agy: {extracted_text}")

                # Notice we do NOT .lower() the text anymore, since it's case sensitive!

                page.focus("#securityCode")
                if extracted_text:
                    page.fill("#securityCode", extracted_text, timeout=1000)

                result_button_selector = "#result_form > div.uk-margin.uk-text-right > button"
                page.wait_for_selector(result_button_selector, timeout=10000)
                page.evaluate(f"document.querySelector('{result_button_selector}').click()")
                page.wait_for_timeout(1500)
                
                if dialog_state["message"]:
                    print(f"[-] Alert: {dialog_state['message']}")
                    continue
                    
                try:
                    page.wait_for_selector("table, .cn-result-card", timeout=10000)
                except Exception:
                    if not page.locator("table, .cn-result-card").count():
                        continue

                print(f"[+] Success on attempt {attempt} for USN {usn}")
                successes += 1
                success = True
                break

            except Exception as e:
                print(f"[-] Error: {e}")

        if not success:
            print(f"[-] Failed all attempts for {usn}")

    print(f"\n[***] STRATEGY {strategy} RESULTS: {successes}/{len(usn_list)} USNs successful. Total attempts: {total_attempts}")
    _cleanup()

if __name__ == "__main__":
    scrape_marks()
