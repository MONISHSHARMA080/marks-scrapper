import csv
import os
import subprocess
import sys
import time
from playwright.sync_api import sync_playwright

def extract_text_from_image_with_antigravity(
    image_path: str, 
    instruction: str = "Extract all text exactly as written. Reply with only the text. this image will contian text, and numbers, this is in idea similar to a captcha code but it not that."
) -> str:
    """
    Calls the local authenticated Antigravity CLI to read an image
    and return the extracted text using your Antigravity subscription ($0 extra).
    """
    abs_path = os.path.abspath(image_path)
    prompt = f"Read the image at {abs_path}. {instruction}"
    print(F' in the extract_text_from_image_with_antigravity function and the image path is {abs_path} ')
    
    result = subprocess.run(
        ["agy", "--dangerously-skip-permissions", "-p", prompt],
        capture_output=True,
        text=True,
        check=True
    )
    print(F' result: {result} \n\n ')
    
    return result.stdout.strip()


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

    with open(CSV_RESULTS_FILE, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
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

    print(f"[+] Appended {len(rows)} subject rows to {CSV_RESULTS_FILE}")

def scrape_marks():
    csv_file = sys.argv[1] if len(sys.argv) > 1 else "usns.csv"
    usn_list = load_usns(csv_file)

    if not usn_list:
        print(f"[-] No USNs found in {csv_file}. Please add USNs and rerun.")
        return

    init_csv()
    print(f"[*] Loaded {len(usn_list)} USN(s) from {csv_file}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context(ignore_https_errors=True)
        page = context.new_page()

        for idx, usn in enumerate(usn_list, 1):
            print("\n" + "=" * 60)
            print(f"[{idx}/{len(usn_list)}] Processing USN: {usn}")
            print("=" * 60)

            try:
                page.goto(URL, wait_until="domcontentloaded")

                # Wait for USN field and auto-fill it
                page.wait_for_selector("#usn", timeout=15000)
                page.fill("#usn", usn)
                print(f"[+] Filled USN: {usn}")

                # Capture captcha image element (document.querySelector("#captcha"))
                page.wait_for_selector("#captcha", timeout=15000)
                captcha_elem = page.locator("#captcha")
                captcha_image_path = os.path.join("results", f"captcha_{usn}.png")
                captcha_elem.screenshot(path=captcha_image_path)
                print(f"[+] Saved CAPTCHA image to {captcha_image_path}")

                # Pass image path to extract_text_from_image_with_antigravity and print result
                extracted_captcha = extract_text_from_image_with_antigravity(captcha_image_path)
                print(f"[+] Extracted CAPTCHA text: {extracted_captcha}")

                # Prompt user for captcha in terminal
                print("\n>>> ACTION REQUIRED <<<")
                print("1. Enter the Security Code (CAPTCHA) in the open browser.")
                print("2. Click 'Result'.")
                print("Waiting for results table to load...")

                # Auto-focus the captcha box for convenience
                page.focus("#securityCode")

                # Wait for results or summary card to render
                page.wait_for_selector("table, .cn-result-card", timeout=120000)
                print("[+] Results loaded!")
                page.wait_for_timeout(1000)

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

            except Exception as e:
                print(f"[-] Error processing {usn}: {e}")

            if idx < len(usn_list):
                print("\nProceeding to next USN in 2 seconds...")
                time.sleep(2)

        print("\n[*] Finished processing all USNs. Closing browser session.")
        browser.close()

if __name__ == "__main__":
    scrape_marks()
