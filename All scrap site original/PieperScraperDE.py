import mysql.connector
from datetime import datetime
from mysql.connector import Error
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse, parse_qs
import json
import re
import time


class Scraper:
    def __init__(self, db_config):
        self.db_config = db_config
        self.connection = None
        self.website_id = 21  # Pieper DE web site
        self.headless = True
        self.max_retries = 3
        self.page_timeout = 30000

    def connect_db(self):
        try:
            self.connection = mysql.connector.connect(**self.db_config)
            if self.connection.is_connected():
                print("Database connection success")
                return True
        except Error as e:
            print(f"Database connection refused: {e}")
            return False

    def create_scrap_reference(self, url):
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
        try:
            cursor = self.connection.cursor()

            # Suppression des doublons
            delete_query = """
                DELETE FROM scraped_product WHERE web_site_id = %s AND ean = %s
            """
            delete_values = (
                self.website_id,
                product_data.get('ean', '')
            )
            cursor.execute(delete_query, delete_values)
            self.connection.commit()

            # Insertion
            query = """
                INSERT INTO scraped_product (
                    web_site_id, vendor, name, type, variation, 
                    prix_ht, currency, url, scrap_reference_id, image_url, ean
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """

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
            
            print(f"  ✅ Sauvegardé: {variation} - {prix_ht}€ - EAN: {ean}")
            return True

        except Error as e:
            print(f"Erreur sauvegarde produit: {e}")
            return False

    def close(self):
        if self.connection and self.connection.is_connected():
            self.connection.close()
            print("Connexion MySQL fermée")

    def extract_product_info(self, soup):
        """Extrait les informations du produit depuis le HTML (gère les deux structures)"""
        vendor = "N/A"
        name = "N/A"
        product_type = "N/A"
        
        try:
            # STRUCTURE 1: h1 avec classe product-name (Chanel, etc.)
            product_name_elem = soup.find("h1", class_="product-name")
            
            if product_name_elem:
                print("        📝 Structure 1 détectée (product-name)")
                # Extraire la marque (brand)
                brand_span = product_name_elem.find("span", class_="brand-name")
                if brand_span:
                    # Chercher d'abord dans le meta content
                    meta_brand = brand_span.find("meta", {"itemprop": "name"})
                    if meta_brand:
                        vendor = meta_brand.get("content", "N/A")
                    else:
                        # Sinon prendre le texte du span
                        brand_text = brand_span.find("span")
                        if brand_text:
                            vendor = brand_text.get_text(strip=True)
                
                # Extraire le line-name (sous-marque/catégorie/type)
                line_span = product_name_elem.find("span", class_="line-name")
                if line_span:
                    product_type = line_span.get_text(strip=True)
                
                # Extraire le real-name (nom réel du produit)
                real_span = product_name_elem.find("span", class_="real-name")
                if real_span:
                    name = real_span.get_text(strip=True)
            
            # STRUCTURE 2: h1 simple avec product--supplier-link (Givenchy, etc.)
            if vendor == "N/A" or name == "N/A" or product_type == "N/A":
                h1_elem = soup.find("h1")
                if h1_elem:
                    print("        📝 Structure 2 détectée (h1 simple)")
                    
                    # Chercher le fournisseur (marque)
                    supplier_link = h1_elem.find("a", class_="product--supplier-link")
                    if supplier_link:
                        supplier_span = supplier_link.find("span", class_="product--supplier-label")
                        if supplier_span:
                            vendor = supplier_span.get_text(strip=True)
                    
                    # Chercher la catégorie/type
                    category_span = h1_elem.find("span", class_="product--category")
                    if category_span:
                        product_type = category_span.get_text(strip=True)
                    
                    # Chercher le titre du produit
                    title_span = h1_elem.find("span", class_="product--title")
                    if title_span:
                        name = title_span.get_text(strip=True)
            
            # STRUCTURE 3: Fallback - méthodes traditionnelles
            if vendor == "N/A":
                print("        📝 Fallback - recherche marque")
                meta_brand = soup.find("meta", {"name": "brand"})
                if meta_brand:
                    vendor = meta_brand.get("content", "N/A")
                
                if vendor == "N/A":
                    supplier_link = soup.find("a", class_="product--supplier-link")
                    if supplier_link:
                        vendor = supplier_link.get_text(strip=True)
            
            if name == "N/A":
                print("        📝 Fallback - recherche nom")
                name_elem = soup.find("h1", class_="product--title")
                if name_elem:
                    name = name_elem.get_text(strip=True)
                
                if name == "N/A":
                    title_span = soup.find("span", class_="product--title")
                    if title_span:
                        name = title_span.get_text(strip=True)
            
            if product_type == "N/A":
                print("        📝 Fallback - recherche type")
                breadcrumb = soup.find("ul", class_="breadcrumb--list")
                if breadcrumb:
                    items = breadcrumb.find_all("li", class_="breadcrumb--entry")
                    if len(items) > 1:
                        product_type = items[-1].get_text(strip=True)
                
                if product_type == "N/A":
                    category_span = soup.find("span", class_="product--category")
                    if category_span:
                        product_type = category_span.get_text(strip=True)
            
            # Nettoyer les textes
            vendor = vendor.strip() if vendor != "N/A" else "N/A"
            name = name.strip() if name != "N/A" else "N/A"
            product_type = product_type.strip() if product_type != "N/A" else "N/A"
            
        except Exception as e:
            print(f"        ⚠️ Erreur extraction infos produit: {e}")
        
        return vendor, name, product_type

    def get_gtin_from_html(self, html_content):
        """Extrait le GTIN du HTML de manière fiable - Version simplifiée"""
        try:
            soup = BeautifulSoup(html_content, "html.parser")
            
            # MÉTHODE 1: Chercher dans les scripts JSON-LD
            json_scripts = soup.find_all("script", type="application/ld+json")
            
            for script in json_scripts:
                try:
                    content = script.string
                    if not content:
                        continue
                    
                    # Nettoyer le contenu
                    if content.startswith('<!--'):
                        content = content[4:]
                    if content.endswith('-->'):
                        content = content[:-3]
                    
                    # Chercher le GTIN avec une regex directe
                    gtin_match = re.search(r'"gtin"\s*:\s*"(\d{13})"', content)
                    if gtin_match:
                        gtin = gtin_match.group(1)
                        print(f"            ✅ GTIN trouvé dans JSON-LD: {gtin}")
                        return gtin
                    
                    # Chercher aussi le SKU s'il fait 13 chiffres
                    sku_match = re.search(r'"sku"\s*:\s*"(\d{13})"', content)
                    if sku_match:
                        sku = sku_match.group(1)
                        print(f"            ✅ SKU (13 chiffres) trouvé dans JSON-LD: {sku}")
                        return sku
                        
                except Exception:
                    continue
            
            # MÉTHODE 2: Chercher dans les meta tags
            meta_tags = [
                ('meta[property="product:retailer_item_id"]', 'content'),
                ('meta[name="gtin"]', 'content'),
                ('meta[itemprop="gtin"]', 'content'),
                ('meta[itemprop="sku"]', 'content'),
            ]
            
            for selector, attr in meta_tags:
                meta = soup.find(selector)
                if meta:
                    content = meta.get(attr, '')
                    if content:
                        content = re.sub(r'[\s\-]', '', content)
                        if re.match(r'^\d{13}$', content):
                            print(f"            ✅ GTIN trouvé dans meta tag: {content}")
                            return content
            
            # MÉTHODE 3: Chercher dans les attributs data
            data_attrs = soup.find_all(attrs={'data-ordernumber': True})
            for elem in data_attrs:
                order_number = elem.get('data-ordernumber', '')
                if order_number and re.match(r'^\d{13}$', order_number):
                    print(f"            ✅ GTIN trouvé dans data-ordernumber: {order_number}")
                    return order_number
            
            # MÉTHODE 4: Chercher dans le span du SKU
            sku_elem = soup.find("li", class_="base-info--entry entry--sku")
            if sku_elem:
                sku_content = sku_elem.find("span", class_="entry--content")
                if sku_content:
                    sku = sku_content.get_text(strip=True)
                    if re.match(r'^\d{13}$', sku):
                        print(f"            ✅ GTIN trouvé dans SKU span: {sku}")
                        return sku
            
            # MÉTHODE 5: Chercher dans le script dataLayer
            data_layer_scripts = soup.find_all("script", text=re.compile(r"dataLayer\.push"))
            for script in data_layer_scripts:
                script_text = script.string
                if script_text:
                    # Chercher ecomm_prodid qui contient souvent l'EAN
                    ecomm_match = re.search(r'ecomm_prodid["\']?\s*:\s*["\']?(\d{13})', script_text)
                    if ecomm_match:
                        print(f"            ✅ GTIN trouvé dans dataLayer (ecomm_prodid): {ecomm_match.group(1)}")
                        return ecomm_match.group(1)
                    
                    # Chercher itemID
                    itemid_match = re.search(r'itemID["\']?\s*:\s*["\']?(\d{13})', script_text)
                    if itemid_match:
                        print(f"            ✅ GTIN trouvé dans dataLayer (itemID): {itemid_match.group(1)}")
                        return itemid_match.group(1)
            
            # MÉTHODE 6: Chercher dans le texte de la page
            text_content = soup.get_text()
            ean_matches = re.findall(r'\b(\d{13})\b', text_content)
            if ean_matches:
                # Filtrer pour éviter les faux positifs
                for ean in ean_matches:
                    if re.match(r'^\d{13}$', ean):
                        print(f"            ✅ GTIN trouvé dans le texte: {ean}")
                        return ean
            
        except Exception as e:
            print(f"        ⚠️ Erreur extraction GTIN: {e}")
        
        return ""

    def scrape_product_page(self, context, href):
        """Scrape une page produit et retourne toutes les variations ACTIVEES"""
        product_tab = None
        variations_data = []
        
        try:
            product_tab = context.new_page()
            product_tab.set_default_timeout(20000)
            
            print(f"    📄 Chargement produit principal: {href}")
            
            # Navigation vers la page principale
            product_tab.goto(href, timeout=20000, wait_until="domcontentloaded")
            
            # Attendre que la page soit chargée
            try:
                product_tab.wait_for_selector(".product--configurator, .product--price, h1", timeout=10000)
            except:
                pass
            
            # Récupérer le contenu initial
            content = product_tab.content()
            soup = BeautifulSoup(content, "html.parser")
            
            # Extraire les informations du produit
            vendor, name, product_type = self.extract_product_info(soup)
            
            # Image
            img_elem = None
            image_media = soup.find("span", class_="image--media")
            if image_media:
                img_elem = image_media.find("img")
            
            image_url = "N/A"
            if img_elem:
                image_url = img_elem.get("srcset") or img_elem.get("src")
                if image_url:
                    if image_url.startswith("//"):
                        image_url = "https:" + image_url
                    elif image_url.startswith("/"):
                        image_url = "https://www.pieper.de" + image_url
                    else:
                        image_url = image_url.split(",")[0].strip()
            
            print(f"    📝 Marque: {vendor}")
            print(f"    📝 Nom: {name}")
            print(f"    📝 Type: {product_type}")
            
            # Chercher le configurateur de variations
            configurator = soup.find("div", class_="product--configurator")
            if not configurator:
                configurator = soup.find("div", class_="configurator--variant")
            
            if configurator:
                # Trouver toutes les options de variation
                variant_options = configurator.find_all("div", class_="variant--option")
                
                if variant_options:
                    print(f"    📦 {len(variant_options)} variations trouvées")
                    
                    # Collecter les informations des variations activées
                    active_variations = []
                    
                    for idx, option in enumerate(variant_options):
                        try:
                            # Récupérer le radio input
                            radio = option.find("input", type="radio", class_="option--input")
                            if not radio:
                                continue
                            
                            # Vérifier si le radio est désactivé
                            is_disabled = radio.has_attr("disabled")
                            
                            if is_disabled:
                                variation_title = radio.get("title", "")
                                print(f"      ⚠️ Variation {idx+1} désactivée - IGNORÉE: {variation_title}")
                                continue
                            
                            # Récupérer l'ID et le titre de la variation
                            variation_id = radio.get("value", "")
                            variation_title = radio.get("title", "")
                            
                            # Récupérer le nom de la variation
                            label = option.find("label", class_="option--label")
                            if label:
                                name_elem = label.find("span", class_="variant--option--name")
                                if name_elem:
                                    variation_name = name_elem.get_text(strip=True)
                                else:
                                    amount_elem = label.find("div", class_="amount")
                                    if amount_elem:
                                        variation_name = amount_elem.get_text(strip=True)
                                    else:
                                        variation_name = variation_title
                            else:
                                variation_name = variation_title
                            
                            # Récupérer le prix
                            price = 0.0
                            if label:
                                price_elem = label.find("span", class_="table-price--content")
                                if not price_elem:
                                    price_elem = label.find("span", class_="price--content")
                                
                                if price_elem:
                                    price_text = price_elem.get_text(strip=True)
                                    price_match = re.search(r'(\d+[.,]?\d*)', price_text)
                                    if price_match:
                                        price = float(price_match.group(1).replace(",", "."))
                            
                            print(f"      🔘 Variation {idx+1} ACTIVÉE: {variation_name} - {price}€")
                            
                            active_variations.append({
                                'variation_name': variation_name,
                                'variation_id': variation_id,
                                'price': price,
                                'radio': radio,
                                'label': label
                            })
                            
                        except Exception as e:
                            print(f"      ❌ Erreur sur variation {idx}: {e}")
                            continue
                    
                    # Maintenant, traiter chaque variation activée
                    if active_variations:
                        print(f"    🔍 Traitement de {len(active_variations)} variations...")
                        
                        for i, var_info in enumerate(active_variations):
                            variation_url = None
                            var_page = None
                            
                            try:
                                print(f"      📄 Variation {i+1}/{len(active_variations)}: {var_info['variation_name']}")
                                
                                # ÉTAPE 1: Cliquer sur la variation dans la page principale
                                radio_id = var_info['radio'].get('id')
                                if not radio_id:
                                    print(f"        ❌ Pas d'ID pour le radio")
                                    continue
                                
                                # Cliquer avec JavaScript
                                product_tab.evaluate(f'''
                                    document.getElementById("{radio_id}").click();
                                    var event = new Event('change', {{ bubbles: true }});
                                    document.getElementById("{radio_id}").dispatchEvent(event);
                                ''')
                                
                                # Attendre que l'URL change
                                product_tab.wait_for_timeout(3000)
                                
                                # Récupérer l'URL après clic
                                click_url = product_tab.url
                                print(f"        🔗 URL après clic: {click_url}")
                                
                                # ÉTAPE 2: Ouvrir cette URL dans un NOUVEL ONGLET
                                print(f"        🔄 Ouverture dans un nouvel onglet...")
                                var_page = context.new_page()
                                var_page.set_default_timeout(20000)
                                
                                # Naviguer vers l'URL de la variation
                                var_page.goto(click_url, timeout=20000, wait_until="domcontentloaded")
                                
                                # Attendre que la page soit chargée
                                var_page.wait_for_timeout(5000)
                                
                                # Récupérer l'URL finale (peut avoir changé)
                                variation_url = var_page.url
                                print(f"        🔗 URL finale: {variation_url}")
                                
                                # Récupérer le HTML
                                variation_html = var_page.content()
                                
                                # Extraire le GTIN
                                ean = self.get_gtin_from_html(variation_html)
                                
                                # Extraire le numéro d'article de l'URL comme fallback
                                article_number = None
                                if "?number=" in variation_url:
                                    article_number = variation_url.split("?number=")[-1].split("&")[0]
                                
                                # Si pas de GTIN trouvé, utiliser le numéro d'article
                                if not ean and article_number and len(article_number) >= 13:
                                    if re.match(r'^\d{13}$', article_number):
                                        ean = article_number
                                        print(f"        ℹ️ Utilisation du numéro d'article comme GTIN: {ean}")
                                
                                if ean:
                                    print(f"        ✅ GTIN trouvé: {ean}")
                                else:
                                    print(f"        ⚠️ Pas de GTIN trouvé")
                                
                                # Ajouter aux données
                                variations_data.append({
                                    'vendor': vendor,
                                    'name': name,
                                    'product_type': product_type,
                                    'variation': var_info['variation_name'],
                                    'prix_ht': var_info['price'],
                                    'url': variation_url,
                                    'image_url': image_url,
                                    'ean': ean
                                })
                                
                                # Fermer l'onglet de variation
                                if var_page:
                                    var_page.close()
                                    var_page = None
                                
                                # Revenir à la page principale pour la prochaine variation
                                product_tab.goto(href, timeout=20000, wait_until="domcontentloaded")
                                product_tab.wait_for_timeout(2000)
                                
                                # Petite pause entre les variations
                                time.sleep(2)
                                
                            except Exception as e:
                                print(f"        ❌ Erreur: {e}")
                                # Fallback
                                variations_data.append({
                                    'vendor': vendor,
                                    'name': name,
                                    'product_type': product_type,
                                    'variation': var_info['variation_name'],
                                    'prix_ht': var_info['price'],
                                    'url': href,
                                    'image_url': image_url,
                                    'ean': ""
                                })
                                # Nettoyer si nécessaire
                                if var_page:
                                    try:
                                        var_page.close()
                                    except:
                                        pass
            
            # Si pas de variations, produit simple
            if not variations_data:
                print("    ℹ️ Produit simple sans variations")
                ean = self.get_gtin_from_html(content)
                
                price = 0.0
                price_elem = soup.find("span", class_="price--content")
                if not price_elem:
                    price_elem = soup.find("span", class_="table-price--content")
                
                if price_elem:
                    price_text = price_elem.get_text(strip=True)
                    price_match = re.search(r'(\d+[.,]?\d*)', price_text)
                    if price_match:
                        price = float(price_match.group(1).replace(",", "."))
                
                variations_data.append({
                    'vendor': vendor,
                    'name': name,
                    'product_type': product_type,
                    'variation': "Standard",
                    'prix_ht': price,
                    'url': href,
                    'image_url': image_url,
                    'ean': ean
                })
                
                print(f"        📝 Produit simple - Marque: {vendor}, Nom: {name}, Type: {product_type}")
                if ean:
                    print(f"        ✅ GTIN trouvé pour produit simple: {ean}")
                else:
                    print(f"        ⚠️ Pas de GTIN trouvé pour produit simple")
            
            # Vérification finale
            unique_eans = set()
            for v in variations_data:
                if v['ean']:
                    unique_eans.add(v['ean'])
            
            print(f"    📊 {len(variations_data)} variations sauvegardées, {len(unique_eans)} GTINs UNIQUES")
            
            return variations_data
            
        except Exception as e:
            print(f"❌ Erreur scraping page produit {href}: {e}")
            return []
        finally:
            if product_tab:
                try:
                    product_tab.close()
                except:
                    pass

    def run(self, url, scrap_reference_id):
        with sync_playwright() as p:
            browser = p.chromium.launch(
                channel="chromium", 
                headless=self.headless,
                args=['--disable-dev-shm-usage']
            )
            
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                viewport={"width": 1280, "height": 900},
                ignore_https_errors=True
            )

            page = context.new_page()
            page.set_default_timeout(self.page_timeout)
            
            print(f"\n🚀 Démarrage scraping: {url}")
            
            # Chargement initial
            try:
                page.goto(url, timeout=60000, wait_until="domcontentloaded")
                print("✅ Page chargée")
            except Exception as e:
                print(f"❌ Erreur chargement page: {e}")
                browser.close()
                return

            # Gestion des cookies
            try:
                page.wait_for_selector('button[data-testid="uc-accept-all-button"]', timeout=5000)
                page.click('button[data-testid="uc-accept-all-button"]')
                print("🍪 Cookies acceptés")
                time.sleep(1)
            except:
                print("🍪 Pas de bannière cookies")

            next_page = 1
            max_pages = 50
            consecutive_timeouts = 0
            total_products = 0
            total_variations = 0

            while next_page <= max_pages:
                print(f"\n📄 Traitement de la page {next_page}")
                
                try:
                    page.wait_for_selector(".product--box.box--minimal", timeout=15000)
                    product_elements = page.query_selector_all(".product--box.box--minimal")
                    
                    if not product_elements:
                        print("⚠️ Aucun produit trouvé")
                        break
                        
                    print(f"📦 {len(product_elements)} produits trouvés")
                    consecutive_timeouts = 0
                    
                except Exception as e:
                    print(f"⚠️ Timeout: {e}")
                    consecutive_timeouts += 1
                    if consecutive_timeouts >= 3:
                        break
                    continue

                # Scraping des produits
                page_products = 0
                page_variations = 0
                
                for i, product in enumerate(product_elements, start=1):
                    try:
                        print(f"\n🛒 Produit {i}/{len(product_elements)}")
                        
                        # Lien produit
                        link = product.query_selector("a.product--image")
                        if not link:
                            continue
                            
                        href = link.get_attribute("href")
                        if not href:
                            continue
                        
                        # S'assurer que l'URL est complète
                        if href.startswith("/"):
                            href = "https://www.pieper.de" + href
                        
                        # Informations de base (marque depuis la liste)
                        span_vendor = product.query_selector("span.product--manufacturer")
                        vendor_list = span_vendor.inner_text().strip() if span_vendor else "N/A"
                        
                        # Scraping détaillé de la page produit
                        variations = self.scrape_product_page(context, href)
                        
                        if variations:
                            print(f"    📊 {len(variations)} variations ACTIVEES à sauvegarder")
                            
                            for var_data in variations:
                                # Compléter avec les infos de la liste si manquantes
                                if var_data['vendor'] == "N/A" and vendor_list != "N/A":
                                    var_data['vendor'] = vendor_list
                                
                                if self.save_scraped_product(var_data, scrap_reference_id):
                                    page_variations += 1
                                    total_variations += 1
                            
                            page_products += 1
                            total_products += 1
                        
                    except Exception as e:
                        print(f"  ❌ Erreur produit {i}: {e}")
                        continue
                    
                    time.sleep(1)

                print(f"\n📊 Page {next_page}: {page_products} produits traités, {page_variations} variations sauvegardées")
                
                # Page suivante
                next_page += 1
                
                # Déterminer l'URL de la page suivante
                if "?p=" in url:
                    next_url = re.sub(r'\?p=\d+', f'?p={next_page}', url)
                else:
                    next_url = url + f"?p={next_page}"
                
                print(f"\n➡ Page suivante: {next_url}")
                
                try:
                    page.goto(next_url, timeout=30000, wait_until="domcontentloaded")
                    time.sleep(2)
                except Exception as e:
                    print(f"❌ Erreur navigation: {e}")
                    break

            print(f"\n✨ Scraping terminé! {total_products} produits, {total_variations} variations")
            browser.close()


