import mysql.connector
from datetime import datetime
from mysql.connector import Error
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup


class PrimorScraperES:
    def __init__(self, db_config):
        self.db_config = db_config
        self.connection = None
        self.website_id = 10
        self.headless = True

    def connect_db(self):
        # Connexion à la base de données MySQL
        try:
            self.connection = mysql.connector.connect(**self.db_config)
            if self.connection.is_connected():
                print("Database connection success")
                return True
        except Error as e:
            print(f"Database connection refused: {e}")
            return False

    def create_scrap_reference(self, url):
        # Crée une nouvelle référence de scraping et retourne son ID
        try:
            cursor = self.connection.cursor()
            query = "INSERT INTO scrap_reference (web_site_id, path, tool, executed_at) VALUES (%s, %s, %s, %s)"
            executed_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            cursor.execute(query, (self.website_id, url, "PLAYWRIGHT", executed_at))
            self.connection.commit()
            scrap_reference_id = cursor.lastrowid
            cursor.close()
            print(f"Nouvelle référence de scraping créée: ID {scrap_reference_id}")
            return scrap_reference_id
        except Error as e:
            print(f"Erreur création référence scraping: {e}")
            return None

    def save_scraped_product(self, product_data, scrap_reference_id):
        # Sauvegarde un produit scrapé dans la nouvelle table
        try:
            cursor = self.connection.cursor()

            # suppression doublons
            delete_query = """
                DELETE FROM scraped_product WHERE web_site_id =  %s AND ean = %s
            """
            delete_values = (
                self.website_id,
                product_data.get('ean', '')
            )
            cursor.execute(delete_query, delete_values)
            self.connection.commit()

            # insertion de ligne
            query = """
                INSERT INTO scraped_product (
                    web_site_id, vendor, name, type, variation, 
                    prix_ht, currency, url, scrap_reference_id, image_url, ean
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """

            # Préparer les données pour la nouvelle structure
            vendor = product_data.get('vendor', 'N/A')
            name = product_data.get('name', product_data.get('nom', 'N/A'))
            product_type = product_data.get('product_type', 'N/A')
            variation = product_data.get('variation', 'Standard')
            prix_ht = str(product_data.get('prix_ht', 0))
            currency = '€'
            url = product_data.get('url', 'N/A')
            image_url = product_data.get('image_url', 'N/A')
            ean = product_data.get('ean', '')

            values = (
                self.website_id,
                vendor,
                name,
                product_type,
                variation,
                prix_ht,
                currency,
                url,
                scrap_reference_id,
                image_url,
                ean
            )

            cursor.execute(query, values)
            self.connection.commit()
            cursor.close()

            return True

        except Error as e:
            print(f"Erreur sauvegarde produit: {e}")
            return False

    def close(self):
        """Ferme la connexion"""
        if self.connection and self.connection.is_connected():
            self.connection.close()
            print("Connexion MySQL fermée")


    def run(self, url, scrap_reference_id):
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=self.headless)
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                viewport={"width": 920, "height": 900}
            )

            page = context.new_page()
            page.goto(url)

            # Handle cookie banner
            try:
                page.wait_for_selector(".ambar-btn-decline", timeout=8000)
                page.click(".ambar-btn-decline")
                print("✔ Cookies refused")
            except:
                print("❌ No cookie banner detected")

            # Handle language modal
            try:
                page.wait_for_selector("button.link-text", timeout=8000)
                page.click("button:has-text('I want to continue in France')")
                print("✔ Modal hidden / continue in France clicked")
            except:
                print("❌ Modal button not found")

            while True:
                # Wait for products to load
                page.wait_for_selector(".product-item-link")
                product_elements = page.query_selector_all(".product-item-link")
                print(f"\nFound {len(product_elements)} products on this page.")

                for i, product in enumerate(product_elements, start=1):
                    product_data = {}

                    href = product.get_attribute("href")
                    print(f"\n[{i}] Product URL:", href)

                    product_tab = context.new_page()
                    product_tab.goto(href)
                    product_tab.wait_for_load_state("networkidle")

                    soup = BeautifulSoup(product_tab.content(), "html.parser")

                    h1_tag = soup.select_one("h1.page-title")
                    title = h1_tag.find("a").get_text(strip=True) if h1_tag.find("a") else "No brand"
                    product_name = h1_tag.find("span").get_text(strip=True) if h1_tag.find("span") else "No product name"
                    h2_tag = soup.select_one("h2.text-sm")
                    product_type = h2_tag.get_text(strip=True) if h2_tag else "No product type"

                    print("Vendor:", title)
                    print("Product title:", product_name)
                    print("Product type:", product_type)
                    print("Product link:", href)

                    product_data["vendor"] = title
                    product_data["name"] = product_name
                    product_data["product_type"] = product_type
                    product_data["url"] = href

                    # Extract image
                    image_element = product_tab.query_selector("picture img")
                    product_image = image_element.get_attribute("src") if image_element else "No image"

                    product_data["image_url"] = product_image

                    # ---- VARIANT EXTRACTION + EAN ----
                    # print("\n📌 VARIANTES:")

                    # ean_data = product_tab.evaluate("""
                    #     () => {
                    #         const scripts = Array.from(document.querySelectorAll("script")).map(s => s.textContent);
                    #         const target = scripts.find(s => s.includes("initConfigurableSwatchOptions_"));
                    #         if (!target) return null;

                    #         const match = target.match(/initConfigurableSwatchOptions_(\\d+)/);
                    #         if (!match) return null;

                    #         const funcName = "initConfigurableSwatchOptions_" + match[1];
                    #         const func = window[funcName];
                    #         if (!func) return null;

                    #         const data = func();
                    #         const attr = Object.values(data.optionConfig.attributes)[0];

                    #         return attr.options.map(o => ({
                    #             label: o.label,
                    #             productId: o.products[0],
                    #             ean: o.skus ? o.skus[0] : null,
                    #             price: o.price
                    #         }));
                    #     }
                    # """)

                    # if ean_data:
                    #     print("✔ Variants detected")
                    #     for v in ean_data:
                    #         print(f" - {v['label']}: EAN={v['ean']} | Price={v['price']}€")

                    # else:
                    #     print("⚠ No variant EAN detected")

                    #     # ---- FALLBACK: extract from dataLayer ----
                    #     print("➡ Trying to extract EAN from dataLayer...")

                    #     ean_fallback = product_tab.evaluate("""
                    #         () => {
                    #             try {
                    #                 if (!window.dataLayer) return null;
                    #                 const ecom = window.dataLayer.find(d => d.ecommerce && d.ecommerce.items);
                    #                 if (!ecom) return null;
                    #                 return ecom.ecommerce.items[0].ean || null;
                    #             } catch(e) {
                    #                 return null;
                    #             }
                    #         }
                    #     """)

                    #     if ean_fallback:
                    #         print("✔ EAN found (no variants):", ean_fallback)
                    #     else:
                    #         print("❌ No EAN found in dataLayer")


                    print("⚠ Get One EAN detected")

                    # ---- FALLBACK: extract from dataLayer ----
                    print("➡ Trying to extract EAN from dataLayer...")

                    ean_fallback = product_tab.evaluate("""
                        () => {
                            try {
                                if (!window.dataLayer) return null;
                                const ecom = window.dataLayer.find(d => d.ecommerce && d.ecommerce.items);
                                if (!ecom) return null;
                                
                                const item = ecom.ecommerce.items[0];
                                return {
                                    ean: item.ean || null,
                                    price: item.price || null
                                };
                            } catch(e) {
                                return null;
                            }
                        }
                    """)

                    if ean_fallback:
                        print("✔ EAN found (no variants):", ean_fallback)
                        product_data["ean"] = ean_fallback["ean"]
                        product_data["prix_ht"] = ean_fallback["price"]
                        product_data["variation"] = "-"

                        self.save_scraped_product(product_data, scrap_reference_id)

                    else:
                        print("❌ No EAN found in dataLayer")

                    product_tab.close()

                # NEXT PAGE
                next_page = page.query_selector("li.item a[aria-label='Siguiente']")
                if next_page:
                    next_url = next_page.get_attribute("href")
                    print("\n➡ Moving to next page:", next_url)
                    page.goto(next_url)
                else:
                    print("\n✅ No more pages. Scraping complete.")
                    break

            browser.close()

