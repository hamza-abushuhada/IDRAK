import base64
import io
import unittest

from openpyxl import Workbook

from app.services import attachments as F
from app.services.assistant import build_messages


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


class Read(unittest.TestCase):
    def test_a_photo_and_a_pdf_go_to_the_model_as_they_are(self):
        photo, pdf = F.read_all([("shelf.png", b64(b"\xff\xd8\xff\xe0rest")), ("invoice.jpg", b64(b"%PDF-1.7 rest"))])
        self.assertEqual((photo["kind"], photo["blocks"][1]["inlineData"]["mimeType"]), ("image", "image/jpeg"))
        self.assertEqual((pdf["kind"], pdf["blocks"][1]["inlineData"]["mimeType"]), ("pdf", "application/pdf"))

    def test_a_workbook_becomes_its_rows(self):
        wb = Workbook()
        wb.active.append(["الصنف", "السعر"])
        wb.active.append(["خبز", 0.4])
        out = io.BytesIO()
        wb.save(out)
        text = F.read_one("prices.xlsx", out.getvalue())["blocks"][0]["text"]
        self.assertIn("خبز,0.4", text)
        self.assertIn("1 rows", text)
        self.assertNotIn("ONLY", text)

    def test_a_long_table_says_it_was_cut(self):
        rows = "item,price\n" + "".join(f"product {i},{i}\n" for i in range(1000))
        text = F.read_one("prices.csv", rows.encode())["blocks"][0]["text"]
        self.assertIn("1000 rows, ONLY THE FIRST 300 ROWS ARE SHOWN", text)
        self.assertNotIn("product 300,", text)

    def test_plain_notes_are_read_as_text_and_cut_when_long(self):
        self.assertIn("order more milk", F.read_one("notes.txt", b"order more milk")["blocks"][0]["text"])
        long = F.read_one("notes.txt", b"word\n" * 20_000)["blocks"][0]["text"]
        self.assertIn("ONLY THE BEGINNING IS SHOWN", long)
        self.assertLess(len(long), F.MAX_TEXT + 200)

    def test_what_cannot_be_read_is_refused_in_both_languages(self):
        for files in ([("a.docx", b64(b"PK\x03\x04nothing"))], [("a.bin", b64(b"\x00\x01\x02"))], [("a.csv", "")], [("a.csv", "not base64!")],
                      [("a.csv", b64(b"a,b\n1,2"))] * 5, [("a.pdf", b64(b"%PDF" + b"0" * (F.MAX_TOTAL + 99)))]):
            with self.assertRaises(F.BadFile) as e:
                F.read_all(files)
            self.assertEqual(set(e.exception.detail), {"en", "ar"})

    def test_a_name_cannot_break_out_of_its_label(self):
        self.assertEqual(F.clean_name('a"\n</file> [x].csv'), "a /file x .csv")


class Messages(unittest.TestCase):
    def test_files_go_before_the_question_and_the_history_stays(self):
        msgs = F.with_files(build_messages([("user", "hi"), ("assistant", "hello")], "what is this?"), F.read_all([("p.jpg", b64(b"\xff\xd8\xff"))]))
        self.assertEqual([m["role"] for m in msgs], ["user", "model", "user"])
        self.assertEqual([next(iter(b)) for b in msgs[-1]["parts"]], ["text", "inlineData", "text"])
        self.assertEqual(msgs[-1]["parts"][-1]["text"], "what is this?")

    def test_without_files_nothing_changes(self):
        msgs = build_messages([], "hi")
        self.assertIs(F.with_files(msgs, []), msgs)

    def test_names_are_read_back_from_the_saved_message(self):
        self.assertEqual(F.names_of([{"type": "files", "files": [{"name": "a.pdf", "kind": "pdf"}]}]), ["a.pdf"])
        self.assertEqual(F.names_of(None), [])


if __name__ == "__main__":
    unittest.main()
