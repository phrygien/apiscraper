import mysql.connector
from datetime import datetime
from mysql.connector import Error
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup
from urllib.parse import urljoin
import json
import time


class ParfumDreamsScraper:
    def __init__(self, db_config):
        self.db_config = db_config
        self.connection = None
        self.website_id = 16  # parfumDreams web site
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
                viewport={"width": 1280, "height": 900}
            )

            # Évite les timeouts
            context.set_default_timeout(120000)  
            context.set_default_navigation_timeout(120000)

            page = context.new_page()
            page.goto(url)

            # Handle cookie banner
            try:
                page.wait_for_selector('[data-testid="uc-accept-all-button"]', timeout=8000)
                page.click('[data-testid="uc-accept-all-button"]')
                print("✔ Cookies accepted/refused")
            except:
                print("❌ No cookie banner detected")

            page_count = 1
            
            while True:
                print(f"\n--- Scraping page {page_count} ---")
                
                # Wait for products to load
                page.wait_for_selector(".product-box", timeout=30000)
                
                # Find all product containers - each product is in a div with class "w-full p-2"
                product_containers = page.query_selector_all(".product-box > div.w-full.p-2")
                print(f"Found {len(product_containers)} products on this page.")

                for i, container in enumerate(product_containers, start=1):
                    product_data = {}

                    # Find the link inside each product container
                    link = container.query_selector("a")
                    if not link:
                        print(f"[{i}] No link found in product")
                        continue

                    href = urljoin("https://www.parfumdreams.fr", link.get_attribute("href"))
                    print(f"\n[{i}] Product URL:", href)

                    product_tab = None
                    
                    try:
                        product_tab = context.new_page()
                        product_tab.goto(href)
                        product_tab.wait_for_timeout(2000)

                        soup = BeautifulSoup(product_tab.content(), "html.parser")

                        # ---------- BASIC PRODUCT INFO ----------
                        vendor = soup.select_one("h1.flex.flex-col span.font-bold")
                        vendor = vendor.get_text(strip=True) if vendor else "No brand"
                        print("Vendor:", vendor)

                        product_name = soup.select_one("h1.flex.flex-col span.text-2xl")
                        product_name = product_name.get_text(strip=True) if product_name else "No name"
                        print("Product name:", product_name)

                        product_type = soup.select_one('span.col-span-full > span.block.text-darkgraystrong.text-sm')
                        product_type = product_type.get_text(strip=True) if product_type else "No type"
                        print("Product type:", product_type)

                        product_image = soup.select_one('img.w-full.h-full.object-contain.object-center')
                        product_image = product_image["src"] if product_image and product_image.has_attr("src") else ""
                        print("Product image:", product_image)

                        product_data["vendor"] = vendor
                        product_data["name"] = product_name
                        product_data["product_type"] = product_type
                        product_data["image_url"] = product_image

                        # ---------- VARIANTS (JSON-LD SCRAPING) ----------
                        ld_json_blocks = soup.find_all("script", {"type": "application/ld+json"})
                        variants_found = False

                        for ld_json_block in ld_json_blocks:
                            if not ld_json_block.string:
                                continue
                                
                            try:
                                raw = ld_json_block.string.strip()
                                data = json.loads(raw)

                                if isinstance(data, list):
                                    # Try to find ProductGroup or Product
                                    for item in data:
                                        if item.get("@type") in ["ProductGroup", "Product"] and "hasVariant" in item:
                                            data = item
                                            break

                                if isinstance(data, dict) and "hasVariant" in data:
                                    print(f"→ Found {len(data['hasVariant'])} variants")
                                    variants_found = True

                                    for var in data["hasVariant"]:
                                        sku = var.get("sku", "")
                                        ean = var.get("gtin13", "") or var.get("gtin12", "") or var.get("gtin8", "") or var.get("gtin", "")
                                        size = var.get("size", "") or var.get("name", "")

                                        image = var.get("image", "")
                                        if isinstance(image, list) and image:
                                            image = image[0]

                                        offers = var.get("offers", {})
                                        if isinstance(offers, list) and offers:
                                            offers = offers[0]
                                            
                                        price = offers.get("price", "") or offers.get("priceSpecification", {}).get("price", "")
                                        
                                        variant_url = offers.get("url", "") or var.get("url", "")

                                        # Créer une copie des données de base pour chaque variante
                                        variant_data = product_data.copy()
                                        variant_data["variation"] = size
                                        variant_data["prix_ht"] = price
                                        variant_data["image_url"] = image or product_image
                                        variant_data["url"] = variant_url or href
                                        variant_data["ean"] = ean

                                        self.save_scraped_product(variant_data, scrap_reference_id)

                                        print(f"  Variant → Size: {size} | SKU: {sku} | EAN: {ean} | Price: {price}")

                            except Exception as e:
                                print(f"JSON-LD parsing error for block: {e}")
                                continue

                        if not variants_found:
                            print("⚠ No variants found in JSON-LD")
                            
                            # Fallback: save product with basic info if no variants
                            product_data["variation"] = "Standard"
                            product_data["prix_ht"] = "0"
                            product_data["url"] = href
                            product_data["ean"] = ""
                            self.save_scraped_product(product_data, scrap_reference_id)

                    except Exception as e:
                        print(f"❌ Error processing product {href}: {e}")

                    finally:
                        if product_tab:
                            product_tab.close()

                # ---------- PAGINATION ----------
                try:
                    next_page = page.query_selector('a[id="nextPage"]')
                    if next_page:
                        next_url = urljoin("https://www.parfumdreams.fr", next_page.get_attribute("href"))
                        print(f"\n➡ Moving to page {page_count + 1}: {next_url}")
                        page.goto(next_url)
                        page.wait_for_timeout(3000)  # Give some time for the next page to load
                        page_count += 1
                    else:
                        print("\n✅ No more pages. Scraping complete.")
                        break
                        
                except Exception as e:
                    print(f"❌ Pagination error: {e}")
                    break

            browser.close()


