from playwright.sync_api import sync_playwright

def test():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(ignore_https_errors=True)
        page = context.new_page()
        page.goto("https://rnsit-results.contineo.in", wait_until="domcontentloaded")
        tables = page.locator("table").count()
        cards = page.locator(".cn-result-card").count()
        print(f"Tables on main page: {tables}")
        print(f"Result cards on main page: {cards}")
        browser.close()

if __name__ == "__main__":
    test()
