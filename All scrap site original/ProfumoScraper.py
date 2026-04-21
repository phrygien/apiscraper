import mysql.connector
from datetime import datetime
from mysql.connector import Error
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse, parse_qs
import json
import re
import time  # IMPORTANT: ajouter cet import


class Scraper:
    def __init__(self, db_config):
        self.db_config = db_config
        self.connection = None
        self.website_id = 23  # web site
        self.headless = True
        self.page_timeout = 30000  # Timeout global de 30 secondes
        self.navigation_timeout = 45000  # Timeout navigation de 45 secondes
        self.max_retries = 3
        self.max_pages_per_category = 50  # Limite de pages par catégorie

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
                DELETE FROM scraped_product WHERE web_site_id = %s AND ean = %s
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
            
            print(f"    ✅ Sauvegardé: {product_data.get('variation', 'Standard')} - {prix_ht}€ - EAN: {ean}")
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
            # Configuration du navigateur avec options anti-timeout
            browser = p.chromium.launch(
                channel="chromium", 
                headless=self.headless,
                args=[
                    '--disable-dev-shm-usage',
                    '--no-sandbox',
                    '--disable-setuid-sandbox',
                    '--disable-web-security',
                    '--disable-features=IsolateOrigins,site-per-process'
                ]
            )
            
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                viewport={"width": 1280, "height": 900},
                ignore_https_errors=True
            )

            # Définir les timeouts
            context.set_default_timeout(self.page_timeout)
            context.set_default_navigation_timeout(self.navigation_timeout)

            page = context.new_page()
            
            print(f"\n🚀 Navigation vers: {url}")
            
            # Navigation avec timeout explicite
            try:
                page.goto(url, timeout=60000, wait_until="domcontentloaded")
                print("✅ Page chargée")
            except Exception as e:
                print(f"❌ Erreur chargement page: {e}")
                browser.close()
                return

            # Attendre que la page soit stable
            page.wait_for_timeout(2000)

            # Handle cookie banner avec timeout court
            try:
                page.wait_for_selector('button[data-cookie-bar="simpleAccept"]', timeout=5000)
                page.click('button[data-cookie-bar="simpleAccept"]')
                print("🍪 Cookies acceptés")
                page.wait_for_timeout(1000)
            except:
                print("🍪 Pas de bannière cookies détectée")

            # Handle form banner avec timeout court
            try:
                page.wait_for_selector('.close_popup .close_button', timeout=5000)
                page.click('.close_popup .close_button')
                print("📋 Popup fermé")
                page.wait_for_timeout(1000)
            except:
                print("📋 Pas de popup détecté")

            page_num = 1
            consecutive_errors = 0
            total_products = 0

            while page_num <= self.max_pages_per_category:
                print(f"\n📄 Page {page_num} - Attente chargement produits...")
                
                # Attente des produits avec timeout
                try:
                    page.wait_for_selector(".row.catalog-row div", timeout=15000)
                    product_elements = page.query_selector_all(".row.catalog-row div")
                    
                    # Filtrer pour ne garder que les éléments qui ont un lien produit
                    valid_products = []
                    for product in product_elements:
                        link = product.query_selector('a.product-link')
                        if link:
                            valid_products.append(product)
                    
                    if not valid_products:
                        print("⚠️ Aucun produit trouvé sur cette page")
                        break
                        
                    print(f"📦 {len(valid_products)} produits trouvés")
                    consecutive_errors = 0
                    
                except Exception as e:
                    print(f"⚠️ Timeout chargement produits: {e}")
                    consecutive_errors += 1
                    
                    if consecutive_errors >= self.max_retries:
                        print("❌ Trop d'erreurs consécutives, arrêt")
                        break
                    
                    # Tentative de rechargement
                    try:
                        page.reload(timeout=30000)
                        page.wait_for_timeout(2000)
                        continue
                    except:
                        break

                # Scraping des produits individuels
                page_products = 0
                
                for i, product in enumerate(valid_products, start=1):
                    try:
                        print(f"\n  [{i}/{len(valid_products)}] Traitement produit...")
                        
                        # Récupérer le lien du produit
                        link = product.query_selector('a.product-link')
                        if not link:
                            print(f"  ⚠️ Lien produit non trouvé")
                            continue

                        href = link.get_attribute("href")
                        if not href:
                            continue
                            
                        href = "https://www.casadelprofumo.it" + href 
                        print(f"  🔗 URL: {href}")

                        # Ouvrir le produit dans un nouvel onglet avec timeout
                        product_tab = context.new_page()
                        product_tab.set_default_timeout(20000)
                        
                        try:
                            product_tab.goto(href, timeout=20000, wait_until="domcontentloaded")
                            # Attendre que le contenu principal soit chargé
                            product_tab.wait_for_selector("span.product-producer-name, span.h1", timeout=10000)
                        except Exception as e:
                            print(f"  ❌ Erreur chargement produit: {e}")
                            product_tab.close()
                            continue

                        # Attendre un peu pour que le contenu soit stable
                        product_tab.wait_for_timeout(1500)

                        # Récupérer le contenu
                        content = product_tab.content()
                        soup = BeautifulSoup(content, "html.parser")

                        # ---------- EXTRACTION DES DONNÉES PRODUIT ----------
                        
                        # Vendor
                        try:
                            vendor = soup.select_one("span.product-producer-name a")
                            vendor_name = vendor.get_text(strip=True) if vendor else "N/A"
                        except:
                            vendor_name = "N/A"
                        print(f"  🏷️ Vendor: {vendor_name}")

                        # Nom du produit
                        try:
                            h1_tag = soup.select_one("span.h1")
                            product_name = h1_tag.get_text(strip=True) if h1_tag else "N/A"
                        except:
                            product_name = "N/A"
                        print(f"  📝 Nom: {product_name[:50]}...")

                        # Type et variation
                        try:
                            type_element = soup.select_one("span.h3")
                            type_text = type_element.get_text(strip=True) if type_element else ""
                            if type_text:
                                parts = type_text.split('-')
                                product_type = parts[0].strip() if len(parts) > 0 else "N/A"
                                variation = parts[-1].strip() if len(parts) > 1 else "Standard"
                            else:
                                product_type = "N/A"
                                variation = "Standard"
                        except:
                            product_type = "N/A"
                            variation = "Standard"
                        print(f"  📦 Type: {product_type}")
                        print(f"  📏 Variation: {variation}")

                        # Prix
                        try:
                            price_element = soup.select_one('.product-price-block p.price')
                            if price_element:
                                price_text = price_element.get_text(strip=True)
                                price_match = re.search(r"(\d+[.,]?\d*)", price_text)
                                if price_match:
                                    price = float(price_match.group(1).replace(",", "."))
                                else:
                                    price = 0.0
                            else:
                                price = 0.0
                        except:
                            price = 0.0
                        print(f"  💰 Prix: {price}€")

                        # Image
                        try:
                            image_element = product_tab.query_selector('a[data-rel="gallery"] img')
                            if image_element:
                                product_image = image_element.get_attribute("src")
                                if product_image:
                                    if product_image.startswith("/"):
                                        product_image = "https://www.casadelprofumo.it" + product_image
                                else:
                                    product_image = "N/A"
                            else:
                                product_image = "N/A"
                        except:
                            product_image = "N/A"
                        print(f"  🖼️ Image: {product_image[:50]}...")

                        # EAN/GTIN
                        gtin = None
                        try:
                            for script in soup.find_all("script", {"type": "application/ld+json"}):
                                try:
                                    data = json.loads(script.string)
                                    if isinstance(data, dict) and data.get("@type") == "Product":
                                        gtin = data.get("gtin13") or data.get("gtin14") or data.get("gtin") or data.get("sku")
                                        if gtin:
                                            break
                                except:
                                    continue
                        except:
                            pass

                        print(f"  🔢 EAN: {gtin}")

                        # Préparer les données pour sauvegarde
                        product_data = {
                            "vendor": vendor_name,
                            "name": product_name,
                            "product_type": product_type,
                            "variation": variation,
                            "prix_ht": price,
                            "image_url": product_image,
                            "url": href,
                            "ean": gtin if gtin else ""
                        }

                        # Sauvegarder le produit
                        if self.save_scraped_product(product_data, scrap_reference_id):
                            page_products += 1
                            total_products += 1

                        product_tab.close()
                        time.sleep(1)  # Petite pause entre les produits

                    except Exception as e:
                        print(f"  ❌ Erreur traitement produit {i}: {e}")
                        continue

                print(f"\n📊 Page {page_num}: {page_products} produits sauvegardés")

                # ---------- PAGINATION ----------
                try:
                    next_page = page.query_selector('a.btn.btn-pager.btn-pager-next')
                    if next_page and page_num < self.max_pages_per_category:
                        next_url = next_page.get_attribute("href")
                        if next_url:
                            # Construire l'URL complète de la page suivante
                            if next_url.startswith('/'):
                                next_url = "https://www.casadelprofumo.it" + next_url
                            elif not next_url.startswith('http'):
                                # Si c'est un paramètre comme ?p=2
                                base_url = url.split('?')[0]
                                next_url = base_url + next_url
                            
                            print(f"\n➡ Page suivante: {next_url}")
                            
                            try:
                                page.goto(next_url, timeout=30000, wait_until="domcontentloaded")
                                page.wait_for_timeout(2000)
                                page_num += 1
                            except Exception as e:
                                print(f"❌ Erreur navigation: {e}")
                                break
                        else:
                            print("\n✅ Plus de pages. Scraping terminé.")
                            break
                    else:
                        print("\n✅ Plus de pages. Scraping terminé.")
                        break
                        
                except Exception as e:
                    print(f"❌ Erreur pagination: {e}")
                    break

            print(f"\n✨ Scraping terminé! Total produits: {total_products}")
            browser.close()


