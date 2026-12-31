"""Local PDF review and redaction. Python 3.11+."""
import argparse
from datetime import date
from tempfile import NamedTemporaryFile
from collections import Counter, defaultdict
from pathlib import Path
import re
import tomllib

import pymupdf as pdf
import scan_ocr

# A suffix alone could be wages, a year or an account. Require a mask or SSN label.
MASK = r"[x*•●✱∗＊]"
MASK_GAP = r"[ ._–—−-]{0,4}"
MASKED_SSN = rf"(?:{MASK}{MASK_GAP}){{5}}"
LABELED_SUFFIX = r"(?:SSN|social security number) *[:#]? *#? *"
AUTO = [
    MASKED_SSN + r"\d{4}", LABELED_SUFFIX + r"\d{4}",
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


def bounded(pattern):
    return rf"(?<!\w)(?:{pattern})(?!\w)"


def document_rules(doc, config, labels, known):
    rules = patterns(config, labels, known)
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


def patterns(config, labels, known):
    if config.keys() - {"person", "replacement", "phrases", "addresses", "identifiers", "account_numbers", "phones", "birth_dates"}:
        raise ValueError("Unknown rules key")
    for key in ("identifiers", "addresses", "account_numbers", "phones", "birth_dates"):
        values = config.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise ValueError("Expected a list of strings")
    rules = AUTO.copy()

    def tagged(pattern, label):
        rules.append(pattern)
        if label:
            labels[bounded(pattern)].add(label)

    def add(values, label=None):
        if not isinstance(values, list):
            raise ValueError("Expected a list")
        for value in values:
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Expected nonempty strings")
            tagged(re.escape(" ".join(value.split())), label)

    add(config.get("phrases", []))
    addresses = [(v, "Address") for v in config.get("addresses", [])]
    dates = [(v, None) for v in config.get("birth_dates", [])]  # Legacy top-level dates
    for person in config.get("person", []):
        if person.keys() - {"first","last","middle","aliases","initials","standalone","split_fields","dob","pseudonym","ssn","addresses"}:
            raise ValueError("Unknown person key")
        first, last = person["first"].strip(), person["last"].strip()
        middle = person.get("middle", "").strip()
        if not first or not last:
            raise ValueError("Missing name")
        prefix = person.get("pseudonym", "Unknown")
        personal = person.get("addresses", [])
        if not isinstance(personal, list) or not all(isinstance(v, str) for v in personal):
            raise ValueError("Expected a list of address strings")
        addresses.extend((v, prefix+"-Address") for v in personal)
        if "dob" in person:
            dates.append((person["dob"], prefix+"-DOB"))
        if "ssn" in person:
            digits = re.sub(r"[ .-]", "", str(person["ssn"]))
            if not re.fullmatch(r"[0-9]{9}", digits):
                raise ValueError("Expected a nine-digit SSN")
            known[digits].add(prefix+"-SSN")
            for pattern in (MASKED_SSN, LABELED_SUFFIX):
                tagged(pattern + digits[-4:], prefix+"-SSN")
            tagged(r"[ .-]?".join(digits), prefix+"-SSN")
        names = [first]
        if middle:
            names += [first+" "+m for m in (middle, middle[0], middle[0]+".")]
        if person.get("initials", True):
            names += [first[0], first[0]+"."]
        for given in names:
            add([given+" "+last, last+", "+given, last+" "+given], prefix+"-FullName")
        add(person.get("aliases", []), prefix+"-FullName")
        for value, field in [(first, "First"), (last, "Last"), (middle, "Middle")]:
            if not value:
                continue
            if person.get("standalone"):
                add([value], prefix+"-"+field)
            elif person.get("split_fields", True):
                tagged(r"^ *" + re.escape(value) + r" *$", prefix+"-"+field)
    for entry in config.get("replacement", []):
        if set(entry) != {"label", "values"}:
            raise ValueError("Each replacement needs label and values")
        add(entry["values"], entry["label"])
    for value, label in dates:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)):
            raise ValueError("Use YYYY-MM-DD for dob")
        dob = date.fromisoformat(str(value))
        month, day = f"0?{dob.month}", f"0?{dob.day}"
        tagged(rf"(?:{month}[/.-]{day}[/.-](?:{dob.year}|{dob.year%100:02d})|{dob.isoformat()})", label)
    # Keep account_numbers as a compatibility alias.
    for value in config.get("identifiers", []) + config.get("account_numbers", []):
        compact = re.sub(r"[ .-]", "", value)
        if not re.fullmatch(r"[a-zA-Z0-9]{4,}", compact):
            raise ValueError("Expected at least four identifier characters")
        if re.fullmatch(r"[0-9]{9}", compact):
            known.setdefault(compact, set())
        rules.append(r"[ .-]?".join(compact))
    for address, label in addresses:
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
            tagged(base + r"(?:,? " + parts[-1] + r"|(?= *($|,)))", label)
        else:
            tagged(r",? ".join(parts), label)
    return [re.compile(bounded(r), re.I) for r in dict.fromkeys(rules)]


