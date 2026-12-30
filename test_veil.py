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

    def test_phone_discovery_across_pages(self):
        result = self.extract(["1232344567\n1232344568\n1-800-829-4477",
                               "123-234-4567\n+1 (123) 234-4567\n(888) 555-0123"])
        self.assertEqual(result, [["1232344568","1-800-829-4477"],["(888)","555-0123"]])

    def test_explicit_phone(self):
        self.assertEqual(self.extract(["4155550123\n1-800-829-4477"],
                         {"phones":["415-555-0123","8008294477"]}), [[]])

    def test_dates_accounts_addresses(self):
        result = self.extract(["DOB: 04/10/1975\n3/7/85\n1985-03-07\n04/15/2026\n"
                               "0012 3456 7890\nAB123456\nSpringfield\nIL 62701\nIL tax"],
                              self.rules)
        self.assertEqual(result, [["04/15/2026", "IL", "tax"]])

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
            main(["preview","in.pdf"])
            main(["apply","in.pdf"])
            self.assertTrue(Path("output/preview/in.pdf").exists())
            self.assertTrue(Path("output/in.pdf").exists())
            main(["apply","in.pdf","--overwrite"])
            main(["apply","in.pdf","-o","custom.pdf"])
            main(["apply","in.pdf","custom.pdf","--overwrite"])
            self.assertTrue(Path("custom.pdf").exists())
            with self.assertRaises(ValueError):
                run(self.src,self.src,{},overwrite=True)
