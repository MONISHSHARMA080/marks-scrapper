import asyncio
from playwright.async_api import async_playwright

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        try:
            data = await page.evaluate("""() => {
                const text = "hello\\nworld";
                const lines = text.split('\\n');
                return lines;
            }""")
            print(data)
        except Exception as e:
            print("ERROR:", e)
        await browser.close()

asyncio.run(main())
