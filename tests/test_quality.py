from __future__ import annotations

import unittest

from ozonparser.quality import issues, summary


class IssuesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.complete = {
            "sku": "123",
            "title": "Увлажняющая маска",
            "url": "https://www.ozon.ru/product/maska-123/",
            "price_regular": "1 299 ₽",
            "composition": "Aqua, Glycerin, Panthenol.",
        }

    def test_complete_row_has_no_data_quality_issues(self) -> None:
        self.assertEqual(issues(self.complete), [])

    def test_missing_data_is_reported_without_cosmetic_judgment(self) -> None:
        messages = issues({"title": "", "price": None, "composition": None})
        self.assertEqual(
            messages,
            [
                "Нет данных о названии товара.",
                "Нет данных о цене.",
                "Нет данных о составе.",
            ],
        )
        self.assertFalse(any(word in " ".join(messages).casefold() for word in (
            "хорош", "плох", "эффектив", "безопас"
        )))

    def test_composition_check_can_be_disabled(self) -> None:
        messages = issues({"title": "Крем"}, need_composition=False)
        self.assertEqual(messages, ["Нет данных о цене."])

    def test_short_and_truncated_compositions_are_flagged_as_incomplete(self) -> None:
        short = issues({**self.complete, "composition": "Aqua, Glycerin"})
        cut_off = issues({**self.complete, "composition": "Aqua, Glycerin, Panthenol…"})
        self.assertIn("неполным", " ".join(short))
        self.assertIn("неполным", " ".join(cut_off))

    def test_long_unseparated_text_is_suspicious(self) -> None:
        text = "Aqua Glycerin Panthenol " * 9
        messages = issues({**self.complete, "composition": text})
        self.assertTrue(any("подозрительно" in message for message in messages))

    def test_price_fields_are_fallbacks_but_invalid_values_are_reported(self) -> None:
        self.assertEqual(
            issues({**self.complete, "price_regular": None, "price_card": "899 ₽"}),
            [],
        )
        messages = issues({
            "title": "Крем",
            "price_card": "уточняйте цену",
            "price_regular": 0,
            "composition": self.complete["composition"],
        })
        self.assertIn("Цена указана, но не распознана.", messages)


class SummaryTests(unittest.TestCase):
    def test_blank_attributes_and_valid_negative_values(self) -> None:
        rows = [{"characteristics": value} for value in [
            {}, None, {"Тип": " "}, {"Объём": "—"}, {"Есть дозатор": "Нет"}, {"Вес": 100},
        ]]
        self.assertEqual(summary(rows)["filled"]["characteristics"], 2)

    def test_counts_fill_duplicate_skus_and_same_compositions(self) -> None:
        composition = "Aqua, Glycerin, Panthenol."
        rows = [
            {
                "sku": "A",
                "title": "Первый товар",
                "url": "/product/a/",
                "price_card": "199 ₽",
                "composition": composition,
            },
            {
                "sku": " a ",
                "name": "Повтор артикула",
                "price": 299,
                "composition": composition,
            },
            {
                "sku": "B",
                "title": "Другой артикул",
                "composition": "AQUA GLYCERIN PANTHENOL",
            },
            {
                "sku": "C",
                "title": "Третий артикул",
                "composition": composition,
            },
            {"sku": "", "composition": composition},
        ]

        result = summary(rows)

        self.assertEqual(result["records"], 5)
        self.assertEqual(result["filled"]["title"], 4)
        self.assertEqual(result["filled"]["url"], 1)
        self.assertEqual(result["filled"]["price"], 2)
        self.assertEqual(result["filled"]["composition"], 5)
        self.assertEqual(result["duplicate_sku_groups"], 1)
        self.assertEqual(result["duplicate_sku_rows"], 2)
        self.assertEqual(result["same_composition_different_sku_groups"], 1)

    def test_same_sku_or_missing_sku_does_not_create_cross_sku_match(self) -> None:
        rows = [
            {"sku": "same", "composition": "Aqua, Glycerin, Panthenol"},
            {"sku": " SAME ", "composition": "aqua glycerin panthenol"},
            {"sku": "", "composition": "Aqua, Glycerin, Panthenol"},
        ]
        result = summary(rows)
        self.assertEqual(result["duplicate_sku_groups"], 1)
        self.assertEqual(result["same_composition_different_sku_groups"], 0)

    def test_missing_composition_placeholders_are_not_matched_as_compositions(self) -> None:
        rows = [
            {"sku": "A", "composition": "Нет данных о составе"},
            {"sku": "B", "composition": "нет данных о составе"},
        ]
        self.assertEqual(
            summary(rows)["same_composition_different_sku_groups"],
            0,
        )


if __name__ == "__main__":
    unittest.main()