# ---------------------------------------------------------------------------------------------- #

def main():
    db_config = {
        'host': '127.0.0.1',
        'user': 'hary',
        'password': 'hary@4Xg!9#Tz&Pq7',
        'database': 'benchmark_cosma',
        'connection_timeout': 300,
        'autocommit': True
    }

    # TEST AVEC SEULEMENT 2 CATÉGORIES
    categories = [
        {'nom': 'MUGLER', 'url': 'https://www.pieper.de/marken/mugler/'},
        {'nom': 'DIOR', 'url': 'https://www.pieper.de/marken/dior/'},
        {'nom': 'HERMÈS', 'url': 'https://www.pieper.de/marken/hermes/'},
        {'nom': 'Yves Saint Laurent', 'url': 'https://www.pieper.de/marken/yves-saint-laurent/'},
        {'nom': 'Guerlain', 'url': 'https://www.pieper.de/marken/guerlain/'},
        {'nom': 'Armani', 'url': 'https://www.pieper.de/marken/armani/'},
        {'nom': 'Prada', 'url': 'https://www.pieper.de/marken/prada/'},
        {'nom': 'Rabanne', 'url': 'https://www.pieper.de/marken/rabanne/'},
        {'nom': 'Jean Paul Gaultier', 'url': 'https://www.pieper.de/marken/jean-paul-gaultier/'},
        {'nom': 'Lancôme', 'url': 'https://www.pieper.de/marken/lancome/'},
        {'nom': 'Givenchy', 'url': 'https://www.pieper.de/marken/givenchy/'},
        {'nom': 'Gucci', 'url': 'https://www.pieper.de/marken/gucci/'},
        {'nom': 'Acqua di Parma', 'url': 'https://www.pieper.de/marken/acqua-di-parma/'},
        {'nom': 'Amouage', 'url': 'https://www.pieper.de/marken/amouage/'},
        {'nom': 'Bond No.9', 'url': 'https://www.pieper.de/marken/bond-no.9/'},
        {'nom': 'Burberry', 'url': 'https://www.pieper.de/marken/burberry/'},
        {'nom': 'Bvlgari', 'url': 'https://www.pieper.de/marken/bvlgari/'},
        {'nom': 'Calvin Klein', 'url': 'https://www.pieper.de/marken/calvin-klein/'},
        {'nom': 'Carolina Herrera', 'url': 'https://www.pieper.de/marken/carolina-herrera/'},
        {'nom': 'Chloé', 'url': 'https://www.pieper.de/marken/chloe/'},
        {'nom': 'Creed', 'url': 'https://www.pieper.de/marken/creed/'},
        {'nom': 'DSQUARED2', 'url': 'https://www.pieper.de/marken/dsquared2-perfumes/'},
        {'nom': 'Davidoff', 'url': 'https://www.pieper.de/marken/davidoff/'},
        {'nom': 'Initio Parfums Privés', 'url': 'https://www.pieper.de/marken/initio-parfums-prives/'},
        {'nom': 'Issey Miyake', 'url': 'https://www.pieper.de/marken/issey-m6tghfvbc  iyake/'},
        {'nom': 'Jimmy Choo', 'url': 'https://www.pieper.de/marken/jimmy-choo/'},
        {'nom': 'Kajal Perfumes Paris', 'url': 'https://www.pieper.de/marken/kajal-perfumes-paris/'},
        {'nom': 'Kinetic Perfumes', 'url': 'https://www.pieper.de/marken/kinetic-perfumes/'},
        {'nom': 'LE COUVENT MAISON DE PARFUM', 'url': 'https://www.pieper.de/marken/le-couvent-maison-de-parfum/'},
        {'nom': 'Lacoste', 'url': 'https://www.pieper.de/marken/lacoste/'},
        {'nom': 'MIZENSIR Parfums', 'url': 'https://www.pieper.de/marken/mizensir-parfums/'},
        {'nom': 'Maison Francis Kurkdjian', 'url': 'https://www.pieper.de/marken/maison-francis-kurkdjian/'},
        {'nom': 'Marc Jacobs', 'url': 'https://www.pieper.de/marken/marc-jacobs/'},
        {'nom': 'Michael Kors', 'url': 'https://www.pieper.de/marken/michael-kors/'},
        {'nom': 'Mine Perfume Lab', 'url': 'https://www.pieper.de/marken/mine-perfume-lab/'},
        {'nom': 'Montblanc', 'url': 'https://www.pieper.de/marken/montblanc/'},
        {'nom': 'Moschino', 'url': 'https://www.pieper.de/marken/moschino/'},
        {'nom': 'Narciso Rodriguez', 'url': 'https://www.pieper.de/marken/narciso-rodriguez/'},
        {'nom': 'Parfums de Marly', 'url': 'https://www.pieper.de/marken/parfums-de-marly/'},
        {'nom': 'Ralph Lauren', 'url': 'https://www.pieper.de/marken/ralph-lauren/'},
        {'nom': 'THoO', 'url': 'https://www.pieper.de/marken/the-house-of-oud/'},
        {'nom': 'Versace', 'url': 'https://www.pieper.de/marken/versace/'},
        {'nom': 'Xerjoff', 'url': 'https://www.pieper.de/marken/xerjoff/'},
        {'nom': 'ZARKOPERFUME', 'url': 'https://www.pieper.de/marken/zarkoperfume/'},
        {'nom': 'bdk Parfums', 'url': 'https://www.pieper.de/bdk-parfums/'},
        {'nom': 'A4 Cosmetics', 'url': 'https://www.pieper.de/marken/a4-cosmetics/'},
        {'nom': 'AHAVA', 'url': 'https://www.pieper.de/marken/ahava/'},
        {'nom': 'ANFAS', 'url': 'https://www.pieper.de/marken/anfas/'},
        {'nom': 'ANNEMARIE BÖRLIND', 'url': 'https://www.pieper.de/marken/annemarie-boerlind/'},
        {'nom': 'ANNY', 'url': 'https://www.pieper.de/marken/ANNY/'},
        {'nom': 'ARTDECO', 'url': 'https://www.pieper.de/marken/artdeco/'},
        {'nom': 'Abib', 'url': 'https://www.pieper.de/marken/abib/'},
        {'nom': 'Académie', 'url': 'https://www.pieper.de/marken/academie/'},
        {'nom': 'Accessoires Pieper', 'url': 'https://www.pieper.de/marken/accessoires-pieper/'},
        {'nom': 'Acqua Colonia', 'url': 'https://www.pieper.de/marken/acqua-colonia/'},
        {'nom': 'Alyssa Ashley', 'url': 'https://www.pieper.de/marken/alyssa-ashley/'},
        {'nom': 'Angel Schlesser', 'url': 'https://www.pieper.de/marken/angel-schlesser/'},
        {'nom': 'Anne Möller', 'url': 'https://www.pieper.de/marken/anne-moeller/'},
        {'nom': 'Apricot', 'url': 'https://www.pieper.de/marken/apricot/'},
        {'nom': 'Aramis', 'url': 'https://www.pieper.de/marken/aramis/'},
        {'nom': 'Artemis', 'url': 'https://www.pieper.de/marken/artemis/'},
        {'nom': 'Asabi', 'url': 'https://www.pieper.de/marken/asabi/'},
        {'nom': 'Atkinsons', 'url': 'https://www.pieper.de/marken/atkinsons/'},
        {'nom': 'Ayer', 'url': 'https://www.pieper.de/marken/ayer/'},
        {'nom': 'Azzaro', 'url': 'https://www.pieper.de/marken/azzaro/'},
        {'nom': 'BANILA CO', 'url': 'https://www.pieper.de/marken/banila-co/'},
        {'nom': 'BETTER BE BOLD', 'url': 'https://www.pieper.de/marken/better-be-bold/'},
        {'nom': 'BMRVLS', 'url': 'https://www.pieper.de/marken/bmrvls/'},
        {'nom': 'BROWLY', 'url': 'https://www.pieper.de/marken/browly/'},
        {'nom': 'BY RUB', 'url': 'https://www.pieper.de/marken/by-rub/'},
        {'nom': 'BYENA Beauty', 'url': 'https://www.pieper.de/marken/byena-beauty/'},
        {'nom': 'BYREDO', 'url': 'https://www.pieper.de/marken/Byredo/'},
        {'nom': 'Beautyblender', 'url': 'https://www.pieper.de/marken/beautyblender/'},
        {'nom': 'Benefit', 'url': 'https://www.pieper.de/marken/benefit/'},
        {'nom': 'Beso Beach', 'url': 'https://www.pieper.de/marken/beso-beach/'},
        {'nom': 'Bioeffect', 'url': 'https://www.pieper.de/marken/bioeffect/'},
        {'nom': 'Biotherm', 'url': 'https://www.pieper.de/marken/biotherm/'},
        {'nom': 'Birkholz', 'url': 'https://www.pieper.de/marken/birkholz/'},
        {'nom': 'Bobbi Brown', 'url': 'https://www.pieper.de/marken/bobbi-brown/'},
        {'nom': 'Boss - Hugo Boss', 'url': 'https://www.pieper.de/marken/boss-hugo-boss/'},
        {'nom': 'Botanicae Expressions', 'url': 'https://www.pieper.de/marken/botanicae-expressions/'},
        {'nom': 'Brioni', 'url': 'https://www.pieper.de/marken/brioni/'},
        {'nom': 'Brunello Cucinelli', 'url': 'https://www.pieper.de/marken/brunello-cucinelli/'},
        {'nom': 'Bumble and bumble', 'url': 'https://www.pieper.de/marken/bumble-and-bumble/'},
        {'nom': 'CHANEL', 'url': 'https://www.pieper.de/marken/chanel/'},
        {'nom': 'CLARINS', 'url': 'https://www.pieper.de/marken/clarins/'},
        {'nom': 'CLEAN RESERVE', 'url': 'https://www.pieper.de/marken/clean-reserve/'},
        {'nom': 'COLOR WOW', 'url': 'https://www.pieper.de/marken/color-wow/'},
        {'nom': 'Carner Barcelona', 'url': 'https://www.pieper.de/marken/carner-barcelona/'},
        {'nom': 'Carven', 'url': 'https://www.pieper.de/marken/carven/'},
        {'nom': 'Cellcosmet', 'url': 'https://www.pieper.de/marken/cellcosmet/'},
        {'nom': 'Chopard', 'url': 'https://www.pieper.de/marken/chopard/'},
        {'nom': 'Christian Provenzano', 'url': 'https://www.pieper.de/marken/christian-provenzano/'},
        {'nom': 'Clinique', 'url': 'https://www.pieper.de/marken/clinique/'},
        {'nom': 'Clive Christian', 'url': 'https://www.pieper.de/marken/clive-christian/'},
        {'nom': 'Coach', 'url': 'https://www.pieper.de/marken/coach/'},
        {'nom': 'Collistar', 'url': 'https://www.pieper.de/marken/collistar/'},
        {'nom': 'Comodynes', 'url': 'https://www.pieper.de/marken/comodynes/'},
        {'nom': 'Courrèges', 'url': 'https://www.pieper.de/marken/courreges/'},
        {'nom': 'DADO SENS', 'url': 'https://www.pieper.de/marken/dado-sens/'},
        {'nom': 'DIPTYQUE', 'url': 'https://www.pieper.de/marken/diptyque/'},
        {'nom': 'DKNY', 'url': 'https://www.pieper.de/marken/dkny/'},
        {'nom': 'DOLCE&GABBANA', 'url': 'https://www.pieper.de/marken/dolce-gabbana/'},
        {'nom': 'DR. GRANDEL', 'url': 'https://www.pieper.de/marken/grandel/'},
        {'nom': 'De La Mare', 'url': 'https://www.pieper.de/marken/de-la-mare/'},
        {'nom': 'Declaré', 'url': 'https://www.pieper.de/marken/declare/'},
        {'nom': 'Dermalogica', 'url': 'https://www.pieper.de/marken/dermalogica/'},
        {'nom': 'Doctor Eckstein', 'url': 'https://www.pieper.de/marken/doctor-eckstein/'},
        {'nom': 'Dr. Hauschka', 'url': 'https://www.pieper.de/marken/dr.-hauschka/'},
        {'nom': 'Dr. Niedermaier', 'url': 'https://www.pieper.de/marken/dr.-niedermaier/'},
        {'nom': 'Dr. Spiller', 'url': 'https://www.pieper.de/marken/dr-spiller/'},
        {'nom': 'Dyson', 'url': 'https://www.pieper.de/marken/dyson/'},
        {'nom': 'EIGHT & BOB', 'url': 'https://www.pieper.de/marken/eight-bob/'},
        {'nom': 'EIMI', 'url': 'https://www.pieper.de/marken/eimi/'},
        {'nom': 'EISENBERG', 'url': 'https://www.pieper.de/marken/eisenberg/'},
        {'nom': 'ELIZABETA ZEFI', 'url': 'https://www.pieper.de/marken/elizabeta-zefi/'},
        {'nom': 'Elie Saab', 'url': 'https://www.pieper.de/marken/elie-saab/'},
        {'nom': 'Elizabeth Arden', 'url': 'https://www.pieper.de/marken/elizabeth-arden/'},
        {'nom': 'Emil Élise', 'url': 'https://www.pieper.de/marken/emil-elise/'},
        {'nom': 'Erborian', 'url': 'https://www.pieper.de/marken/erborian/'},
        {'nom': 'Escada', 'url': 'https://www.pieper.de/marken/escada/'},
        {'nom': 'Escentric Molecules', 'url': 'https://www.pieper.de/marken/escentric-molecules/'},
        {'nom': 'Estée Lauder', 'url': 'https://www.pieper.de/marken/estee-lauder/'},
        {'nom': 'Etro', 'url': 'https://www.pieper.de/marken/etro/'},
        {'nom': 'FRAUSCHMITZ Beauty', 'url': 'https://www.pieper.de/marken/frauschmitz-beauty/'},
        {'nom': 'Fabbrica della Musa', 'url': 'https://www.pieper.de/marken/fabbrica-della-musa/'},
        {'nom': 'Fantasia', 'url': 'https://www.pieper.de/marken/fantasia/'},
        {'nom': 'Ferragamo', 'url': 'https://www.pieper.de/marken/ferragamo/'},
        {'nom': 'Filorga', 'url': 'https://www.pieper.de/marken/filorga/'},
        {'nom': 'Foreo', 'url': 'https://www.pieper.de/marken/foreo/'},
        {'nom': 'Frapin', 'url': 'https://www.pieper.de/marken/frapin/'},
        {'nom': 'GANT', 'url': 'https://www.pieper.de/marken/gant/'},
        {'nom': 'GOLDFIELD & BANKS', 'url': 'https://www.pieper.de/marken/goldfield-banks/'},
        {'nom': 'GOOVI', 'url': 'https://www.pieper.de/marken/goovi/'},
        {'nom': 'Gainsboro', 'url': 'https://www.pieper.de/marken/gainsboro/'},
        {'nom': 'Giardino Benessere', 'url': 'https://www.pieper.de/marken/giardino-benessere/'},
        {'nom': 'Goutal', 'url': 'https://www.pieper.de/marken/goutal/'},
        {'nom': 'Gritti', 'url': 'https://www.pieper.de/marken/gritti/'},
        {'nom': 'Guess', 'url': 'https://www.pieper.de/marken/guess/'},
        {'nom': 'HAAN', 'url': 'https://www.pieper.de/marken/haan/'},
        {'nom': 'HAIR RITUEL BY SISLEY', 'url': 'https://www.pieper.de/marken/hair-rituel-by-sisley/'},
        {'nom': 'Hair Doctor', 'url': 'https://www.pieper.de/marken/hair-doctor/'},
        {'nom': 'Helena Rubinstein', 'url': 'https://www.pieper.de/marken/helena-rubinstein/'},
        {'nom': 'Hildegard Braukmann', 'url': 'https://www.pieper.de/marken/hildegard-braukmann/'},
        {'nom': 'Hoss Intropia', 'url': 'https://www.pieper.de/marken/hoss-intropia/'},
        {'nom': 'Houbigant', 'url': 'https://www.pieper.de/marken/houbigant/'},
        {'nom': 'Hugo - Hugo Boss', 'url': 'https://www.pieper.de/marken/hugo-hugo-boss/'},
        {'nom': 'INDOLA', 'url': 'https://www.pieper.de/marken/indola/'},
        {'nom': 'Ignae', 'url': 'https://www.pieper.de/marken/ignae/'},
        {'nom': 'Invisibobble', 'url': 'https://www.pieper.de/marken/invisibobble/'},
        {'nom': 'IsaDora', 'url': 'https://www.pieper.de/marken/isadora/'},
        {'nom': 'JUVIA', 'url': 'https://www.pieper.de/marken/juvia/'},
        {'nom': 'Jack Black', 'url': 'https://www.pieper.de/marken/jack-black'},
        {'nom': 'Jacques Zolty', 'url': 'https://www.pieper.de/marken/jacques-zolty/'},
        {'nom': 'Jardin de Bruno', 'url': 'https://www.pieper.de/marken/jardin-de-bruno/'},
        {'nom': 'Jean Poivre', 'url': 'https://www.pieper.de/marken/jean-poivre/'},
        {'nom': 'Jil Sander', 'url': 'https://www.pieper.de/marken/jil-sander/'},
        {'nom': 'Jo Malone London', 'url': 'https://www.pieper.de/marken/jo-malone-london/'},
        {'nom': 'John Varvatos', 'url': 'https://www.pieper.de/marken/john-varvatos/'},
        {'nom': 'Joop!', 'url': 'https://www.pieper.de/marken/joop/'},
        {'nom': 'Juliette has a Gun', 'url': 'https://www.pieper.de/marken/juliette-has-a-gun/'},
        {'nom': 'Juvena', 'url': 'https://www.pieper.de/marken/juvena/'},
        {'nom': 'KENZO', 'url': 'https://www.pieper.de/marken/kenzo/'},
        {'nom': 'KIEHL\'S', 'url': 'https://www.pieper.de/marken/kiehl-s/'},
        {'nom': 'KORRES', 'url': 'https://www.pieper.de/marken/korres/'},
        {'nom': 'Kerasilk', 'url': 'https://www.pieper.de/marken/kerasilk/'},
        {'nom': 'Kilian Paris', 'url': 'https://www.pieper.de/marken/kilian-paris/'},
        {'nom': 'L\'OCCITANE', 'url': 'https://www.pieper.de/marken/loccitane/'},
        {'nom': 'L\'Oréal Professionnel', 'url': 'https://www.pieper.de/marken/loreal-professionnel/'},
        {'nom': 'L:A Bruket', 'url': 'https://www.pieper.de/marken/la-bruket/'},
        {'nom': 'LENGLING MUNICH', 'url': 'https://www.pieper.de/marken/lengling-munich/'},
        {'nom': 'LES DESTINATIONS', 'url': 'https://www.pieper.de/marken/les-destinations/'},
        {'nom': 'La Mer', 'url': 'https://www.pieper.de/marken/la-mer/'},
        {'nom': 'La Prairie', 'url': 'https://www.pieper.de/marken/la-prairie/'},
        {'nom': 'Lalique', 'url': 'https://www.pieper.de/marken/lalique/'},
        {'nom': 'Lancaster', 'url': 'https://www.pieper.de/marken/lancaster/'},
        {'nom': 'Lanvin', 'url': 'https://www.pieper.de/marken/lanvin/'},
        {'nom': 'Laura Biagiotti', 'url': 'https://www.pieper.de/marken/laura-biagiotti/'},
        {'nom': 'Les Eaux Primordiales', 'url': 'https://www.pieper.de/marken/les-eaux-primordiales/'},
        {'nom': 'Ligne St. Barth', 'url': 'https://www.pieper.de/marken/ligne-st.-barth/'},
        {'nom': 'Living Proof', 'url': 'https://www.pieper.de/marken/living-proof/'},
        {'nom': 'Lorenzo Villoresi', 'url': 'https://www.pieper.de/marken/lorenzo-villoresi/'},
        {'nom': 'Lubin', 'url': 'https://www.pieper.de/lubin/'},
        {'nom': 'M.Micallef', 'url': 'https://www.pieper.de/marken/m.micallef/'},
        {'nom': 'M1 SELECT', 'url': 'https://www.pieper.de/marken/m1select/'},
        {'nom': 'M2Beauté', 'url': 'https://www.pieper.de/marken/m2beaute/'},
        {'nom': 'MANCAVE', 'url': 'https://www.pieper.de/marken/mancave/'},
        {'nom': 'MBR', 'url': 'https://www.pieper.de/marken/mbr/'},
        {'nom': 'MGM Cosmetics', 'url': 'https://www.pieper.de/marken/mgm-cosmetics/'},
        {'nom': 'Mac', 'url': 'https://www.pieper.de/marken/mac/'},
        {'nom': 'Maison Crivelli', 'url': 'https://www.pieper.de/marken/maison-crivelli/'},
        {'nom': 'Maison Margiela', 'url': 'https://www.pieper.de/marken/maison-margiela/'},
        {'nom': 'Marbert', 'url': 'https://www.pieper.de/marken/marbert/'},
        {'nom': 'Marlies Möller', 'url': 'https://www.pieper.de/marken/marlies-moeller/'},
        {'nom': 'Matas Beauty', 'url': 'https://www.pieper.de/marken/matas-beauty/'},
        {'nom': 'Mavala', 'url': 'https://www.pieper.de/marken/mavala/'},
        {'nom': 'Mijasi', 'url': 'https://www.pieper.de/marken/mijasi/'},
        {'nom': 'Miro', 'url': 'https://www.pieper.de/marken/miro/'},
        {'nom': 'Molton Brown', 'url': 'https://www.pieper.de/marken/molton-brown/'},
        {'nom': 'Monteil', 'url': 'https://www.pieper.de/marken/monteil/'},
        {'nom': 'NAILBERRY', 'url': 'https://www.pieper.de/marken/nailberry/'},
        {'nom': 'NAILTIME', 'url': 'https://www.pieper.de/marken/nailtime/'},
        {'nom': 'NARS', 'url': 'https://www.pieper.de/marken/nars/'},
        {'nom': 'NASOMATTO', 'url': 'https://www.pieper.de/marken/nasomatto/'},
        {'nom': 'NEURAÉ', 'url': 'https://www.pieper.de/marken/neurae/'},
        {'nom': 'NIOXIN', 'url': 'https://www.pieper.de/marken/nioxin/'},
        {'nom': 'NISHANE', 'url': 'https://www.pieper.de/marken/nishane/'},
        {'nom': 'NORDIK', 'url': 'https://www.pieper.de/marken/nordik/'},
        {'nom': 'NUHI Paris', 'url': 'https://www.pieper.de/marken/nuhi-paris/'},
        {'nom': 'NUI Cosmetics', 'url': 'https://www.pieper.de/marken/nui-cosmetics/'},
        {'nom': 'NUXE', 'url': 'https://www.pieper.de/marken/nuxe/'},
        {'nom': 'Natucain', 'url': 'https://www.pieper.de/marken/natucain/'},
        {'nom': 'New Notes', 'url': 'https://www.pieper.de/marken/new-notes/'},
        {'nom': 'Nilens Jord', 'url': 'https://www.pieper.de/marken/nilens-jord/'},
        {'nom': 'OBVIOUS', 'url': 'https://www.pieper.de/marken/obvious/'},
        {'nom': 'OJESH', 'url': 'https://www.pieper.de/marken/ojesh/'},
        {'nom': 'OPI', 'url': 'https://www.pieper.de/marken/opi/'},
        {'nom': 'ORTO PARISI', 'url': 'https://www.pieper.de/marken/orto-parisi/'},
        {'nom': 'Ojar', 'url': 'https://www.pieper.de/marken/ojar/'},
        {'nom': 'Olaplex', 'url': 'https://www.pieper.de/marken/olaplex/'},
        {'nom': 'Origins', 'url': 'https://www.pieper.de/marken/origins/'},
        {'nom': 'Oscar de la Renta', 'url': 'https://www.pieper.de/marken/oscar-de-la-renta/'},
        {'nom': 'PHILIPP PLEIN', 'url': 'https://www.pieper.de/marken/philipp-plein/'},
        {'nom': 'Pana Dora Sweden', 'url': 'https://www.pieper.de/marken/pana-dora-sweden/'},
        {'nom': 'Pantheon Roma', 'url': 'https://www.pieper.de/marken/pantheon-roma/'},
        {'nom': 'Payot', 'url': 'https://www.pieper.de/marken/payot/'},
        {'nom': 'Penhaligon\'s London', 'url': 'https://www.pieper.de/marken/penhaligon-s-london/'},
        {'nom': 'Percy Nobleman', 'url': 'https://www.pieper.de/marken/percy-nobleman/'},
        {'nom': 'Perris Portofino', 'url': 'https://www.pieper.de/marken/perris-portofino/'},
        {'nom': 'Perroy', 'url': 'https://www.pieper.de/marken/perroy/'},
        {'nom': 'Philip B', 'url': 'https://www.pieper.de/marken/philip-b/'},
        {'nom': 'Philly & Phill', 'url': 'https://www.pieper.de/marken/philly-phill/'},
        {'nom': 'Puig', 'url': 'https://www.pieper.de/puig/'},
        {'nom': 'QIRINESS', 'url': 'https://www.pieper.de/marken/qiriness/'},
        {'nom': 'QMS', 'url': 'https://www.pieper.de/marken/qms/'},
        {'nom': 'REINVENTED', 'url': 'https://www.pieper.de/marken/reinvented/'},
        {'nom': 'REVITASUN', 'url': 'https://www.pieper.de/marken/revitasun/'},
        {'nom': 'RITUALS', 'url': 'https://www.pieper.de/marken/rituals/'},
        {'nom': 'ROUNDLAB', 'url': 'https://www.pieper.de/marken/roundlab/'},
        {'nom': 'Real Techniques', 'url': 'https://www.pieper.de/marken/real-techniques/'},
        {'nom': 'Redken', 'url': 'https://www.pieper.de/marken/redken/'},
        {'nom': 'RevitaLash® Cosmetics', 'url': 'https://www.pieper.de/marken/revitalash'},
        {'nom': 'Revlon', 'url': 'https://www.pieper.de/marken/revlon/'},
        {'nom': 'Rivoli Genève', 'url': 'https://www.pieper.de/marken/rivoli-geneve/'},
        {'nom': 'Rosental', 'url': 'https://www.pieper.de/marken/rosental/'},
        {'nom': 'SBT - Skin Biology Therapy', 'url': 'https://www.pieper.de/marken/sbt/'},
        {'nom': 'SENSAI', 'url': 'https://www.pieper.de/marken/sensai/'},
        {'nom': 'SERGE LUTENS', 'url': 'https://www.pieper.de/marken/serge-lutens/'},
        {'nom': 'SIKELIA', 'url': 'https://www.pieper.de/marken/sikelia/'},
        {'nom': 'SIMONE ANDREOLI', 'url': 'https://www.pieper.de/marken/simone-andreoli/'},
        {'nom': 'SISLEY', 'url': 'https://www.pieper.de/marken/sisley/'},
        {'nom': 'SKIN1004', 'url': 'https://www.pieper.de/marken/skin1004/'},
        {'nom': 'SORA DORA', 'url': 'https://www.pieper.de/marken/sora-dora/'},
        {'nom': 'STUDIO BOTANIC', 'url': 'https://www.pieper.de/marken/studio-botanic/'},
        {'nom': 'Schwarzkopf Professional', 'url': 'https://www.pieper.de/marken/schwarzkopf-professional/'},
        {'nom': 'Sebastian Professional', 'url': 'https://www.pieper.de/marken/sebastian-professional/'},
        {'nom': 'Shiseido', 'url': 'https://www.pieper.de/marken/shiseido/'},
        {'nom': 'Skincyclopedia', 'url': 'https://www.pieper.de/marken/skincyclopedia/'},
        {'nom': 'Smashbox', 'url': 'https://www.pieper.de/marken/smashbox/'},
        {'nom': 'St. Tropez', 'url': 'https://www.pieper.de/marken/st-tropez/'},
        {'nom': 'TALBOT RUNHOF', 'url': 'https://www.pieper.de/marken/talbot-runhof/'},
        {'nom': 'THE MERCHANT OF VENICE', 'url': 'https://www.pieper.de/marken/the-merchant-of-venice/'},
        {'nom': 'TOM FORD', 'url': 'https://www.pieper.de/marken/tom-ford/'},
        {'nom': 'The BrowGal', 'url': 'https://www.pieper.de/marken/the-browgal/'},
        {'nom': 'Tiffany & Co.', 'url': 'https://www.pieper.de/marken/tiffany-co./'},
        {'nom': 'Tiziana Terenzi', 'url': 'https://www.pieper.de/marken/tiziana-terenzi/'},
        {'nom': 'Tommy Hilfiger', 'url': 'https://www.pieper.de/marken/tommy-hilfiger/'},
        {'nom': 'Trussardi', 'url': 'https://www.pieper.de/marken/trussardi/'},
        {'nom': 'URANG', 'url': 'https://www.pieper.de/marken/urang/'},
        {'nom': 'Une Nuit Nomade', 'url': 'https://www.pieper.de/marken/une-nuit-nomade/'},
        {'nom': 'Urban Decay', 'url': 'https://www.pieper.de/marken/urban-decay/'},
        {'nom': 'V Canto', 'url': 'https://www.pieper.de/marken/v-canto/'},
        {'nom': 'VALJUES', 'url': 'https://www.pieper.de/marken/valjues/'},
        {'nom': 'VIAGE', 'url': 'https://www.pieper.de/marken/viage/'},
        {'nom': 'Valentino', 'url': 'https://www.pieper.de/marken/valentino/'},
        {'nom': 'Valmont', 'url': 'https://www.pieper.de/marken/valmont/'},
        {'nom': 'Van Cleef & Arpels', 'url': 'https://www.pieper.de/marken/van-cleef-arpels/'},
        {'nom': 'Viktor&Rolf', 'url': 'https://www.pieper.de/marken/viktor-rolf/'},
        {'nom': 'Vitayes', 'url': 'https://www.pieper.de/marken/vitayes/'},
        {'nom': 'W7', 'url': 'https://www.pieper.de/marken/w7/'},
        {'nom': 'Wella Professionals', 'url': 'https://www.pieper.de/marken/wella-professionals/'},
        {'nom': 'Wella SP', 'url': 'https://www.pieper.de/marken/wella-sp/'},
        {'nom': 'Whamisa', 'url': 'https://www.pieper.de/marken/whamisa/'},
        {'nom': 'Widian', 'url': 'https://www.pieper.de/marken/widian/'},
        {'nom': 'Wunder2', 'url': 'https://www.pieper.de/marken/wunder2/'},
        {'nom': 'YBPN', 'url': 'https://www.pieper.de/marken/ybpn/'},
        {'nom': 'Yankee Candle', 'url': 'https://www.pieper.de/marken/yankee-candle/'},
        {'nom': 'ZADIG&VOLTAIRE', 'url': 'https://www.pieper.de/marken/zadig-voltaire/'},
        {'nom': 'ZARKO BEAUTY', 'url': 'https://www.pieper.de/marken/zarkobeauty/'},
        {'nom': 'ZOEVA', 'url': 'https://www.pieper.de/marken/zoeva/'},
        {'nom': 'alessandro', 'url': 'https://www.pieper.de/marken/alessandro/'},
        {'nom': 'andmetics', 'url': 'https://www.pieper.de/marken/andmetics/'},
        {'nom': 'bareMinerals', 'url': 'https://www.pieper.de/marken/bareminerals/'},
        {'nom': 'da Vinci', 'url': 'https://www.pieper.de/marken/da-vinci/'},
        {'nom': 'ghd - good hair day', 'url': 'https://www.pieper.de/marken/ghd-good-hair-day/'},
        {'nom': 'haruharu wonder', 'url': 'https://www.pieper.de/marken/haruharu-wonder/'},
        {'nom': 'medicube', 'url': 'https://www.pieper.de/marken/medicube/'},
        {'nom': 'timeblock', 'url': 'https://www.pieper.de/marken/timeblock/'},
    ]


    scraper = Scraper(db_config)
    start_time = time.time()

    try:
        if not scraper.connect_db():
            print("❌ Impossible de continuer sans connexion DB")
            return 1

        for idx, cat in enumerate(categories, 1):
            print(f"\n{'='*60}")
            print(f"🎯 TEST - Catégorie {idx}/{len(categories)}: {cat['nom']}")
            print(f"🔗 URL: {cat['url']}")
            print(f"{'='*60}")

            scrap_reference_id = scraper.create_scrap_reference(cat['url'])
            if not scrap_reference_id:
                print(f"❌ Impossible de créer la référence pour {cat['nom']}")
                continue

            try:
                scraper.run(cat['url'], scrap_reference_id)
            except Exception as e:
                print(f"❌ Erreur scraping {cat['nom']}: {e}")
                continue

            if idx < len(categories):
                print(f"\n⏸️ Pause de 5 secondes...")
                time.sleep(5)

        elapsed_time = time.time() - start_time
        print(f"\n✅ TEST TERMINÉ en {elapsed_time:.2f} secondes!")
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
