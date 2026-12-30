"""Local PDF review and redaction. Python 3.11+."""
import argparse
from collections import Counter
from pathlib import Path
import re
import tomllib

import pymupdf as pdf

AUTO = [
    r"\d{3}[-. ]\d{2}[-. ]\d{4}", r"\d{9}", r"\d{2}-\d{7}",
    r"[\w.+-]+@[\w.-]+\.\w+", r"(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]\d{4}",
    r"(?:account|routing|acct|ip pin) *(?:number|no\.?)? *[:#]? *\d{4,17}",
    r"(?:dob|date of birth) *:? *\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}",
    r"P\d{8}", r"(?:[x*]{3}[- ]?[x*]{2}|[x*]{4})[- ]?\d{4}",
]
STREETS = "street:st road:rd drive:dr avenue:ave boulevard:blvd lane:ln court:ct apartment:apt".split()


def patterns(config):
    if config.keys() - {"person", "phrases", "addresses", "identifiers"}:
        raise ValueError("Unknown rules key")
    for key in ("identifiers", "addresses"):
        values = config.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise ValueError("Expected a list of strings")
    rules = AUTO.copy()

    def add(values):
        if not isinstance(values, list):
            raise ValueError("Expected a list")
        for value in values:
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Expected nonempty strings")
            rules.append(re.escape(" ".join(value.split())))

    add(config.get("phrases", []))
    for person in config.get("person", []):
        if person.keys() - {"first","last","middle","aliases","initials","standalone"}:
            raise ValueError("Unknown person key")
        first, last = person["first"].strip(), person["last"].strip()
        middle = person.get("middle", "").strip()
        if not first or not last:
            raise ValueError("Missing name")
        names = [first]
        if middle:
            names += [first+" "+m for m in (middle, middle[0], middle[0]+".")]
        if person.get("initials", True):
            names += [first[0], first[0]+"."]
        for given in names:
            add([given+" "+last, last+", "+given, last+" "+given])
        add(person.get("aliases", []))
        if person.get("standalone"):
            add([first, last])
    for address in config.get("addresses", []):
        parts = []
        for word in address.replace(",", " ").split():
            forms = next((s.split(":") for s in STREETS
                          if word.lower().rstrip(".") in s.split(":")), None)
            parts.append("(?:"+"|".join(forms)+r")\.?" if forms else re.escape(word))
        if not parts:
            raise ValueError("Empty address")
        rules.append(r",? ".join(parts))
    for value in config.get("identifiers", []):
        digits = re.sub(r"[ .-]", "", value)
        if not digits.isdigit() or len(digits)<4:
            raise ValueError("Use at least four digits")
        rules.append(r"[ .-]?".join(digits))
    return [re.compile(r"(?<!\w)(?:"+r+ r")(?!\w)", re.I) for r in rules]


def locate(page, rules):
    boxes = []
    singles = []
    for block in page.get_text("rawdict", flags=pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            chars = [c for span in line["spans"] for c in span["chars"]]
            text, coords = "", []
            for c in chars:
                ch = c["c"]
                if ch.isspace():
                    if text.endswith(" "):
                        continue
                    ch = " "
                text += ch
                coords.append(pdf.Rect(c["bbox"]))
            for rule in rules:
                for m in rule.finditer(text):
                    rect = pdf.Rect()
                    for box in coords[m.start():m.end()]:
                        rect |= box
                    boxes.append(rect)
    for word in page.get_text("words"):
        if re.fullmatch(r"\d", word[4]):
            singles.append(pdf.Rect(word[:4]))
    for start in singles:
        row = sorted((b for b in singles if abs(b.y0-start.y0)<2 and b.x0>=start.x0),
                     key=lambda b:b.x0)[:9]
        if len(row)==9 and all(0<=b.x0-a.x1<25 for a,b in zip(row,row[1:])):
            boxes.extend(row)
    merged = []
    for box in boxes:
        for old in merged[:]:
            if box.intersects(old):
                box |= old
                merged.remove(old)
        merged.append(box)
    return merged


def amounts(page):
    return Counter(re.findall(r"\$\s*[\d,]+(?:\.\d{2})?", page.get_text()))


def run(source, output, rules, preview=False):
    pdf.TOOLS.set_small_glyph_heights(True)
    with pdf.open(source) as doc, pdf.open() as clean:
        if doc.needs_pass:
            raise ValueError("Encrypted input")
        doc.bake(annots=False, widgets=True)
        expected = []
        for page in doc:
            if not page.get_text().strip():
                raise ValueError(f"Page {page.number+1} needs manual review or OCR")
            if page.get_image_info():
                print("Image content requires visual review on page", page.number+1)
            expected.append(amounts(page))
            boxes = locate(page, rules)
            print("Page", page.number+1, "regions", len(boxes))
            for box in boxes:
                if preview:
                    page.add_rect_annot(box).update()
                else:
                    page.add_redact_annot(box, fill=(0,0,0))
            if boxes and not preview:
                page.apply_redactions(images=2, graphics=2)
        if preview:
            data = doc.tobytes()
        else:
            clean.insert_pdf(doc, links=False, annots=False, widgets=False)
            data = clean.tobytes(garbage=4, deflate=True)
            with pdf.open(stream=data, filetype="pdf") as check:
                for page, before in zip(check, expected, strict=True):
                    if locate(page, rules) or before != amounts(page):
                        raise ValueError(f"Remaining match or changed dollar amount on page {page.number+1}")
    with output.open("xb") as f:
        f.write(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["preview", "apply"])
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rules", type=Path)
    parser.add_argument("--terms", type=Path)
    args = parser.parse_args()
    config = tomllib.loads(args.rules.read_text("utf8")) if args.rules else {}
    if args.terms:
        config.setdefault("phrases", []).extend(
            s.strip() for s in args.terms.read_text("utf8").splitlines()
            if s.strip() and not s.lstrip().startswith("#"))
    run(args.source, args.output, patterns(config), args.mode=="preview")
