"""Chrome renders local fixtures. All web requests are fulfilled or denied locally."""
import json
from pathlib import Path
import tempfile
import unittest

from ozonparser import browser, jobs
from ozonparser.session import session


class ChromeTests(unittest.TestCase):
    def test_composition_boundaries_and_same_product(self):
        with session("headless") as (page, _):
            page.context.set_offline(True)
            page.route("**/*", lambda route: route.fulfill(
                content_type="text/html; charset=utf-8", body="<h1>Test</h1>"))
            page.goto("https://www.ozon.ru/product/mask-123/")
            unrelated = """
              <section data-widget="webReviews"><h3>Состав</h3><p>Чужой отзыв, вода, масло</p>
                <dl><dt>Состав</dt><dd>Не относится к товару</dd></dl></section>
              <div data-sku="555"><h3>Состав</h3><p>Масло, сливки, соль</p>
                <dl><dt>Состав</dt><dd>Другой товар</dd></dl></div>
              <section data-widget="recommendations"><h3>Состав</h3><p>Рекомендации, состав</p></section>
            """
            def read_detail(html):
                page.set_content("<h1>Маска</h1>" + unrelated + html)
                return browser._product_data(page, "123")

            self.assertIsNone(read_detail("<p>В составе натуральные масла и витамины.</p>")["composition"])
            data = read_detail("""<div data-widget="webDescription">
                 <h3>Состав</h3><div><p>Aqua,<br>Panthenol,</p><p>Glycerin.</p></div>
                 <h3>Способ применения</h3><p>Нанесите на волосы.</p></div>""")
            self.assertEqual(" ".join(data["composition"].split()), "Aqua, Panthenol, Glycerin.")
            self.assertEqual(data["composition_source"], "description")
            data = read_detail("""<dl><dt>Состав</dt><dd>Масло ши, вода, глицерин</dd></dl>""")
            self.assertEqual(data["composition"], "Масло ши, вода, глицерин")
            self.assertEqual(data["composition_source"], "characteristics")
            schema = {"@type": "Product", "sku": "123", "description":
                      "Маска для волос.\nINCI: Aqua, Panthenol, Glycerin.\nСпособ применения: смыть."}
            data = read_detail('<script type="application/ld+json">' + json.dumps(schema) + '</script>')
            self.assertEqual(data["composition"], "Aqua, Panthenol, Glycerin.")
            self.assertEqual(data["composition_source"], "json_ld")

    def test_ingredients_revealed_by_scroll(self):
        with session("headless") as (page, _):
            page.context.set_offline(True)
            html = """<h1>Маска</h1><div data-widget="webCharacteristics">Параметры</div>
                <div style="height:3000px"></div><section id="section-description">Описание</section>
                <script>
                window.addEventListener('scroll', () => {
                    if (scrollY < 1200) return;
                    document.querySelector('section').innerHTML =
                        '<h3>Состав</h3><p>Aqua, Panthenol, Glycerin</p><h3>Применение</h3>';
                });
                </script>"""
            page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=html))
            row = browser.product(page, "https://www.ozon.ru/product/mask-123/", "123")
            self.assertEqual(row["composition"], "Aqua, Panthenol, Glycerin")

    def test_grouped_characteristic_definitions_and_rows(self):
        html = """<h1>Маска</h1>
          <div data-widget="webDescription"><h3>Состав</h3><p>Aqua, Panthenol, Glycerin.</p>
            <table><tr><th>Слоган</th><td>Мягкие волосы</td></tr></table></div>
          <section id="section-characteristics"><h2>Характеристики</h2>
            <dl>
              <div><dt>Тип волос</dt></div><div><dd>Сухие</dd><dd>Повреждённые</dd></div>
              <div><dt>Объём</dt><dd>300 мл</dd></div>
              <div><dt>Чужое определение</dt></div><div data-sku="481"><dd>Скрыть</dd></div>
            </dl>
            <div role="table">
              <div role="row"><span role="rowheader">Страна</span><span role="cell">Россия</span></div>
              <div role="row" data-product-id="481"><span role="rowheader">Состав</span>
                <span role="cell">Чужое значение</span></div>
            </div>
            <div data-characteristic-row><span data-characteristic-label>Эффект</span>
              <span data-characteristic-value>Увлажнение</span></div>
          </section>
          <section data-widget="webReviews"><dl><dt>Отзыв</dt><dd>Пропустить</dd></dl></section>"""
        with session("headless") as (page, _):
            page.context.set_offline(True)
            page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=html))
            page.goto("https://www.ozon.ru/product/mask-123/")
            data = browser._product_data(page, "123")
            self.assertEqual(data["characteristics"], {
                "Тип волос": "Сухие, Повреждённые", "Объём": "300 мл",
                "Страна": "Россия", "Эффект": "Увлажнение",
            })
            self.assertEqual(data["composition"], "Aqua, Panthenol, Glycerin.")

    def test_characteristic_control_scrolls_before_opening(self):
        html = """<h1>Маска</h1>
          <a href="/product/other-481/#section-characteristics" onclick="window.wrongAction=true;return false">
            Все характеристики</a>
          <div data-widget="webAdvertising"><button onclick="window.wrongAction=true">
            Все характеристики</button></div>
          <div style="height:2200px"></div>
          <div data-widget="webCharacteristics">
            <button aria-controls="section-characteristics" aria-expanded="false" onclick="reveal(this)">
              Все характеристики</button>
            <section id="section-characteristics"></section>
          </div>
          <div style="height:1000px"></div>
          <script>
            window.wrongAction = false;
            function reveal(button) {
              const rect = button.getBoundingClientRect();
              if (rect.top < 0 || rect.bottom > innerHeight) return;
              button.setAttribute('aria-expanded', 'true');
              setTimeout(() => {
                document.querySelector('#section-characteristics').innerHTML =
                  '<dl><dt>Тип волос</dt><dd>Сухие</dd></dl>';
              }, 50);
            }
          </script>"""
        with session("headless") as (page, _):
            page.context.set_offline(True)
            page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=html))
            page.goto("https://www.ozon.ru/product/mask-123/")
            self.assertEqual(browser._product_data(page, "123")["characteristics"], {})
            self.assertFalse(browser._read(page, "openCharacteristics", sku="481")["opened"])
            self.assertTrue(browser._read(page, "openCharacteristics", sku="123")["opened"])
            page.locator("#section-characteristics dd").wait_for()
            self.assertFalse(page.evaluate("window.wrongAction"))
            self.assertEqual(browser._product_data(page, "123")["characteristics"], {"Тип волос": "Сухие"})
            self.assertFalse(browser._read(page, "openCharacteristics", sku="123")["opened"])

    def test_product_scroll_targets_characteristics_section(self):
        html = """<h1>Маска</h1><div id="section-description">Описание</div>
          <div style="height:2500px"></div><section id="section-characteristics">Характеристики</section>
          <div style="height:1000px"></div>"""
        with session("headless") as (page, _):
            page.context.set_offline(True)
            page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=html))
            page.goto("https://www.ozon.ru/product/mask-123/")
            default_scroll = browser._read(page, "scrollProduct", sku="123")
            self.assertLess(default_scroll["position"], 1200)
            details_scroll = browser._read(page, "scrollProduct", sku="123", target="characteristics")
            self.assertEqual(set(details_scroll), {"position", "height", "bottom", "visible"})
            self.assertGreater(details_scroll["position"], 2000)
            self.assertEqual(browser._product_data(page, "123")["characteristics"], {})


    def test_native_waits_for_details_even_with_an_existing_composition(self):
        with session("headless") as (page, _):
            page.context.set_offline(True)
            html = """<h1>Маска</h1>
                <section id="description"><h3>Состав</h3><p>Aqua, Panthenol, Glycerin</p></section>
                <div style="height:2000px"></div>
                <section id="section-characteristics"><h2>Характеристики</h2>
                  <button onclick="this.disabled=true; loadData()">Все характеристики</button></section>
                <script>
                function loadData() {
                  document.getElementById('description').remove();
                  setTimeout(() => document.getElementById('section-characteristics').innerHTML =
                    '<dl><dt>Тип волос</dt><dd>Сухие</dd></dl>', 1000);
                }
                </script>"""
            page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=html))
            row = browser.product(page, "https://www.ozon.ru/product/mask-123/", "123")
            self.assertEqual(row["composition"], "Aqua, Panthenol, Glycerin")
            self.assertEqual(row["characteristics"], {"Тип волос": "Сухие"})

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
