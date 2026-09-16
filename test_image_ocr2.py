import ddddocr

def test_models(img_path):
    with open(img_path, 'rb') as f:
        img_bytes = f.read()

    print("--- Default Model ---")
    ocr1 = ddddocr.DdddOcr(show_ad=False)
    print(f"Default: {ocr1.classification(img_bytes)}")
    ocr1.set_ranges("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
    print(f"Default with ranges: {ocr1.classification(img_bytes)}")

    print("--- Beta Model ---")
    ocr2 = ddddocr.DdddOcr(show_ad=False, beta=True)
    print(f"Beta: {ocr2.classification(img_bytes)}")
    ocr2.set_ranges("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
    print(f"Beta with ranges: {ocr2.classification(img_bytes)}")

    print("--- Old Model ---")
    ocr3 = ddddocr.DdddOcr(show_ad=False, old=True)
    print(f"Old: {ocr3.classification(img_bytes)}")
    ocr3.set_ranges("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
    print(f"Old with ranges: {ocr3.classification(img_bytes)}")

test_models("results/img_1RN23CI093.png")
