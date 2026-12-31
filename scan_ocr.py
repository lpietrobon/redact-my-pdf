"""Page-local OCR. Only the cleaned raster contributes to a rebuilt page."""
from pathlib import Path

import pymupdf as pdf

DPI = 300
PAD = 2  # PDF points beyond OCR glyph boxes, to include faint stroke edges.


def recognize(pix, number):
    try:
        data = pdf.get_tessdata()
        if not data or not (Path(data) / "eng.traineddata").is_file():
            raise ValueError("Missing English language data")
        return pdf.open(stream=pix.pdfocr_tobytes(tessdata=data), filetype="pdf")
    except Exception as error:
        raise ValueError(
            f"Page {number+1}: OCR failed. Check Tesseract and English tessdata "
            "(macOS: brew install tesseract). Output was not written."
        ) from error


def replace_page(doc, index, replacement):
    # Structural edits invalidate page handles. Callers must reload by index.
    doc.insert_pdf(replacement, start_at=index)
    doc.delete_page(index + 1)


def prepare(doc):
    """Run before document-wide phone discovery, even on previously OCRed scans."""
    scanned = set()
    for index in range(len(doc)):
        page = doc[index]
        bounds = page.rect * page.derotation_matrix
        images = page.get_image_info()
        coverage = sum((pdf.Rect(i["bbox"]) & bounds).get_area() for i in images)
        has_text = bool(page.get_text().strip())
        if has_text and coverage < .6 * bounds.get_area():
            if images:
                print("Image content requires visual review on page", index+1)
            continue

        pix = page.get_pixmap(dpi=DPI, alpha=False, annots=False)
        if pix.is_unicolor and pix.pixel(0, 0) == (255, 255, 255):
            with pdf.open() as blank:
                blank.new_page(width=page.rect.width, height=page.rect.height)
                replace_page(doc, index, blank)
            print("Blank page", index+1)
            continue

        print("Page", index+1, "local OCR — review all sensitive fields manually")
        with recognize(pix, index) as work:
            if not any(c.isalnum() for c in work[0].get_text()):
                raise ValueError(f"Page {index+1}: no usable OCR text. Review manually.")
            replace_page(doc, index, work)
        scanned.add(index)
    return scanned


def rebuild(doc, index, boxes, detect, amounts):
    """Use subsequent OCR only for detection so untouched text stays stable."""
    page = doc[index]
    images = page.get_images()
    if len(images) != 1:
        raise ValueError(f"Page {index+1}: unexpected OCR image layout")
    pix = pdf.Pixmap(doc, images[0][0])
    pix.set_dpi(DPI, DPI)
    transform = page.rect.torect(pdf.Rect(pix.irect))
    protected = [box for locations in amounts.values() for box in locations]

    def erase(regions):
        for box, _ in regions:
            region = ((box + (-PAD, -PAD, PAD, PAD)) * transform).irect & pix.irect
            if region.is_empty:
                raise ValueError(f"Page {index+1}: invalid OCR region")
            for amount in protected:
                overlap = region & (amount * transform).irect
                if not overlap.is_empty and set(pix.color_count(clip=overlap, colors=True)) != {b"\xff\xff\xff"}:
                    raise ValueError(f"Page {index+1}: OCR redaction overlaps a dollar amount "
                                     f"at {amount.x0:.0f}, {amount.y0:.0f} pt. Review manually.")
            if not pix.set_rect(region, (255, 255, 255)):
                raise ValueError(f"Page {index+1}: could not erase OCR region")

    erase(boxes)
    for attempt in range(2):
        with recognize(pix, index) as check:
            extra = detect(check[0])
        if not extra:
            break
        if attempt:
            raise ValueError(f"Page {index+1}: remaining matches after OCR retry. Review manually.")
        print("Page", index+1, "additional OCR regions", len(extra), "— review manually")
        erase(extra)
        boxes.extend(extra)

    # This page came from our first OCR pass, never the input's hidden text.
    # Drop the whole image and matched text, then embed only the erased raster.
    for box, _ in boxes:
        page.add_redact_annot(box, fill=False)
    page.apply_redactions(images=pdf.PDF_REDACT_IMAGE_REMOVE, graphics=0)
    if page.get_images() or page.get_image_info():
        raise ValueError(f"Page {index+1}: original OCR raster still present")
    page.insert_image(page.rect, pixmap=pix, overlay=False)
    for box, _ in boxes:
        page.draw_rect(box, color=None, fill=(0, 0, 0))
    return page


def known_id_boxes(page, known):
    """Correct common OCR confusions only when the entire ID is already known."""
    substitutions = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1"})
    for word in page.get_text("words"):
        raw = word[4].replace("-", "")
        if len(raw) != 9:
            continue
        digits = raw.translate(substitutions)
        if digits in known and sum(a != b for a, b in zip(raw, digits)) == 1:
            yield pdf.Rect(word[:4]), known[digits]


def verify_erasure(page, boxes):
    """Inspect the underlying saved image, without any visible overlays."""
    images = page.get_images()
    if len(images) != 1 or images[0][1]:
        raise ValueError(f"Page {page.number+1}: unexpected saved raster or mask")
    pix = pdf.Pixmap(page.parent, images[0][0])
    transform = page.rect.torect(pdf.Rect(pix.irect))
    for box in boxes:
        region = ((box + (-PAD, -PAD, PAD, PAD)) * transform).irect & pix.irect
        if region.is_empty or set(pix.color_count(clip=region, colors=True)) != {b"\xff\xff\xff"}:
            raise ValueError(f"Page {page.number+1}: underlying scan was not fully erased")
