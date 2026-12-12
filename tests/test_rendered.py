"""Chrome renders local fixtures. All web requests are fulfilled or denied locally."""
import json
from pathlib import Path
import tempfile
import unittest

from ozonparser import browser, jobs
from ozonparser.session import session


class ChromeTests(unittest.TestCase):
    def test_category_direct_and_search_redirect(self):
        destination = ("https://www.ozon.ru/category/uhod-za-volosami-6584/"
                       "?category_was_predicted=true&deny_category_prediction=true&from_global=true&text=mask")
        with session("headless") as (page, _):
            page.context.set_offline(True)
            page.route("**/*", jobs._demo_route)
            # Simulate Ozon switching to the predicted category during page load.
            html = (jobs.FIXTURES / "search.html").read_text(encoding="utf-8")
            switched = html.replace("</head>", f"<script>history.replaceState(null,'',{json.dumps(destination)})</script></head>")
            page.route("**/search/?text=mask", lambda r: r.fulfill(
                content_type="text/html; charset=utf-8", body=switched))
            self.assertEqual(len(browser.search(page, "mask", 2)), 2)
            self.assertIn("/category/", page.url)
            self.assertEqual(browser.search(page, "", 1)[0]["sku"], "4299786396")
            self.assertEqual(browser.search(page, destination, 2)[1]["price"], 840)

    def test_two_cards(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = jobs.collect(demo=True, root=Path(tmp))
            self.assertEqual(report["status"], "demo", report)
            rows = json.loads(Path(report["files"]["json"]).read_text(encoding="utf-8"))
            self.assertEqual([r["sku"] for r in rows],["4299786396","1234567890"])
            self.assertEqual([r["price"] for r in rows],[1920,840])
            self.assertEqual(len(rows[0]["composition"]),1809)
            self.assertIn("Panthenol", rows[1]["composition"])
            self.assertNotIn("Нанести", rows[1]["composition"])
            self.assertEqual(rows[0]["reviews"],14640)

    def test_search_prices_and_edge_cases(self):
        with session("headless") as (page, _):
            page.route("**/*", jobs._demo_route)
            found = browser.search(page,"тест",2)
            self.assertIn("восстанавливающая",found[0]["title"])
            self.assertIn("кератином",found[1]["title"])
            self.assertEqual([r["price"] for r in found],[1920,840])
            self.assertEqual(browser.search(page,"",1),found[:1])
            page.unroute("**/*")
            card = """<html><body>
              <button>Войти или зарегистрироваться</button>
              <h1>Зубная паста</h1>
              <div data-widget="webPrice">
                <div><span>198 ₽</span> с картой Ozon</div>
                <div><del>420 ₽</del></div><div>290 ₽ без карты</div>
              </div><h3>Состав:</h3><p>Aqua,<br>Calcium Carbonate,</p><p>Menthol.</p>
              <h3>Способ применения</h3><p>Дважды в день</p></body></html>"""
            def response(route):
                url = route.request.url
                status = 403 if "blocked" in url else 200
                body = "<h1>Похоже, нет соединения</h1>" if "gate" in url else card
                route.fulfill(status=status,content_type="text/html; charset=utf-8",body=body)
            page.route("**/*", response)
            row = browser.product(page,"https://www.ozon.ru/product/paste-511/","511")
            self.assertEqual(row["price_card"],198)
            self.assertEqual(row["price_regular"],290)
            self.assertEqual(" ".join(row["composition"].split()),"Aqua, Calcium Carbonate, Menthol.")
            for path in ["blocked","gate"]:
                with self.assertRaises(browser.AccessRequired):
                    browser.product(page,f"https://www.ozon.ru/product/{path}-511/","511")