# ---------------------------------------------------------------------------------------------- #

def main():
    # database configuration #
    db_config = {
        'host': '127.0.0.1',
        'user': 'hary',
        'password': 'hary@4Xg!9#Tz&Pq7',
        'database': 'benchmark_cosma',
        'connection_timeout': 300,  # Timeout connexion MySQL
        'autocommit': True
    }

    categories = [
        {'nom': 'Parfums', 'url': 'https://www.casadelprofumo.it/profumi/'},
        {'nom': 'Coffrets', 'url': 'https://www.casadelprofumo.it/set-regalo/'},
        {'nom': 'Orient', 'url': 'https://www.casadelprofumo.it/oriental-court/'},
        {'nom': 'Soin', 'url': 'https://www.casadelprofumo.it/cosmetici-per-la-pelle/'},
        {'nom': 'Corps', 'url': 'https://www.casadelprofumo.it/corpo/'},
        {'nom': 'K-Beauté', 'url': 'https://www.casadelprofumo.it/cosmetici-coreani/'},
        {'nom': 'Skin care', 'url': 'https://www.casadelprofumo.it/capelli/'},
        {'nom': 'Cosmétique', 'url': 'https://www.casadelprofumo.it/trucco-cosmetici-decorativi/'}
    ]

    # init #
    scraper = Scraper(db_config)
    start_time = time.time()

    try:
        # connexion db #
        if not scraper.connect_db():
            print("❌ Impossible de continuer sans connexion DB")
            return 1

        for idx, cat in enumerate(categories, 1):
            print(f"\n{'='*60}")
            print(f"🎯 Catégorie {idx}/{len(categories)}: {cat['nom']}")
            print(f"🔗 URL: {cat['url']}")
            print(f"{'='*60}")

            # Créer une nouvelle référence de scraping #
            scrap_reference_id = scraper.create_scrap_reference(cat['url'])
            if not scrap_reference_id:
                print(f"❌ Impossible de créer la référence pour {cat['nom']}")
                continue

            # run scrapping
            try:
                scraper.run(cat['url'], scrap_reference_id)
            except Exception as e:
                print(f"❌ Erreur scraping {cat['nom']}: {e}")
                continue

            # Pause entre les catégories
            if idx < len(categories):
                print(f"\n⏸️ Pause de 10 secondes...")
                time.sleep(10)

        elapsed_time = time.time() - start_time
        print(f"\n✅ Scraping COMPLET en {elapsed_time:.2f} secondes!")
        return 0

    except Exception as e:
        print(f"\n❌ Erreur fatale: {e}")
        import traceback
        traceback.print_exc()
        return 1
    finally:
        scraper.close()
        print("🔚 Programme terminé")


if __name__ == "__main__":
    main()
