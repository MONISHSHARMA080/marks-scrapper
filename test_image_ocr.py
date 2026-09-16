import ddddocr
import sys

def test(img_path):
    ocr = ddddocr.DdddOcr(show_ad=False)
    ocr.set_ranges("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
    
    with open(img_path, 'rb') as f:
        res = ocr.classification(f.read())
        print(f"Custom Ranges Result: {res}")
        
    ocr2 = ddddocr.DdddOcr(show_ad=False)
    with open(img_path, 'rb') as f:
        res2 = ocr2.classification(f.read())
        print(f"Default Result: {res2}")

test("results/img_1RN23CI093.png")
