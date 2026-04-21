import mysql.connector
from datetime import datetime
from mysql.connector import Error
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup
from urllib.parse import urljoin
import json
import time
import re


class ParfumDreamsScraper:
    def __init__(self, db_config):
        self.db_config = db_config
        self.connection = None
        self.website_id = 19  # parfumDreams web site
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
        """Sauvegarde un produit avec gestion des deadlocks"""
        retries = 0
        while retries < self.max_retries:
            try:
                cursor = self.connection.cursor()

                # Vérifier si le produit existe déjà
                check_query = """
                    SELECT COUNT(*) FROM scraped_product 
                    WHERE web_site_id = %s AND ean = %s
                """
                cursor.execute(check_query, (self.website_id, product_data.get('ean', '')))
                exists = cursor.fetchone()[0] > 0

                if exists:
                    # Mise à jour si existant
                    update_query = """
                        UPDATE scraped_product 
                        SET vendor = %s, name = %s, type = %s, variation = %s, 
                            prix_ht = %s, currency = %s, url = %s, 
                            scrap_reference_id = %s, image_url = %s
                        WHERE web_site_id = %s AND ean = %s
                    """
                    update_values = (
                        product_data.get('vendor', 'N/A'),
                        product_data.get('name', 'N/A'),
                        product_data.get('product_type', 'N/A'),
                        product_data.get('variation', 'Standard'),
                        str(product_data.get('prix_ht', 0)),
                        '€',
                        product_data.get('url', 'N/A'),
                        scrap_reference_id,
                        product_data.get('image_url', 'N/A'),
                        self.website_id,
                        product_data.get('ean', '')
                    )
                    cursor.execute(update_query, update_values)
                else:
                    # Insertion si nouveau
                    insert_query = """
                        INSERT INTO scraped_product (
                            web_site_id, vendor, name, type, variation, 
                            prix_ht, currency, url, scrap_reference_id, image_url, ean
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """
                    insert_values = (
                        self.website_id,
                        product_data.get('vendor', 'N/A'),
                        product_data.get('name', 'N/A'),
                        product_data.get('product_type', 'N/A'),
                        product_data.get('variation', 'Standard'),
                        str(product_data.get('prix_ht', 0)),
                        '€',
                        product_data.get('url', 'N/A'),
                        scrap_reference_id,
                        product_data.get('image_url', 'N/A'),
                        product_data.get('ean', '')
                    )
                    cursor.execute(insert_query, insert_values)

                self.connection.commit()
                cursor.close()
                
                print(f"    ✅ Produit sauvegardé: {product_data.get('variation')} - {product_data.get('prix_ht', 0)}€ - EAN: {product_data.get('ean', 'N/A')}")
                return True

            except Error as e:
                if e.errno == 1213:  # Deadlock error
                    retries += 1
                    print(f"    ⚠️ Deadlock détecté, tentative {retries}/{self.max_retries}...")
                    time.sleep(1)
                    continue
                else:
                    print(f"    ❌ Erreur sauvegarde produit: {e}")
                    return False

        print(f"    ❌ Échec après {self.max_retries} tentatives")
        return False

    def close(self):
        """Ferme la connexion"""
        if self.connection and self.connection.is_connected():
            self.connection.close()
            print("Connexion MySQL fermée")

    def extract_variants_from_json_ld(self, soup, product_data, scrap_reference_id):
        """Extrait les variantes du JSON-LD et les sauvegarde"""
        variants = []
        
        try:
            # Chercher tous les scripts JSON-LD
            json_scripts = soup.find_all("script", {"type": "application/ld+json"})
            
            for script in json_scripts:
                try:
                    raw = script.string.strip()
                    if not raw:
                        continue
                    
                    data = json.loads(raw)

                    # Si c'est une liste, trouver le ProductGroup
                    if isinstance(data, list):
                        for item in data:
                            if item.get("@type") == "ProductGroup" and "hasVariant" in item:
                                data = item
                                break

                    # Vérifier si c'est un ProductGroup avec variantes
                    if isinstance(data, dict) and "hasVariant" in data:
                        print(f"    → {len(data['hasVariant'])} variantes trouvées")

                        for var in data["hasVariant"]:
                            try:
                                sku = var.get("sku", "")
                                ean = var.get("gtin13") or var.get("gtin14") or var.get("gtin") or ""
                                size = var.get("size", "")
                                
                                # Récupérer l'image
                                image = var.get("image", "")
                                if isinstance(image, list) and len(image) > 0:
                                    image = image[0]
                                
                                # Récupérer le prix
                                offers = var.get("offers", {})
                                if isinstance(offers, dict):
                                    price_spec = offers.get("priceSpecification", {})
                                    price = price_spec.get("price", "")
                                else:
                                    price = ""
                                
                                # URL de la variante
                                variant_url = offers.get("url", "") if isinstance(offers, dict) else ""

                                if price:
                                    try:
                                        price = float(price)
                                    except:
                                        price = 0.0

                                # Créer les données du produit pour cette variante
                                variant_data = product_data.copy()
                                variant_data["variation"] = size
                                variant_data["prix_ht"] = price
                                variant_data["image_url"] = image
                                variant_data["url"] = variant_url
                                variant_data["ean"] = ean

                                # Sauvegarder la variante
                                self.save_scraped_product(variant_data, scrap_reference_id)

                                variants.append({
                                    "sku": sku,
                                    "ean": ean,
                                    "size": size,
                                    "price": price,
                                    "url": variant_url,
                                    "image": image
                                })

                            except Exception as e:
                                print(f"    ⚠️ Erreur traitement variante: {e}")
                                continue

                        # Afficher les variantes trouvées
                        for v in variants:
                            print(
                                f"      → Size: {v['size']} | EAN: {v['ean']} | Price: {v['price']}€"
                            )
                        
                        break  # Sortir après avoir trouvé les variantes

                except json.JSONDecodeError as e:
                    continue
                except Exception as e:
                    continue
                    
        except Exception as e:
            print(f"    ❌ Erreur extraction JSON-LD: {e}")
        
        return variants

    def run(self, url, scrap_reference_id):
        with sync_playwright() as p:
            # Configuration du navigateur avec options anti-timeout
            browser = p.chromium.launch(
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
                ignore_https_errors=True,
                locale="nl-BE",
                timezone_id="Europe/Brussels"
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
                page.wait_for_selector('[data-testid="uc-accept-all-button"]', timeout=5000)
                page.click('[data-testid="uc-accept-all-button"]')
                print("🍪 Cookies acceptés/refusés")
                page.wait_for_timeout(1000)
            except:
                print("🍪 Pas de bannière cookies détectée")

            page_num = 1
            consecutive_errors = 0
            total_products = 0
            total_variants = 0

            while page_num <= self.max_pages_per_category:
                print(f"\n📄 Page {page_num} - Attente chargement produits...")
                
                # Attente des produits - CORRECTION: utiliser .product-box
                try:
                    page.wait_for_selector(".product-box", timeout=15000)
                    
                    # Trouver les conteneurs de produits
                    product_containers = page.query_selector_all(".product-box > div.w-full.p-2")
                    
                    if not product_containers:
                        print("⚠️ Aucun produit trouvé sur cette page")
                        break
                        
                    print(f"📦 {len(product_containers)} produits trouvés")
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
                page_variants = 0
                
                for i, container in enumerate(product_containers, start=1):
                    try:
                        print(f"\n  [{i}/{len(product_containers)}] Traitement produit...")
                        
                        # Récupérer le lien du produit
                        link = container.query_selector("a")
                        if not link:
                            print(f"  ⚠️ Lien produit non trouvé")
                            continue

                        href = urljoin("https://www.parfumdreams.be", link.get_attribute("href"))
                        print(f"  🔗 URL: {href}")

                        # Ouvrir le produit dans un nouvel onglet avec timeout
                        product_tab = context.new_page()
                        product_tab.set_default_timeout(20000)
                        
                        try:
                            product_tab.goto(href, timeout=20000, wait_until="domcontentloaded")
                            # Attendre que le contenu principal soit chargé
                            product_tab.wait_for_selector("h1.flex.flex-col, .product-detail", timeout=10000)
                        except Exception as e:
                            print(f"  ❌ Erreur chargement produit: {e}")
                            product_tab.close()
                            continue

                        # Attendre un peu pour que le JSON-LD soit chargé
                        product_tab.wait_for_timeout(1500)

                        # Récupérer le contenu
                        content = product_tab.content()
                        soup = BeautifulSoup(content, "html.parser")

                        # ---------- BASIC PRODUCT INFO ----------
                        try:
                            vendor_elem = soup.select_one("h1.flex.flex-col span.font-bold")
                            vendor = vendor_elem.get_text(strip=True) if vendor_elem else "N/A"
                        except:
                            vendor = "N/A"
                        print(f"  🏷️ Vendor: {vendor}")

                        try:
                            name_elem = soup.select_one("h1.flex.flex-col span.text-2xl")
                            product_name = name_elem.get_text(strip=True) if name_elem else "N/A"
                        except:
                            product_name = "N/A"
                        print(f"  📝 Nom: {product_name[:50]}...")

                        try:
                            type_elem = soup.select_one('span.col-span-full > span.block.text-darkgraystrong.text-sm')
                            product_type = type_elem.get_text(strip=True) if type_elem else "N/A"
                        except:
                            product_type = "N/A"
                        print(f"  📦 Type: {product_type}")

                        try:
                            img_elem = soup.select_one('img.w-full.h-full.object-contain.object-center')
                            product_image = img_elem.get("src") if img_elem else ""
                            if product_image and product_image.startswith("//"):
                                product_image = "https:" + product_image
                        except:
                            product_image = ""
                        print(f"  🖼️ Image: {product_image[:50]}...")

                        # Données de base du produit
                        base_product_data = {
                            "vendor": vendor,
                            "name": product_name,
                            "product_type": product_type,
                            "variation": "",
                            "prix_ht": 0,
                            "image_url": product_image,
                            "url": href,
                            "ean": ""
                        }

                        # ---------- VARIANTS (JSON-LD SCRAPING) ----------
                        variants = self.extract_variants_from_json_ld(soup, base_product_data, scrap_reference_id)
                        
                        if variants:
                            page_variants += len(variants)
                            total_variants += len(variants)
                            page_products += 1
                            total_products += 1
                        else:
                            print("  ⚠️ Aucune variante trouvée, recherche du prix simple...")
                            
                            # Fallback: chercher le prix simple
                            try:
                                price_elem = soup.select_one('p.font-bold.text-lg span.whitespace-pre')
                                if price_elem:
                                    price_text = price_elem.get_text(strip=True).replace('€', '').replace(',', '.').strip()
                                    try:
                                        price = float(price_text)
                                    except:
                                        price = 0
                                    
                                    base_product_data["variation"] = "Standard"
                                    base_product_data["prix_ht"] = price
                                    base_product_data["ean"] = ""
                                    
                                    if self.save_scraped_product(base_product_data, scrap_reference_id):
                                        page_products += 1
                                        total_products += 1
                                        print(f"  ✅ Version standard sauvegardée: {price}€")
                            except Exception as e:
                                print(f"  ⚠️ Erreur extraction prix simple: {e}")

                        product_tab.close()
                        time.sleep(1)  # Petite pause entre les produits

                    except Exception as e:
                        print(f"  ❌ Erreur traitement produit {i}: {e}")
                        continue

                print(f"\n📊 Page {page_num}: {page_products} produits traités, {page_variants} variantes sauvegardées")

                # ---------- PAGINATION ----------
                try:
                    next_page = page.query_selector('a[id="nextPage"]')
                    if next_page and page_num < self.max_pages_per_category:
                        next_url = urljoin("https://www.parfumdreams.be", next_page.get_attribute("href"))
                        if next_url:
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

            print(f"\n✨ Scraping terminé! Total: {total_products} produits, {total_variants} variantes")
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
        'autocommit': False  # Désactiver autocommit pour mieux gérer les transactions
    }

    categories = [
        {'nom': 'Parfum femme', 'url': 'https://www.parfumdreams.be/Parfum/Damesgeuren'},
        {'nom': 'Parfum homme', 'url': 'https://www.parfumdreams.be/Parfum/Herengeuren'},
        {'nom': 'Parfum luxe', 'url': 'https://www.parfumdreams.be/Parfum/Luxe-parfum'},
        {'nom': 'Soin visage', 'url': 'https://www.parfumdreams.be/Gezicht/Gezichtsverzorging'},
        {'nom': 'Maquillage', 'url': 'https://www.parfumdreams.be/Make-up/Teint'},
        {'nom': 'Soins hommes', 'url': 'https://www.parfumdreams.be/Mannen/Gezichtsverzorging'},
        {'nom': 'Droguerie', 'url': 'https://www.parfumdreams.be/Drogisterij/Gezichtsverzorging'}
    ]

    # Filtrer les catégories avec URL valide
    categories = [cat for cat in categories if cat['url']]

    # init #
    scraper = ParfumDreamsScraper(db_config)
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
                import traceback
                traceback.print_exc()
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