def split_ssns(page, words, known):
    """Join adjacent 3-2-4 fields by position, never by PDF stream order."""
    headings = None
    for first in words:
        masked = re.fullmatch(MASK+"{3}", first[4], re.I)
        if not masked and not re.fullmatch(r"[0-9]{3}", first[4]):
            continue
        # Keep intervening words in the row so we cannot jump across other fields.
        row = sorted((w for w in words if w[0] >= first[2] and
                      abs((w[1]+w[3]) - (first[1]+first[3])) <= 6
                      and w[4] not in {"-", "–"}), key=lambda w: w[0])
        if len(row) < 2:
            continue
        middle, last = row[:2]
        if not (re.fullmatch((MASK if masked else "[0-9]")+"{2}", middle[4], re.I) and
                re.fullmatch(r"[0-9]{4}", last[4])):
            continue
        if not (middle[0]-first[2] <= 45 and 0 <= last[0]-middle[2] <= 45):
            continue
        digits = first[4] + middle[4] + last[4]
        box = pdf.Rect(first[:4]) | pdf.Rect(middle[:4]) | pdf.Rect(last[:4])
        if masked:
            yield box, {owner for ssn, owners in known.items()
                        if ssn.endswith(last[4]) for owner in owners}
            continue
        if digits not in known:
            # Tax tables can also have 3, 2 and 4 digit columns. Require a
            # field heading directly above or a label immediately to the left.
            if headings is None:
                headings = [r for term in ("social security number", "SSN")
                            for r in page.search_for(term)]
            if not any(
                (h.x0 < box.x1 and h.x1 > box.x0 and -2 <= box.y0-h.y1 <= 18)
                or (0 <= box.x0-h.x1 <= 24 and h.y0 < box.y1 and h.y1 > box.y0)
                for h in headings
            ):
                continue
        yield box, known.get(digits, set())


def locate(page, rules, labels=None, known=None, scanned=False):
    labels = labels or {}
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
                    boxes.append((rect, labels.get(rule.pattern, set())))
    words = page.get_text("words")
    if scanned and known:
        for rect, owners in scan_ocr.known_id_boxes(page, known):
            boxes.append((rect, owners if labels else set()))
    for rect, owners in split_ssns(page, words, known or {}):
        boxes.append((rect, owners if labels else set()))
    for word in words:
        if re.fullmatch(r"\d", word[4]):
            singles.append(pdf.Rect(word[:4]))
    for start in singles:
        row = sorted((b for b in singles if abs(b.y0-start.y0)<2 and b.x0>=start.x0),
                     key=lambda b:b.x0)[:9]
        if len(row)==9 and all(0<=b.x0-a.x1<25 for a,b in zip(row,row[1:])):
            boxes.extend((b, set()) for b in row)
    # Prefer the complete name to its component words. Ties never
    # assign an ambiguous value to one of several possible people.
    merged = []
    for box, candidates in boxes:
        hits = [(pdf.Rect(box), candidates)] if candidates else []
        for old in merged[:]:
            if box.intersects(old[0]):
                box |= old[0]
                hits.extend(old[1])
                merged.remove(old)
        merged.append((box, hits))
    result = []
    for box, hits in merged:
        choices = {label for rect, names in hits for label in names
                   if not any(rect != other and rect in other for other, _ in hits)}
        if len(choices) > 1:
            choices.discard("Address")  # Prefer specific personal or custom mappings.
        if len(choices) > 1:
            fields = {name.rsplit("-", 1)[-1] for name in choices}
            label = "Shared-" + (fields.pop() if len(fields) == 1 else "Value")
        else:
            label = next(iter(choices), None)
        result.append((box, label))
    return result


