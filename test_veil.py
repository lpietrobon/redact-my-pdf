import unittest
from tempfile import TemporaryDirectory
from veil import Path, pdf, main, run, tomllib


class TestVeil(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name)/"in.pdf"
        self.out = self.src.with_name("out.pdf")
        self.rules = tomllib.loads(Path("example.toml").read_text())
        with pdf.open() as d:
            p = d.new_page()
            p.insert_text((50,50), "Mercer, Samantha J.\nSam Mercer\nS. Mercer\n123 Maple St.\n***-**-6789\n$6789.00\nMercer\n123456789")
            for i,c in enumerate("987654321"):
                p.insert_text((50+i*17,250), c)
            d.set_metadata({"author":"Secret"})
            d.embfile_add("secret.xml", b"data")
            d.xref_set_key(d.pdf_catalog(),"AcroForm","<< /XFA (Secret) >>")
            d.save(self.src)

    def test_apply(self):
        run(self.src,self.out,self.rules)
        with pdf.open(self.out) as d:
            self.assertEqual(d[0].get_text().split(), ["$6789.00"])
            self.assertFalse(d.metadata["author"])
            self.assertFalse(d.embfile_names())
            self.assertNotIn("AcroForm",d.xref_get_keys(d.pdf_catalog()))

    def test_preview(self):
        run(self.src,self.out,self.rules,True)
        with pdf.open(self.out) as d:
            self.assertIn("Sam Mercer",d[0].get_text())
            self.assertTrue(list(d[0].annots()))
        with self.assertRaises(FileExistsError):
            run(self.src,self.out,self.rules)

    def test_money(self):
        with self.assertRaises(ValueError):
            run(self.src,self.out,{"phrases":["6789"]})
        self.assertFalse(self.out.exists())

    def extract(self, pages, config=None):
        src = self.src.with_name("cases.pdf")
        with pdf.open() as doc:
            for text in pages:
                doc.new_page().insert_text((50,50), text)
            doc.save(src)
        run(src, self.out, config or {})
        with pdf.open(self.out) as doc:
            return [page.get_text().split() for page in doc]

    def test_split_widgets(self):
        src = self.src.with_name("form.pdf")
        with pdf.open() as doc:
            page = doc.new_page()
            page.insert_text((40,50),"Mercer County")
            for x, value in [(50,"Samantha"),(250,"Mercer")]:
                w = pdf.Widget()
                w.field_type = pdf.PDF_WIDGET_TYPE_TEXT
                w.field_name = str(x)
                w.field_value = value
                w.rect = pdf.Rect(x,100,x+110,120)
                page.add_widget(w)
            doc.save(src)
        run(src,self.out,{"person":[{"first":"Samantha","last":"Mercer"}]})
        with pdf.open(self.out) as doc:
            self.assertEqual(doc[0].get_text().split(),["Mercer","County"])

    def test_cli(self):
        from contextlib import chdir
        with chdir(self.src.parent):
            main(["blackout","--preview","in.pdf"])
            main(["blackout","in.pdf"])
            self.assertTrue(Path("output/preview/in.pdf").exists())
            self.assertTrue(Path("output/in.pdf").exists())
            main(["blackout","in.pdf","--overwrite"])
            main(["blackout","in.pdf","-o","custom.pdf"])
            main(["blackout","in.pdf","custom.pdf","--overwrite"])
            self.assertTrue(Path("custom.pdf").exists())
            with self.assertRaises(ValueError):
                run(self.src,self.src,{},overwrite=True)

    def test_regression_cases(self):
        cases = tomllib.loads(Path("regression_cases.toml").read_text())["case"]
        self.assertTrue(cases)
        for case in cases:
            with self.subTest(case=case["name"]):
                self.out.unlink(missing_ok=True)
                actual = self.extract(case["pages"], case.get("rules"))
                self.assertEqual(actual, [s.split() for s in case["expected"]])

    def test_tokens(self):
        rules = self.src.with_suffix(".toml")
        rules.write_text("""
[[person]]
first = "Samantha"
last = "Mercer"
pseudonym = "Alpha"
ssn = "123-45-6789"
dob = "1985-03-07"
aliases = ["Sam Mercer"]
standalone = true

[[person]]
first = "Robert"
last = "Mercer"
pseudonym = "Bravo"
standalone = true

[[replacement]]
label = "Home"
values = ["123 Maple St"]
""")
        source = self.src.with_name("people.pdf")
        with pdf.open() as doc:
            for _ in range(2):
                page = doc.new_page()
                page.insert_text((30,40), "Samantha Mercer\nSam Mercer\nMercer\nRobert\n"
                                 "Samantha\nDOB: 03/07/1985\n123456789\n123 Maple St\n"
                                 "secret@example.org\n$6789.00")
            doc.save(source)
        for flags in (["--preview"], []):
            main(["pseudonymize", str(source), "--rules", str(rules), "-o",
                  str(self.out), "--overwrite", *flags])
            with pdf.open(self.out) as doc:
                for page in doc:
                    self.assertEqual(page.get_text().split(), ["$6789.00",
                        "Alpha-FullName","Alpha-FullName","Shared-Last","Bravo-First",
                        "Alpha-First","Alpha-DOB","Alpha-SSN","Home"])
        main(["blackout", str(source), "--rules", str(rules), "-o", str(self.out), "--overwrite"])
        with pdf.open(self.out) as doc:
            self.assertEqual(doc[0].get_text().split(), ["$6789.00"])

    def test_invalid_mapping(self):
        for names in [["Alpha", "alpha"], ["Shared"], [""]]:
            people = [dict(first="Jane", last="Smith", pseudonym=n) for n in names]
            with self.assertRaises(ValueError):
                run(self.src,self.out,{"person":people},pseudonymize=True)
        self.assertFalse(self.out.exists())

    def test_narrow_labels(self):
        source = self.src.with_name("short.pdf")
        with pdf.open() as doc:
            doc.new_page().insert_text((40,50),"Joe\nLi\n$20.00")
            doc.save(source)
        person = dict(first="Joe", last="Li", pseudonym="Alpha")
        run(source,self.out,{"person":[person]},pseudonymize=True)
        with pdf.open(self.out) as doc:
            self.assertEqual(doc[0].get_text().split(), ["$20.00","Alpha-First"])

    def test_replacement_collision_diagnostic(self):
        # The generated label triggers a phrase rule. No dollar signs exist.
        src = self.src.with_name("collision.pdf")
        with pdf.open() as doc:
            doc.new_page().insert_text((50,50), "Samantha Mercer")
            doc.save(src)
        config = {"person": [dict(first="Samantha", last="Mercer", pseudonym="Alpha")],
                  "phrases": ["Alpha"]}
        with self.assertRaises(ValueError) as caught:
            run(src, self.out, config, pseudonymize=True)
        message = str(caught.exception)
        self.assertIn("PDF page 1: Remaining match overlapping a replacement", message)
        self.assertIn("% from left", message)
        for secret in ("Alpha", "Samantha", "Mercer", "Dollar"):
            self.assertNotIn(secret, message)
        self.assertFalse(self.out.exists())

    def test_amount_diagnostic(self):
        with self.assertRaises(ValueError) as caught:
            run(self.src, self.out, {"phrases": ["6789"]})
        message = str(caught.exception)
        self.assertIn("Dollar amount check failed", message)
        self.assertNotIn("Remaining match", message)
        self.assertNotIn("6789", message)
        self.assertFalse(self.out.exists())

    def test_unrelated_dollar_and_ssn(self):
        src = self.src.with_name("separate.pdf")
        with pdf.open() as doc:
            page = doc.new_page()
            page.insert_text((40,50), "$")
            page.insert_text((300,400), "123-45-6789")
            doc.save(src)
        run(src, self.out, {})
        with pdf.open(self.out) as doc:
            self.assertEqual(doc[0].get_text().strip(), "$")

    def test_aligned_dollar_and_amount(self):
        src = self.src.with_name("aligned.pdf")
        with pdf.open() as doc:
            page = doc.new_page()
            page.insert_text((40,50), "$")
            page.insert_text((300,50), "123.45")
            doc.save(src)
        with self.assertRaises(ValueError) as error:
            run(src, self.out, {"identifiers":["12345"]})
        self.assertIn("Original amount candidate at", str(error.exception))
        self.assertNotIn("123", str(error.exception))
        self.assertFalse(self.out.exists())

    def test_extraction_mismatch_without_visual_change(self):
        from veil import amounts, verify_page
        with pdf.open() as src, pdf.open() as dst:
            for doc in (src, dst):
                page = doc.new_page()
                page.insert_text((50,50), "Printed form")
                page.set_rotation(90)
            src[0].insert_text((50,100), "$14", render_mode=3)
            dst[0].draw_rect((200,200,260,225), fill=(0,0,0))
            with self.assertRaisesRegex(ValueError, "Dollar amount check failed"):
                verify_page(dst[0], amounts(src[0]), [], {}, [])

    def test_distorted_tax_form_amount(self):
        from veil import amounts
        pdf.TOOLS.set_small_glyph_heights(True)
        with pdf.open() as doc:
            page = doc.new_page()
            origin = pdf.Point(60, 240)
            page.insert_text(origin, "$14", fontsize=2800,
                             morph=(origin, pdf.Matrix(0.0032, 1)))
            self.assertIn("$14", page.get_text())
            self.assertFalse(amounts(page))
            page.insert_text((60,400), "$14")
            page.insert_text((100,600), "$123,456.78", rotate=90)
            self.assertEqual(len(amounts(page)["14"]), 1)
            self.assertEqual(len(amounts(page)["123,456.78"]), 1)

    def test_changed_duplicate_amount_on_rotated_page(self):
        from veil import amounts, verify_page
        with pdf.open() as src, pdf.open() as dst:
            for doc in (src, dst):
                page = doc.new_page()
                page.insert_text((50,50), "$14")
                page.set_rotation(90)
            src[0].insert_text((50,100), "$14")
            with self.assertRaisesRegex(ValueError, "Dollar amount check failed"):
                verify_page(dst[0], amounts(src[0]), [], {}, [])

    def test_amount_geometry_independent_of_redaction_settings(self):
        from veil import amounts
        with pdf.open() as doc:
            page = doc.new_page()
            origin = pdf.Point(60, 240)
            page.insert_text(origin, "$14", fontsize=10,
                             morph=(origin, pdf.Matrix(.9, 0, 0, 16, 0, 0)))
            page.insert_text((60, 410), "$14")
            for small in (False, True):
                pdf.TOOLS.set_small_glyph_heights(small)
                self.assertEqual(len(amounts(page)["14"]), 1)
                self.assertEqual(pdf.TOOLS.set_small_glyph_heights(), small)

    def test_split_ssns(self):
        src = self.src.with_name("fields.pdf")
        with pdf.open() as doc:
            page = doc.new_page()
            page.insert_text((30, 40), "Form 1040")
            # Independent form widgets, with a leading zero and no usable label.
            for i, value in enumerate(["012", "34", "5678"]):
                x = 425 + i * 43
                field = pdf.Widget()
                field.field_type = pdf.PDF_WIDGET_TYPE_TEXT
                field.field_name = f"field{i}"
                field.field_value = value
                field.text_fontsize = 10
                field.rect = pdf.Rect(x, 60, x+39, 75)
                page.add_widget(field)
            page.insert_text((420, 92), "Spouse's social security number", fontsize=9)
            # Flattened fields can appear out of order in the PDF stream.
            for y, values in [(105, ["987","65","4321"]), (170, ["012","34","5679"]),
                              (205, ["987","65","2024"])]:
                for i in (2,0,1):
                    page.insert_text((425+43*i,y), values[i])
            page.insert_text((425,240), "$5,678.00")
            doc.save(src)
        config = {"person":[dict(first="Jane",last="Smith",pseudonym="Alpha",
                                 ssn="012-34-5678")]}
        for pseudo in [False, True]:
            run(src, self.out, config, pseudonymize=pseudo, overwrite=True)
            with pdf.open(self.out) as result:
                page = result[0]
                self.assertFalse([w for w in page.get_text("words")
                                  if w[4].isdigit() and 52 < w[1] < 110])
                self.assertEqual(page.get_text().count("Alpha-SSN"), int(pseudo))
                self.assertEqual(sorted(w[4] for w in page.get_text("words") if w[1]>140),
                                 sorted(["012","34","5679","987","65","2024","$5,678.00"]))

    def test_form_8879(self):
        for revision in (2021, 2026):
            with self.subTest(revision=revision), pdf.open() as doc:
                page = doc.new_page(width=612, height=792)
                page.insert_text((36,50), "Form 8879   IRS e-file Signature Authorization")
                page.insert_text((36,200), "$123.45   98765")
                for i, role in enumerate(("Taxpayer", "Spouse")):
                    y = 405 + i*110
                    page.insert_text((36,y), role + "'s PIN:", fontsize=9)
                    if revision == 2021:
                        page.insert_text((471,y+20), "Enter five digits", fontsize=7)
                        page.insert_text((474,y+6), "54321")
                    else:
                        page.insert_text((405,y+13), "(five digits, not all zeros)", fontsize=8)
                        page.insert_text((511,y+15), "54321")
                    label = "Your" if i == 0 else "Spouse's"
                    page.insert_text((36,y+85), label+" signature", fontsize=9)
                    page.insert_text((150,y+85), "Unlisted Cursive", fontname="heit", fontsize=16)
                    page.insert_text((403,y+85), "Date   04/15/2025", fontsize=9)
                src = self.src.with_name(f"form{revision}.pdf")
                doc.save(src)
                for pseudo in (True, False):
                    run(src, self.out, self.rules, overwrite=True, pseudonymize=pseudo)
                    with pdf.open(self.out) as result:
                        text = result[0].get_text()
                        self.assertNotIn("Cursive", text)
                        self.assertNotIn("54321", text)
                        self.assertIn("$123.45   98765", text)
                        self.assertEqual(text.count("04/15/2025"), 2)
                        for role in ("Taxpayer", "Spouse"):
                            for field in ("PIN", "Signature"):
                                self.assertEqual(text.count(f"{role}-{field}"), int(pseudo))

    def test_signature_outside_form_8879(self):
        result = self.extract(["Your signature    Example Ink    Date    04/15/2025"])
        self.assertIn("Ink", result[0])

    def test_blank_page(self):
        src = self.src.with_name("blank.pdf")
        with pdf.open() as doc:
            doc.new_page(width=200, height=200)
            doc.save(src)
        run(src, self.out, {})
        with pdf.open(self.out) as doc:
            self.assertEqual(len(doc), 1)
            self.assertFalse(doc[0].get_text())

    def test_mixed_scan(self):
        import shutil
        if not shutil.which("tesseract"):
            self.skipTest("Requires local Tesseract")
        source = self.src.with_name("mixed.pdf")
        with pdf.open() as drawing, pdf.open() as doc:
            pg = drawing.new_page(width=420, height=260)
            for i, line in enumerate(["Sample income statement", "Samantha Mercer",
                                      "Gross wages $12,345.67", "SSN: ***-**-6789", "123 Maple St."]):
                pg.insert_text((30,40+40*i), line, fontsize=17)
            pix = pg.get_pixmap(dpi=300)
            doc.new_page().insert_text((50,50), "Native page")
            scan = doc.new_page(width=420, height=260)
            scan.insert_image(scan.rect, pixmap=pix)
            scan.insert_text((40,80), "StaleHiddenName", render_mode=3)
            doc.new_page(width=200, height=200)
            doc.save(source)
        region = pdf.IRect(128,286,680,330)
        self.assertGreater(pix.color_count(clip=region), 1)
        for pseudo in (False, True):
            run(source, self.out, self.rules, overwrite=True, pseudonymize=pseudo)
            with pdf.open(self.out) as doc:
                self.assertEqual(len(doc), 3)
                self.assertEqual(doc[0].get_text().strip(), "Native page")
                self.assertFalse(doc[0].get_images())
                text = doc[1].get_text()
                self.assertNotIn("StaleHiddenName", text)
                self.assertNotIn("Samantha", text)
                self.assertIn("$12,345.67", text)
                self.assertEqual("Alpha-FullName" in text, pseudo)
                self.assertEqual("Alpha-SSN" in text, pseudo)
                self.assertEqual("Address" in text, pseudo)
                self.assertNotIn("6789", text)
                self.assertNotIn("Maple", text)
                images = [x for x in range(1, doc.xref_length())
                          if doc.xref_get_key(x, "Subtype")[1] == "/Image"]
                self.assertEqual(len(images), 1)
                cleaned = pdf.Pixmap(doc, images[0])
                self.assertEqual(cleaned.color_count(clip=region, colors=True),
                                 {bytes([255,255,255]): region.width*region.height})

    def test_unreadable_scan(self):
        from unittest.mock import patch
        src = self.src.with_name("unreadable.pdf")
        with pdf.open() as doc:
            doc.new_page(width=100,height=100).draw_rect((10,10,90,90))
            doc.save(src)
        with patch("scan_ocr.pdf.get_tessdata", return_value=None):
            with self.assertRaisesRegex(ValueError, "Tesseract"):
                run(src,self.out,{})
        self.assertFalse(self.out.exists())

    def test_scan_only_known_id_typo(self):
        from veil import locate
        with pdf.open() as doc:
            page = doc.new_page()
            page.insert_text((30,50), "I23-45-6789\nI23-45-6788\nI23-45-678I")
            known = {"123456789": {"Alpha-SSN"}}
            self.assertFalse(locate(page, [], known=known))
            hits = locate(page, [], known=known, scanned=True)
            self.assertEqual(len(hits), 1)

    def test_later_ocr_finds_name_and_misreads_amount(self):
        from unittest.mock import patch
        import scan_ocr

        def reading(text):
            doc = pdf.open()
            page = doc.new_page(width=300, height=180)
            page.insert_text((30, 45), text, fontsize=12, render_mode=3)
            return doc

        with reading("First\nSecond\n$123.45") as work, pdf.open() as drawing:
            page = drawing.new_page(width=300, height=180)
            page.insert_text((30, 45), "First\nSecond\n$123.45", fontsize=12)
            work[0].insert_image(page.rect, pixmap=page.get_pixmap(dpi=300))
            boxes = [(work[0].search_for("First")[0], None)]
            money = {"123.45": work[0].search_for("$123.45")}
            with patch.object(scan_ocr, "recognize", side_effect=[
                    reading("     \nSecond\n$923.45"), reading("     \n     \n$923.45")]):
                result = scan_ocr.rebuild(
                    work, 0, boxes,
                    lambda p: [(b, None) for b in p.search_for("Second")], money)
            self.assertEqual(result.get_text().strip(), "$123.45")
            self.assertEqual(len(boxes), 2)
            self.assertEqual(len(result.get_images()), 1)

    def test_scan_protected_amount(self):
        import scan_ocr
        with pdf.open() as work, pdf.open() as drawing:
            page = drawing.new_page(width=300, height=180)
            page.insert_text((30,45), "$123.45")
            work.new_page(width=300,height=180).insert_image(page.rect, pixmap=page.get_pixmap(dpi=300))
            box = page.search_for("$123.45")[0]
            with self.assertRaisesRegex(ValueError, "overlaps a dollar amount"):
                scan_ocr.rebuild(work, 0, [(box,None)], lambda p: [], {"123.45":[box]})

    def test_masked_and_address_labels(self):
        src = self.src.with_name("masked.pdf")
        with pdf.open() as doc:
            p = doc.new_page()
            p.insert_text((30,40), "***-**-6789\nSSN: #6789\nXXX-XX_6789\n"
                          "123 Maple St.\nSpringfield\n$6789.00\n6789")
            for x,t in [(30,"***"),(60,"**"),(90,"6789")]:
                p.insert_text((x,190),t)
            doc.save(src)
        self.rules["person"][0]["addresses"] = ["123 Maple Street"]
        for shared in [False, True]:
            if shared:
                self.rules["person"].append(dict(first="Jane",last="Smith",
                    ssn="987-65-6789",pseudonym="Bravo"))
            run(src,self.out,self.rules,overwrite=True,pseudonymize=True)
            with pdf.open(self.out) as doc:
                text = doc[0].get_text()
                self.assertEqual(text.count("Shared-SSN" if shared else "Alpha-SSN"),4)
                self.assertIn("Alpha-Address", text)
                self.assertIn("Address", text.split())
                self.assertIn("$6789.00", text)
                self.assertEqual(text.count("6789"),2)

    def test_overlay_does_not_pass_image_verification(self):
        import scan_ocr
        with pdf.open() as doc, pdf.open() as source:
            p = source.new_page(width=300,height=100)
            p.insert_text((30,50), "Hidden under rectangle")
            page = doc.new_page(width=300,height=100)
            page.insert_image(page.rect,pixmap=p.get_pixmap())
            page.draw_rect(page.rect,fill=(0,0,0))
            with self.assertRaisesRegex(ValueError, "not fully erased"):
                scan_ocr.verify_erasure(page,[pdf.Rect(20,30,200,60)])

    def test_recipient_tin(self):
        src = self.src.with_name("recipient.pdf")
        with pdf.open() as doc:
            page = doc.new_page()
            for y, value in ((40,"#**_**_6789"),(125,"#**_**_6739")):
                page.insert_text((30,y),"RECIPIENT'S TIN",fontsize=8)
                page.insert_text((32,y+18),value,fontsize=10)
                page.insert_text((132,y),"Box 1",fontsize=8)
                page.insert_text((132,y+18),"$6789.00")
            page.insert_text((30,210),"Recipient's TIN:  #6789",fontsize=10)
            page.insert_text((30,245),"2025   6789")
            doc.save(src)
        run(src,self.out,self.rules,pseudonymize=True)
        with pdf.open(self.out) as result:
            text = result[0].get_text()
            self.assertEqual(text.count("Alpha-SSN"),2)
            self.assertEqual(text.count("$6789.00"),2)
            self.assertEqual(text.count("6789"),3)
            self.assertNotIn("6739",text)

    def test_recipient_tin_missing_ocr_value(self):
        from veil import recipient_tin_fields
        import scan_ocr
        with pdf.open() as doc, pdf.open() as drawing:
            pg = drawing.new_page(width=300,height=150)
            pg.insert_text((30,58),"***-**-6789",fontsize=10)
            page = doc.new_page(width=300,height=150)
            page.insert_image(page.rect,pixmap=pg.get_pixmap(dpi=300))
            page.insert_text((30,40),"Recipient's TIN",fontsize=8,render_mode=3)
            fields = list(recipient_tin_fields(page, {}, True))
            self.assertEqual(len(fields),1)
            self.assertIsNone(fields[0][1])
            self.assertTrue(fields[0][0].contains(pg.search_for("***-**-6789")[0]))

    def test_recipient_tin_scan(self):
        import shutil
        if not shutil.which("tesseract"):
            self.skipTest("Requires local Tesseract")
        src = self.src.with_name("scan-tin.pdf")
        with pdf.open() as doc, pdf.open() as drawing:
            pg = drawing.new_page(width=360,height=160)
            pg.insert_text((30,45),"RECIPIENT'S TIN",fontsize=8)
            pg.insert_text((30,63),"***-**-6789",fontsize=8)
            pg.insert_text((185,63),"2025  $6789.00",fontsize=11)
            original = pg.get_pixmap(dpi=300)
            region = (pdf.Rect(30,55,80,65)*pdf.Matrix(300/72,300/72)).irect
            self.assertGreater(original.color_count(clip=region),1)
            doc.new_page(width=360,height=160).insert_image(pg.rect,pixmap=original)
            doc.save(src)
        run(src,self.out,self.rules,pseudonymize=True)
        with pdf.open(self.out) as result:
            pix = pdf.Pixmap(result,result[0].get_images()[0][0])
            self.assertEqual(pix.color_count(clip=region),1)
            self.assertGreater(pix.color_count(clip=(pdf.Rect(185,52,280,66)*pdf.Matrix(300/72,300/72)).irect),1)
