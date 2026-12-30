import unittest
from tempfile import TemporaryDirectory
from veil import Path, pdf, patterns, run, tomllib


class TestVeil(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name)/"in.pdf"
        self.out = self.src.with_name("out.pdf")
        self.rules = patterns(tomllib.loads(Path("example.toml").read_text()))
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
            self.assertEqual(d[0].get_text().split(), ["$6789.00","Mercer"])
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
            run(self.src,self.out,patterns({"phrases":["6789"]}))
        self.assertFalse(self.out.exists())