def validate_labels(config):
    seen = set()
    for item, key in ([(p, "pseudonym") for p in config.get("person", [])] +
                      [(r, "label") for r in config.get("replacement", [])]):
        name = item.get(key)
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,31}", name):
            raise ValueError(f"Supply a short ASCII {key} for every entry")
        if name.lower() in seen or name.lower() in {"shared", "unknown"}:
            raise ValueError("Duplicate or reserved pseudonym or label")
        seen.add(name.lower())


def write_label(page, rect, label):
    font = pdf.Font("helv")
    width = font.text_length(label, fontsize=1)
    size = min(11, max(6, rect.width / width), rect.height / (font.ascender - font.descender))
    scale = min(1, rect.width / (width * size))
    if size < 4 or scale < 0.55:
        print("Page", page.number+1, "label too small, blacked out instead")
        return False
    point = pdf.Point(rect.x0, rect.y0 + size * font.ascender)
    page.insert_text(point, label, fontsize=size, color=(1, 1, 1),
                     morph=(point, pdf.Matrix(scale, 1)))
    return True


def amounts(page):
    """Collect dollar amounts with positions, allowing separate aligned form fields."""
    found = defaultdict(list)
    pending = None
    flags = pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES
    # Tight redaction boxes hide the extreme font heights we need to detect here.
    small = pdf.TOOLS.set_small_glyph_heights()
    try:
        pdf.TOOLS.set_small_glyph_heights(False)
        blocks = page.get_text("rawdict", flags=flags)["blocks"]
    finally:
        pdf.TOOLS.set_small_glyph_heights(small)
    for block in blocks:
        for line in block.get("lines", []):
            chars = [c for span in line["spans"] for c in span["chars"]]
            text = "".join(c["c"] for c in chars)
            if not text.strip():
                continue
            if pending:
                # A PDF line break may separate columns or entirely unrelated rows.
                first = chars[len(text) - len(text.lstrip())]
                x, y = first["origin"]
                sx, sy = pending["origin"]
                symbol = pdf.Rect(pending["bbox"])
                height = min(symbol.height, 3 * symbol.width)
                if x > sx and abs(y - sy) <= 0.4 * height:
                    chars.insert(0, pending)
                    text = "$" + text
            pending = None
            for match in re.finditer(r"\$\s*([0-9][0-9,]*(?:\.\d{2})?)", text):
                start = pdf.Rect(chars[match.start()]["bbox"])
                end = pdf.Rect(chars[match.end()-1]["bbox"])
                box = start | end
                # Some tax-form fonts decode prose as "$14" in a 15 × 160 pt box.
                # Ignore those implausibly tall horizontal matches only for amount checks.
                if abs(line["dir"][1]) < 0.01 and box.height > 3 * box.width:
                    continue
                found[match[1]].append(box)
            if text.rstrip().endswith("$"):
                pending = chars[len(text.rstrip())-1]
    return found


def position(page, box):
    center = (box.tl + box.br) / 2 * page.rotation_matrix
    return (f"{100 * center.x / page.rect.width:.0f}% from left, "
            f"{100 * center.y / page.rect.height:.0f}% from top")


def verify_page(page, before, rules, tokens, label_boxes, known=None, scanned=False):
    """Report both failures without exposing text, amounts or configured rules."""
    issues = []
    for token, count in tokens.items():
        if page.get_text().count(token) < count:
            issues.append("Missing replacement")
            break
    remaining = locate(page, rules, known=known, scanned=scanned)
    for box, _ in remaining[:5]:
        overlap = any(box.intersects(rect) for rect in label_boxes)
        kind = "Remaining match overlapping a replacement" if overlap else "Remaining match"
        issues.append(f"{kind} at {position(page, box)}")
    if len(remaining) > 5:
        issues.append(f"{len(remaining)-5} more matching regions")
    after = amounts(page)
    original = Counter({k: len(v) for k, v in before.items()})
    current = Counter({k: len(v) for k, v in after.items()})
    if original != current:
        removed, added = original - current, current - original
        # Inspect every occurrence of repeated values, since we cannot tell
        # which occurrence disappeared from the text layer.
        candidates = [(kind, box)
                      for kind, diff, locations in (("Original", removed, before),
                                                    ("Output", added, after))
                      for key in diff for box in locations[key]]
        issues.append(f"Dollar amount check failed ({removed.total()} missing, "
                      f"{added.total()} new in extracted text)")
        for kind, box in candidates[:5]:
            issues.append(f"{kind} amount candidate at {position(page, box)} "
                          f"({box.width:.1f} x {box.height:.1f} pt)")
    if issues:
        raise ValueError(f"PDF page {page.number+1}: " + " | ".join(issues) +
                         ". Output was not written.")


