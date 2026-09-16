import ddddocr

def test(ranges):
    ocr = ddddocr.DdddOcr(show_ad=False)
    try:
        ocr.set_ranges(ranges)
        print(f"Ranges ({ranges}) -> len(ocr.ocr_engine.charset_manager.charset_range): {len(ocr.ocr_engine.charset_manager.charset_range)}")
        print(f"Charset start: {ocr.ocr_engine.charset_manager.charset_range[:10]}")
    except Exception as e:
        print(f"Error: {e}")

test(6)
test("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
