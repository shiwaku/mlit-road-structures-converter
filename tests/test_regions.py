"""市区町村コードの配列・検査数字・ゼロ落ちを検証する。"""

import unittest

from rsdb.regions import enrich, municipality_keys, scalar


class MunicipalityKeys(unittest.TestCase):
    def test_valid_or_padded(self):
        self.assertEqual(municipality_keys("112348", "11"), ("11234", "112348", "valid"))
        self.assertEqual(municipality_keys("42153", "04"), ("04215", "042153", "padded"))
        self.assertEqual(municipality_keys("[12076]", "01"), ("01207", "012076", "padded"))
        self.assertEqual(municipality_keys('["152064"]', "15"), ("15206", "152064", "valid"))

    def test_no_guess(self):
        for raw, pref, status in [
            ("[]", "11", "missing"),
            (None, "23", "missing"),
            ("[112348,112348]", "11", "multiple"),
            ("112340", "11", "invalid_check_digit"),
            ("112348", "12", "prefecture_mismatch"),
            ("11234", "11", "unchecked5"),
            ("112348", None, "no_prefecture"),
            ("[invalid]", "04", "invalid"),
            ("X123", "01", "invalid"),
        ]:
            with self.subTest(code=raw):
                self.assertEqual(municipality_keys(raw, pref), (None, None, status))

    def test_raw_preservation(self):
        item = {"municipality_code": "[52035]", "pref_code": "05", "municipality": '["横手市"]'}
        enrich(item)
        self.assertEqual(
            (item["municipality"], item["municipality_code"], item["municipality_code_raw"]),
            ("横手市", "52035", "[52035]"),
        )
        self.assertEqual(item["municipality_jis"], "05203")
        self.assertEqual(scalar("[]"), (None, "missing"))
        self.assertEqual(scalar('["市A","市B"]'), (None, "multiple"))