def recipient_tin_fields(page, known, pseudonymize):
    """Protect the field even when OCR omits the mask or the entire value."""
    words = page.get_text("words")
    for w in words:
        if re.sub("[^a-z]", "", w[4].lower()) not in {"recipient", "recipients"}:
            continue
        row = sorted((v for v in words if v[0] >= w[2]-1 and
                      abs(v[3]-w[3]) <= 3), key=lambda v: v[0])
        if not row or row[0][0]-w[2] > 14 or row[0][4].upper().rstrip(":#") != "TIN":
            continue
        heading = pdf.Rect(w[:4]) | pdf.Rect(row[0][:4])
        scale = min(1.3, max(.8, heading.width / 64))
        # A standalone heading marks a box below. Inline forms put a value
        # immediately after TIN. Stop before the next column in either case.
        x = max(0, heading.x0 - 2)
        top = heading.y1 + 1
        right = x + 96 * scale
        if len(row) > 1:
            nxt = row[1]
            if nxt[0] - heading.x1 < 16 and re.search(r"[0-9*xX•#]", nxt[4]):
                x = heading.x1 + 1
                top = heading.y0 - 2
                right = x + 96 * scale
            else:
                right = min(right, nxt[0] - 3)
        bottom = heading.y1 + (3 if x > heading.x1 else 24 * scale)
        box = pdf.Rect(x, top, right, bottom) & (page.rect * page.derotation_matrix)
        if box.is_empty:
            continue
        values = sorted((v for v in words if box.contains(pdf.Point(
            (v[0]+v[2])/2, (v[1]+v[3])/2))), key=lambda v: v[0])
        digits = re.sub(r"[^0-9]", "", "".join(v[4] for v in values))
        owners = set()
        if len(digits) in (4, 9):
            for ssn, names in known.items():
                if ssn.endswith(digits):
                    owners.update(names)
        label = None
        if pseudonymize and owners:
            label = next(iter(owners)) if len(owners) == 1 else "Shared-SSN"
        print(f"Page {page.number+1}: Recipient TIN field at {position(page, box)}. Check coverage.")
        yield box, label


def form8879_fields(page, pseudonymize):
    """Use printed anchors so cursive glyphs need not decode as names."""
    words = page.get_text("words")
    width, height = page.cropbox.width, page.cropbox.height
    if not any(w[4] == "8879" and w[1] < height * .15 for w in words):
        return []
    if not page.search_for("Signature Authorization") and not page.search_for("Your signature"):
        print("Page", page.number+1, "possible Form 8879: check signatures and PINs manually")
        return []

    fields = []
    detected = set()
    scale = width / 612

    def add(box, label):
        # Cover blank-looking fields too, but never imply a blank form was signed.
        has_text = any(box.contains(pdf.Point((w[0]+w[2])/2, (w[1]+w[3])/2)) and any(c.isalnum() for c in w[4])
                       for w in words)
        detected.add(label)
        fields.append((box, label if pseudonymize and has_text else None))

    for word in words:
        x, y, right, bottom, value = word[:5]
        if y < height * .45 or x > width * .25:
            continue
        row = [w for w in words if abs(w[1] - y) < 4 * scale]
        left = [w[4].lower() for w in row if w[0] < x]
        if "your" in left or any(t.startswith("taxpayer") for t in left):
            role = "Taxpayer"
        elif any(t.startswith("spouse") for t in left):
            role = "Spouse"
        elif any(t.startswith("ero") for t in left):
            role = "ERO"
        else:
            continue
        if value.lower() == "signature":
            dates = [w[0] for w in row if w[4].lower() == "date" and w[0] > width * .45]
            if dates:
                add(pdf.Rect(right + scale, y - 16*scale, min(dates) - 2*scale,
                             bottom + 2*scale), role + "-Signature")
        elif value.upper().startswith("EFIN/PIN"):
            add(pdf.Rect(.655*width, y - 10*scale, .95*width, bottom + 2*scale), "ERO-PIN")
        elif value.upper().rstrip(":") == "PIN":
            # Older forms put the boxes above "Enter five digits". Newer
            # forms put them to the right of "(five digits, not all zeros)".
            for w in words:
                if not (0 < w[1]-y < 40*scale and w[0] > .65*width):
                    continue
                if w[4].lower() == "enter" and w[0] > .73*width:
                    add(pdf.Rect(w[0]-5*scale, w[1]-22*scale, w[0]+72*scale,
                                 w[1]-scale), role + "-PIN")
                    break
                if w[4].lower().startswith("zeros)"):
                    add(pdf.Rect(w[2]+scale, w[1]-5*scale, .95*width,
                                 w[1]+17*scale), role + "-PIN")
                    break
    if not {"Taxpayer-Signature", "Spouse-Signature", "Taxpayer-PIN", "Spouse-PIN"} <= detected:
        print("Page", page.number+1, "review Form 8879 manually: incomplete field detection")
    return fields