# ---------------------------------------------------------------------------------------------- #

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
        {'nom': 'Parfume femme', 'url': 'https://www.parfumdreams.fr/Parfums/Parfums-femme'},
        {'nom': 'Parfume pays', 'url': 'https://www.parfumdreams.fr/Parfums/Parfums-par-pays'},
        {'nom': 'Parfume homme', 'url': 'https://www.parfumdreams.fr/Parfums/Parfums-homme'},
        {'nom': 'Parfume luxe', 'url': 'https://www.parfumdreams.fr/Parfums/Parfums-de-luxe'},
        {'nom': 'Parfume note', 'url': 'https://www.parfumdreams.fr/Parfums/Notes-de-parfum'},
        {'nom': 'Parfume interieur', 'url': 'https://www.parfumdreams.fr/Parfums/Parfums-dinterieur'},
        {'nom': 'Soin visage', 'url': 'https://www.parfumdreams.fr/Visage/Soin-visage'},
        {'nom': 'Masque visage', 'url': 'https://www.parfumdreams.fr/Visage/Masque-visage'},
        {'nom': 'Serum visage', 'url': 'https://www.parfumdreams.fr/Visage/Serum-visage'},
        {'nom': 'Nettoyant visage', 'url': 'https://www.parfumdreams.fr/Visage/Nettoyant-visage'},
        {'nom': 'Contour yeux', 'url': 'https://www.parfumdreams.fr/Visage/Soin-contour-des-yeux'},
        {'nom': 'Accessoires beaute', 'url': 'https://www.parfumdreams.fr/Visage/Accessoires-beaute'},
        {'nom': 'Soin des levres', 'url': 'https://www.parfumdreams.fr/Visage/Soin-des-levres'},
        {'nom': 'Solaire visage', 'url': 'https://www.parfumdreams.fr/Visage/Creme-solaire-visage'},
        {'nom': 'Soin type peau', 'url': 'https://www.parfumdreams.fr/Visage/Soin-par-type-de-peau'},
        {'nom': 'Soin du corps', 'url': 'https://www.parfumdreams.fr/Corps/Soin-du-corps'},
        {'nom': 'Coffret soins de beaute', 'url': 'https://www.parfumdreams.fr/Corps/Coffrets-soins-de-beaute'},
        {'nom': 'Nettoyage corps', 'url': 'https://www.parfumdreams.fr/Corps/Nettoyage-corps'},
        {'nom': 'Accessoires corps', 'url': 'https://www.parfumdreams.fr/Corps/Accessoires-de-beaute'},
        {'nom': 'Soins main', 'url': 'https://www.parfumdreams.fr/Corps/Soin-des-mains'},
        {'nom': 'Protection solaire', 'url': 'https://www.parfumdreams.fr/Corps/Protection-soilaire'},
        {'nom': 'Soin des pieds', 'url': 'https://www.parfumdreams.fr/Corps/Soin-des-pieds'},
        {'nom': 'Epilation', 'url': 'https://www.parfumdreams.fr/Corps/Epilation'},
        {'nom': 'Soin ongles', 'url': 'https://www.parfumdreams.fr/Corps/Soin-des-ongles'},
        {'nom': 'Bain', 'url': 'https://www.parfumdreams.fr/Corps/Bain'},
        {'nom': 'Shampooings', 'url': 'https://www.parfumdreams.fr/Cheveux/Shampooings'},
        {'nom': 'Apres - Shampooings', 'url': 'https://www.parfumdreams.fr/Cheveux/Apres-shampooings'},
        {'nom': 'Produits coiffage', 'url': 'https://www.parfumdreams.fr/Cheveux/Produits-de-coiffage'},
        {'nom': 'Soins cheveux', 'url': 'https://www.parfumdreams.fr/Cheveux/Masques-et-soins-cheveux'},
        {'nom': 'Soins cheveux sans rincage', 'url': 'https://www.parfumdreams.fr/Cheveux/Soins-cheveux-sans-rincage'},
        {'nom': 'Soins cheveux et peignes', 'url': 'https://www.parfumdreams.fr/Cheveux/Brosses-a-cheveux-et-peignes'},
        {'nom': 'Soins cuir chevelu', 'url': 'https://www.parfumdreams.fr/Cheveux/Soins-cuir-chevelu'},
        {'nom': 'Accessoires cheveux', 'url': 'https://www.parfumdreams.fr/Cheveux/Accessoires-cheveux'},
        {'nom': 'Soins par type de cheveux', 'url': 'https://www.parfumdreams.fr/Cheveux/Soins-par-type-de-cheveux'},
        {'nom': 'Maquillage teint', 'url': 'https://www.parfumdreams.fr/Maquillage/Teint'},
        {'nom': 'Pinceaux maquillage', 'url': 'https://www.parfumdreams.fr/Maquillage/Pinceaux-maquillage'},
        {'nom': 'Maquillage Yeux', 'url': 'https://www.parfumdreams.fr/Maquillage/Yeux'},
        {'nom': 'Accessoires sourcils', 'url': 'https://www.parfumdreams.fr/Maquillage/Accessoires-sourcils'},
        {'nom': 'Sourcils', 'url': 'https://www.parfumdreams.fr/Maquillage/Sourcils'},
        {'nom': 'Maquillage waterproof', 'url': 'http://parfumdreams.fr/Maquillage/Maquillage-waterproof'},
        {'nom': 'Maquillage levres', 'url': 'https://www.parfumdreams.fr/Maquillage/Levres'},
        {'nom': 'Maquillage produits phares', 'url': 'https://www.parfumdreams.fr/Maquillage/Produits-phares'},
        {'nom': 'Maquillage Ongles', 'url': 'https://www.parfumdreams.fr/Maquillage/Ongles'},
        {'nom': 'Maquillage Format voyage', 'url': 'https://www.parfumdreams.fr/Maquillage/Format-voyage'},
        {'nom': 'Soins hommes soins visage', 'url': 'https://www.parfumdreams.fr/Soins-hommes/Soins-visage'},
        {'nom': 'Soins hommes Rasage', 'url': 'https://www.parfumdreams.fr/Soins-hommes/Rasage'},
        {'nom': 'Soins barbe', 'url': 'https://www.parfumdreams.fr/Soins-hommes/Soins-barbe'},
        {'nom': 'Soins homme cheveux', 'url': 'https://www.parfumdreams.fr/Soins-hommes/Cheveux'},
        {'nom': 'Soins homme corps', 'url': 'https://www.parfumdreams.fr/Soins-hommes/Soins-corps'},
        {'nom': 'Soins du visage', 'url': 'https://www.parfumdreams.fr/Droguerie/Soin-du-visage'},
        {'nom': 'Droguerie cheveux', 'url': 'https://www.parfumdreams.fr/Droguerie/Cheveux'},
        {'nom': 'Droguerie soin du corps', 'url': 'https://www.parfumdreams.fr/Droguerie/Soin-du-corps'},
        {'nom': 'Droguerie maquillage', 'url': 'https://www.parfumdreams.fr/Droguerie/Maquillage'},
        {'nom': 'Droguerie parfum', 'url': 'https://www.parfumdreams.fr/Droguerie/Parfum'},
        {'nom': 'Nature visage', 'url': 'https://www.parfumdreams.fr/Nature/Visage'},
        {'nom': 'Nature cosmetiques', 'url': 'https://www.parfumdreams.fr/Nature/Cosmetiques-naturels-certifies'},
        {'nom': 'Nature Parfum', 'url': 'https://www.parfumdreams.fr/Nature/Parfum'},
        {'nom': 'Nature Maquillage', 'url': 'https://www.parfumdreams.fr/Nature/Maquillage'},
        {'nom': 'Nature Corps', 'url': 'https://www.parfumdreams.fr/Nature/Corps'},
        {'nom': 'Nature Cheveux', 'url': 'https://www.parfumdreams.fr/Nature/Cheveux'},
        {'nom': 'Sante raffermissement', 'url': 'https://www.parfumdreams.fr/Sante/Bien-etre-et-raffermissement'},
        {'nom': 'coffret', 'url': 'https://www.parfumdreams.fr/Cadeaux'},
    ]

    # init #
    scraper = ParfumDreamsScraper(db_config)

    try:
        # connexion db #
        if not scraper.connect_db():
            print("Impossible de continuer sans connexion DB")
            return 1

        for cat in categories:
            print(f"\n{'='*50}")
            print(f"Scraping catégorie: {cat['nom']}")
            print(f"URL: {cat['url']}")
            print(f"{'='*50}")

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
