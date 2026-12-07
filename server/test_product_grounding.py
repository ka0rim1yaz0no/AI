import hashlib
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import conversation
from evidence import annotate_report
from product_grounding import category_hint, comparable_kind, document_lines

ROOT=Path(__file__).parent
BOOK=ROOT/"AISSISTLY_Training_Sourcebook.json"


def ask(prompt,**kwargs):
    with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
        return annotate_report(conversation.respond({"direction":"CN_US","query":prompt,**kwargs}))


class ProductEvidenceTests(unittest.TestCase):
    def test_supplied_examples_through_chat(self):
        self.assertEqual(hashlib.sha256(BOOK.read_bytes()).hexdigest(),"4fcaf313a28b847ab5e5c46de7e7863671db09ed253a023bf25e773085da5907")
        doc=json.loads(BOOK.read_text(encoding="utf-8"))
        self.assertEqual(len(doc["sources"]),10)
        cases={entry["id"]:entry for entry in doc["original_test_examples"]}
        cn=ask(cases["quote_case_1"]["prompt"])
        self.assertEqual(cn["economicInputs"]["moq"],120)
        for part in ("1020.00","100","不含运费","预算"):
            self.assertIn(part,cn["answer"])
        self.assertNotIn("freight",cn["economicInputs"])
        us=ask(cases["quote_case_2"]["prompt"],direction="US_CN")
        self.assertIn("USD 144.00",us["answer"])
        self.assertIn("Manufacturing origin remains unknown",us["answer"])
        self.assertNotIn("manufacture",us["economicInputs"])
        offer=ask(cases["comparison_case"]["prompt"])
        for part in ("accessory","USD 16.00 per item","completed sale has not"):
            self.assertIn(part,offer["answer"])
        self.assertNotIn("sellingPrice",offer["economicInputs"])

    def test_unseen_inputs_use_arithmetic_and_preserve_scope(self):
        cn=ask("供应商报价：人民币2.75元/件，18件/箱，7箱起订，不含运费。能买90件吗？")
        self.assertEqual(cn["economicInputs"]["moq"],126)
        self.assertIn("346.50",cn["answer"])
        different=ask("Compare a 1 L kettle with a USD 31.50 three-pack of the same model. This is an asking price.")
        self.assertIn("USD 10.50 per item",different["answer"])
        self.assertNotIn("accessory",different["answer"])

    def test_bilingual_records_and_variants(self):
        for a,b in (("马克杯","mug"),("保温瓶","vacuum flask"),("笔记本电脑支架","laptop stand")):
            en,zh=category_hint(a),category_hint(b)
            self.assertEqual(en["id"],zh["id"])
            self.assertIn("v2026-11",en["url"])
        self.assertIsNone(category_hint("Random invented model 993"))
        self.assertEqual(comparable_kind("500 ml bottle","replacement cap for 500 ml bottle"),"accessory")
        self.assertEqual(comparable_kind("500 ml bottle","1 L bottle"),"variant-mismatch")
        self.assertEqual(comparable_kind("500 ml bottle","0.5 L bottle"),"needs-verification")

    def test_uci_cancellations_and_rejection_of_incomplete_rows(self):
        q="Summarize UCI Online Retail II historical transactions.\nInvoice,Quantity,Price,InvoiceDate\n501,10,2.50,2010-05-01\nC502,-2,2.50,2010-05-02"
        self.assertIn("GBP 20.00",ask(q)["answer"])
        bad=ask(q.replace("C502,-2,2.50","C502,-2,"))
        self.assertIn("missing",bad["answer"])
        self.assertFalse(bad["economicInputs"])

    def test_baci_directions_and_bls_index(self):
        trade=ask("Compare these BACI rows\nt,k,i,j,v\n2022,691200,156,842,12.5\n2022,691200,842,156,7")
        self.assertIn("China → USA USD 12,500.00",trade["answer"])
        self.assertIn("USA → China USD 7,000.00",trade["answer"])
        q="Compare BLS index values\nseries_id,year,period,value\nIllustrative,2020,M02,120\nIllustrative,2020,M01,100"
        self.assertIn("+20.00%",ask(q)["answer"])
        self.assertIn("one identified",ask(q.replace("Illustrative,2020,M02","Other,2020,M02"))["answer"])

    def test_food_label_requires_both_barcode_and_brand(self):
        q='FoodData Central comparison\nLabel barcode: 012345678905\nLabel brand: Example Foods\n{"fdcId":123,"gtinUpc":"012345678905","brandName":"Example Foods","description":"Test oats"}'
        self.assertIn("barcode and brand match",ask(q)["answer"])
        self.assertIn("unconfirmed",ask(q.replace("Label brand: Example Foods","Label brand: Other"))["answer"])

    def test_ocr_never_commits_unconfirmed_figures(self):
        image="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAOjyYV8AAAAASUVORK5CYII="
        with patch("product_grounding.receipt_engine",return_value=None),patch("product_grounding.local_json",return_value={"message":{"content":'{"lines":["CNY 890.00"]}'}}):
            res=ask("Read this Chinese receipt",image=image)
        self.assertIn("Unconfirmed transcription",res["answer"])
        self.assertEqual(res["economicInputs"],{})
        with patch("product_grounding.receipt_engine",return_value=None),patch("product_grounding.local_json",return_value={"message":{"content":'{"lines":[]}'}}):
            res=ask("Read the receipt",image=image)
        self.assertIn("clearer crop",res["answer"])

    def test_ocr_number_needs_second_read_in_same_position(self):
        from types import SimpleNamespace
        header="level\tpage_num\tblock_num\tpar_num\tline_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        def scan(values):
            body=header+"".join(f"5\t1\t1\t1\t1\t{x}\t5\t45\t15\t98\t{word}\n" for x,word in values)
            return SimpleNamespace(stdout=body.encode())
        first=scan([(0,"Total"),(50,"USD"),(100,"89.00")])
        for second in (scan([(100,"39.00")]),scan([(5,"89.00")])):
            with patch("product_grounding.subprocess.run",side_effect=[first,second]):
                self.assertEqual(document_lines(b"mock",("tesseract","eng")),["Total USD [unclear]"])
        with patch("product_grounding.subprocess.run",side_effect=[first,scan([(101,"89.00")])]):
            self.assertEqual(document_lines(b"mock",("tesseract","eng")),["Total USD 89.00"])