# ---------------------------------------------------------------------------- #

def main():
    # database configuration #
    db_config = {
        'host': '127.0.0.1',
        'user': 'hary',
        'password': 'hary@4Xg!9#Tz&Pq7',
        'database': 'benchmark_cosma',
        # 'auth_plugin': 'caching_sha2_password'
    }

    categories = [
        {'nom': 'Parfum', 'url': 'https://www.primor.eu/es_es/perfumes'},
        {'nom': 'Coffret', 'url': 'https://www.primor.eu/es_es/cabello'},
        {'nom': 'Maquillage', 'url': 'https://www.primor.eu/es_es/maquillaje'},
        {'nom': 'Cosmetique', 'url': 'https://www.primor.eu/es_es/cosmetica'},
        {'nom': 'Parapharmacie', 'url': 'https://www.primor.eu/es_es/parafarmacia'},
        {'nom': 'Corps', 'url': 'https://www.primor.eu/es_es/corporales'}
    ]

    # init #
    scraper = PrimorScraperES(db_config)

    try:

        # connexion db #
        if not scraper.connect_db():
            print("Impossible de continuer sans connexion DB")
            return 1

        for cat in categories:
            print(f"Scraping catégorie: {cat['nom']}")

            # Créer une nouvelle référence de scraping #
            scrap_reference_id = scraper.create_scrap_reference(cat['url'])
            if not scrap_reference_id:
                print("Impossible de créer la référence de scraping")
                return 1

            # run scrapping
            scraper.run(cat['url'], scrap_reference_id)

            time.sleep(5)

    except Exception as e:
        print(f"Erreur lors du scraping: {e}")
        return 1
    finally:
        scraper.close()


if __name__ == "__main__":
    main()
