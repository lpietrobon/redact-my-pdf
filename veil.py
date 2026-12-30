"""Local PDF review and redaction. Python 3.11+."""
import argparse
from datetime import date
from tempfile import NamedTemporaryFile
from collections import Counter
from pathlib import Path
import re
import tomllib

import pymupdf as pdf

AUTO = [
    r"\d{3}[-. ]\d{2}[-. ]\d{4}", r"\d{9}", r"\d{2}-\d{7}",
    r"[\w.+-]+@[\w.-]+\.\w+",
    r"(?:account|routing|acct|ip pin) *(?:number|no\.?)? *[:#]? *\d{4,17}",
    r"(?:d\.?o\.?b\.?|date of birth|birth date) *:? *\d{1,2}[/.-]\d{1,2}[/.-](?:\d{4}|\d{2})",
    r"P\d{8}", r"(?:[x*]{3}[- ]?[x*]{2}|[x*]{4})[- ]?\d{4}",
]
STREETS = "street:st road:rd drive:dr avenue:ave boulevard:blvd lane:ln court:ct apartment:apt".split()


PHONE = re.compile(
    r"(?<!\w)(?:\+?1[ .-]?)?(?:\((\d{3})\) *|(\d{3})[ .-]?)"
    r"(\d{3})[ .-](\d{4})(?!\w)"
)
TOLL_FREE = {"800", "833", "844", "855", "866", "877", "888"}


def document_rules(doc, config):
    rules = patterns(config)
    numbers = set()
    for page in doc:
        for match in PHONE.finditer(page.get_text()):
            area, plain, exchange, line = match.groups()
            area = area or plain
            if area not in TOLL_FREE:
                numbers.add(area + exchange + line)
    for value in config.get("phones", []):
        digits = re.sub(r"[+(). -]", "", value)
        if not re.fullmatch(r"1?\d{10}", digits):
            raise ValueError("Expected a US phone number")
        numbers.add(digits[-10:])
    if numbers:
        variants = [rf"(?:\({n[:3]}\)|{n[:3]})[ .-]?{n[3:6]}[ .-]?{n[6:]}"
                    for n in sorted(numbers)]
        rules.append(re.compile(r"(?<![\w$])(?:\+?1[ .-]?)?(?:" +
                                "|".join(variants) + r")(?!\w)"))
    return rules


def patterns(config):
    if config.keys() - {"person", "phrases", "addresses", "identifiers", "account_numbers", "phones", "birth_dates"}:
        raise ValueError("Unknown rules key")
    for key in ("identifiers", "addresses", "account_numbers", "phones", "birth_dates"):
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
    dates = list(config.get("birth_dates", []))  # Legacy top-level dates
    for person in config.get("person", []):
        if person.keys() - {"first","last","middle","aliases","initials","standalone","split_fields","dob"}:
            raise ValueError("Unknown person key")
        first, last = person["first"].strip(), person["last"].strip()
        middle = person.get("middle", "").strip()
        if not first or not last:
            raise ValueError("Missing name")
        if "dob" in person:
            dates.append(person["dob"])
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
        elif person.get("split_fields", True):
            # Separate fields must occupy entire lines, never words in prose.
            for value in (first, last):
                rules.append(r"^ *" + re.escape(value) + r" *$")
    for value in dates:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)):
            raise ValueError("Use YYYY-MM-DD for dob")
        dob = date.fromisoformat(str(value))
        month, day = f"0?{dob.month}", f"0?{dob.day}"
        rules.append(rf"(?:{month}[/.-]{day}[/.-](?:{dob.year}|{dob.year%100:02d})|{dob.isoformat()})")
    # Keep account_numbers as a compatibility alias.
    for value in config.get("identifiers", []) + config.get("account_numbers", []):
        compact = re.sub(r"[ .-]", "", value)
        if not re.fullmatch(r"[a-zA-Z0-9]{4,}", compact):
            raise ValueError("Expected at least four identifier characters")
        rules.append(r"[ .-]?".join(compact))
    for address in config.get("addresses", []):
        parts = []
        words = address.replace(",", " ").split()
        for word in words:
            forms = next((s.split(":") for s in STREETS
                          if word.lower().rstrip(".") in s.split(":")), None)
            parts.append("(?:"+"|".join(forms)+r")\.?" if forms else re.escape(word))
        if not parts:
            raise ValueError("Empty address")
        # Only shorten numbered streets, never a unit or an isolated suffix.
        if (len(words) >= 3 and words[0].isdigit() and forms
                and forms[0] != "apartment"):
            base = r",? ".join(parts[:-1])
            rules.append(base + r"(?:,? " + parts[-1] + r"|(?= *($|,)))")
        else:
            rules.append(r",? ".join(parts))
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


def run(source, output, config, preview=False, overwrite=False):
    if source.resolve() == output.resolve() or (output.exists() and source.samefile(output)):
        raise ValueError("Output cannot replace the source")
    if output.exists() and not overwrite:
        raise FileExistsError(f"{output} exists. Use --overwrite to replace it.")
    pdf.TOOLS.set_small_glyph_heights(True)
    with pdf.open(source) as doc, pdf.open() as clean:
        if doc.needs_pass:
            raise ValueError("Encrypted input")
        doc.bake(annots=False, widgets=True)
        rules = document_rules(doc, config)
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
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.close()
            if overwrite:
                temp.replace(output)
            else:
                output.hardlink_to(temp)
        finally:
            temp.unlink(missing_ok=True)
    print("Saved", output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["preview", "apply"])
    parser.add_argument("source", type=Path)
    parser.add_argument("legacy_output", nargs="?", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("-o", "--output", type=Path, help="Default: output/<name> or output/preview/<name>")
    parser.add_argument("--overwrite", action="store_true", help="Replace existing output")
    parser.add_argument("--rules", type=Path)
    parser.add_argument("--terms", type=Path)
    args = parser.parse_args(argv)
    if args.output and args.legacy_output:
        parser.error("Specify output only once")
    directory = Path("output/preview" if args.mode == "preview" else "output")
    output = args.output or args.legacy_output or directory / args.source.name
    for path in (args.rules, args.terms):
        if path and path.resolve() == output.resolve():
            parser.error("Output cannot replace rules or terms")
    config = tomllib.loads(args.rules.read_text("utf8")) if args.rules else {}
    if args.terms:
        config.setdefault("phrases", []).extend(
            s.strip() for s in args.terms.read_text("utf8").splitlines()
            if s.strip() and not s.lstrip().startswith("#"))
    try:
        run(args.source, output, config, args.mode == "preview", args.overwrite)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