def run(source, output, config, preview=False, overwrite=False, pseudonymize=False):
    if source.resolve() == output.resolve() or (output.exists() and source.samefile(output)):
        raise ValueError("Output cannot replace the source")
    if output.exists() and not overwrite:
        raise FileExistsError(f"{output} exists. Use --overwrite to replace it.")
    pdf.TOOLS.set_small_glyph_heights(True)
    with pdf.open(source) as doc, pdf.open() as clean:
        if doc.needs_pass:
            raise ValueError("Encrypted input")
        doc.bake(annots=False, widgets=True)
        if pseudonymize:
            validate_labels(config)
        scanned = scan_ocr.prepare(doc)
        labels = defaultdict(set)
        known = defaultdict(set)
        rules = document_rules(doc, config, labels, known)
        def detect_scan(scan):
            return locate(scan, rules, labels if pseudonymize else None, known, scanned=True)

        erased = {}
        inserted = []
        outline_only = preview and not pseudonymize
        expected = []
        for index in range(len(doc)):
            page = doc[index]
            expected.append(amounts(page))
            boxes = locate(page, rules, labels if pseudonymize else None, known, index in scanned)
            fields = form8879_fields(page, pseudonymize)
            fields.extend(recipient_tin_fields(page, known, pseudonymize))
            for field, token in fields:
                boxes = [(box, name) for box, name in boxes if not field.contains(box)]
                boxes.append((field, token))
            print("Page", page.number+1, "regions", len(boxes))
            if outline_only:
                for box, _ in boxes:
                    page.add_rect_annot(box).update()
            elif index in scanned and boxes:
                page = scan_ocr.rebuild(doc, index, boxes, detect_scan, expected[-1])
                erased[index] = [box for box, _ in boxes]
            elif boxes:
                for box, _ in boxes:
                    page.add_redact_annot(box, fill=(0,0,0))
                page.apply_redactions(images=2, graphics=2)
            tokens = Counter()
            label_boxes = []
            for box, label in boxes:
                if label and write_label(page, box, label):
                    tokens[label] += 1
                    label_boxes.append(box)
                if preview and pseudonymize:
                    page.draw_rect(box, color=(1, 0, 0), width=0.5)
            inserted.append((tokens, label_boxes))
        if outline_only:
            data = doc.tobytes()
        else:
            clean.insert_pdf(doc, links=False, annots=False, widgets=False)
            data = clean.tobytes(garbage=4, deflate=True)
            with pdf.open(stream=data, filetype="pdf") as check:
                for page, before in zip(check, expected, strict=True):
                    if page.number in erased:
                        scan_ocr.verify_erasure(page, erased[page.number])
                    verify_page(page, before, rules, *inserted[page.number], known, page.number in scanned)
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
    parser.add_argument("mode", choices=["blackout", "pseudonymize"])
    parser.add_argument("--preview", action="store_true", help="Review marked regions in a separate PDF")
    parser.add_argument("source", type=Path)
    parser.add_argument("legacy_output", nargs="?", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("-o", "--output", type=Path, help="Override the default path under output/")
    parser.add_argument("--overwrite", action="store_true", help="Replace existing output")
    parser.add_argument("--rules", type=Path)
    parser.add_argument("--terms", type=Path)
    args = parser.parse_args(argv)
    if args.output and args.legacy_output:
        parser.error("Specify output only once")
    directory = Path("output")
    if args.preview:
        directory /= "preview"
    if args.mode == "pseudonymize":
        directory /= "pseudonymize"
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
        pseudo = args.mode == "pseudonymize"
        if pseudo and not (config.get("person") or config.get("replacement")):
            parser.error("Pseudonymization requires --rules with person or replacement entries")
        run(args.source, output, config, args.preview, args.overwrite, pseudo)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
