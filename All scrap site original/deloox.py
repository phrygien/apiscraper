import mysql.connector
from datetime import datetime
from mysql.connector import Error
import requests
from bs4 import BeautifulSoup
import json
import time
import re
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import socks
import socket
from stem import Signal
from stem.control import Controller
import random


class Scraper:
    def __init__(self, db_config, use_tor=True, tor_port=9050, tor_control_port=9051, tor_password=None):
        self.db_config = db_config
        self.connection = None
        self.website_id = 18
        self.use_tor = use_tor
        self.tor_port = tor_port
        self.tor_control_port = tor_control_port
        self.tor_password = tor_password
        self.current_ip = None
        self.request_count = 0
        self.requests_before_new_ip = random.randint(5, 10)  # Changement d'IP aléatoire entre 5 et 10 requêtes
        
        # Configuration de la session
        self.session = self._create_session()
        
        self.current_variations = []

    def _create_session(self):
        """Crée une session avec ou sans Tor"""
        session = requests.Session()
        
        if self.use_tor:
            # Configuration du proxy SOCKS5 Tor
            session.proxies = {
                'http': f'socks5h://127.0.0.1:{self.tor_port}',
                'https': f'socks5h://127.0.0.1:{self.tor_port}'
            }
            
            # Obtenir l'IP actuelle
            self.current_ip = self._get_current_ip(session)
            print(f"🔄 Tor initialisé - IP: {self.current_ip}")
        
        # Configuration des retries
        retry_strategy = Retry(
            total=3,
            backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["HEAD", "GET", "OPTIONS"]
        )
        
        adapter = HTTPAdapter(max_retries=retry_strategy)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        
        session.headers.update({
            'User-Agent': self._get_random_user_agent(),
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'fr,fr-FR;q=0.8,en-US;q=0.5,en;q=0.3',
            'Accept-Encoding': 'gzip, deflate, br',
            'Connection': 'keep-alive',
            'Upgrade-Insecure-Requests': '1',
            'Cache-Control': 'max-age=0',
        })
        
        return session

    def _get_random_user_agent(self):
        """Retourne un User-Agent aléatoire"""
        user_agents = [
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36',
            'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/121.0',
            'Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:121.0) Gecko/20100101 Firefox/121.0',
        ]
        return random.choice(user_agents)

    def _get_current_ip(self, session=None):
        """Obtient l'IP actuelle via Tor"""
        if not session:
            session = self.session
        try:
            response = session.get('https://api.ipify.org?format=json', timeout=10)
            if response.status_code == 200:
                return response.json()['ip']
        except:
            pass
        return "Inconnue"

    def renew_tor_ip(self):
        """Renouvelle l'IP Tor"""
        if not self.use_tor:
            return False
        
        try:
            with Controller.from_port(port=self.tor_control_port) as controller:
                if self.tor_password:
                    controller.authenticate(password=self.tor_password)
                else:
                    controller.authenticate()
                controller.signal(Signal.NEWNYM)
                time.sleep(5)  # Attendre que la nouvelle IP soit active
                
                # Mettre à jour l'IP
                self.current_ip = self._get_current_ip()
                print(f"🔄 Nouvelle IP Tor: {self.current_ip}")
                
                # Recréer la session avec la nouvelle IP
                self.session = self._create_session()
                return True
        except Exception as e:
            print(f"❌ Erreur lors du renouvellement IP Tor: {e}")
            return False

    def check_tor_connection(self):
        """Vérifie si Tor est correctement configuré"""
        if not self.use_tor:
            return True
        
        try:
            # Vérifier que Tor tourne
            with Controller.from_port(port=self.tor_control_port) as controller:
                controller.authenticate()
                print("✅ Connexion Tor établie")
            
            # Vérifier l'IP
            ip = self._get_current_ip()
            print(f"🌐 IP actuelle: {ip}")
            return True
        except Exception as e:
            print(f"❌ Erreur de connexion Tor: {e}")
            print("Assurez-vous que Tor est lancé avec:")
            print("  sudo systemctl start tor")
            print("  ou")
            print("  tor --ControlPort 9051 --CookieAuthentication 0 --HashedControlPassword ''")
            return False

    def get_page_content(self, url, max_retries=3):
        """Récupère le contenu d'une page avec Tor et gestion d'erreurs"""
        
        for attempt in range(max_retries):
            try:
                # Incrémenter le compteur de requêtes
                self.request_count += 1
                
                print(f"  🌐 Tentative {attempt + 1}/{max_retries} pour {url}")
                if self.use_tor:
                    print(f"  🕵️  IP actuelle: {self.current_ip}")
                
                response = self.session.get(url, timeout=15)
                response.raise_for_status()
                
                # Vérifier la taille de la réponse
                if len(response.content) < 1000:
                    print(f"  ⚠️ Réponse trop petite ({len(response.content)} bytes)")
                    
                    # Changer d'IP et réessayer
                    if self.use_tor and attempt < max_retries - 1:
                        print("  🔄 Changement d'IP Tor...")
                        self.renew_tor_ip()
                        time.sleep(3)
                        continue
                
                return response.text
                
            except requests.exceptions.ConnectionError as e:
                print(f"  ⚠️ Erreur de connexion: {e}")
                
                if self.use_tor and attempt < max_retries - 1:
                    print("  🔄 Changement d'IP Tor...")
                    self.renew_tor_ip()
                    wait_time = 5 * (attempt + 1)
                    print(f"  ⏳ Attente de {wait_time}s...")
                    time.sleep(wait_time)
                elif attempt < max_retries - 1:
                    wait_time = 5 * (attempt + 1)
                    print(f"  ⏳ Attente de {wait_time}s...")
                    time.sleep(wait_time)
                    
            except requests.exceptions.Timeout as e:
                print(f"  ⚠️ Timeout: {e}")
                if attempt < max_retries - 1:
                    wait_time = 3 * (attempt + 1)
                    print(f"  ⏳ Attente de {wait_time}s...")
                    time.sleep(wait_time)
                    
            except requests.exceptions.HTTPError as e:
                print(f"  ❌ Erreur HTTP {e.response.status_code}")
                
                if e.response.status_code == 429:  # Too Many Requests
                    if self.use_tor:
                        print("  🔄 Changement d'IP Tor pour éviter le rate limiting...")
                        self.renew_tor_ip()
                    
                    wait_time = 30 * (attempt + 1)
                    print(f"  ⏳ Attente longue de {wait_time}s...")
                    time.sleep(wait_time)
                    
                elif e.response.status_code in [500, 502, 503, 504]:
                    if attempt < max_retries - 1:
                        wait_time = 10 * (attempt + 1)
                        print(f"  ⏳ Attente de {wait_time}s...")
                        time.sleep(wait_time)
                break
                
            except Exception as e:
                print(f"  ❌ Erreur inattendue: {e}")
                if attempt < max_retries - 1:
                    time.sleep(5)
                else:
                    break
        
        # Changer d'IP périodiquement même en cas de succès
        if self.use_tor and self.request_count >= self.requests_before_new_ip:
            print(f"\n🔄 Changement périodique d'IP après {self.request_count} requêtes")
            self.renew_tor_ip()
            self.request_count = 0
            self.requests_before_new_ip = random.randint(5, 10)
        
        return None

    # [Les autres méthodes restent les mêmes que dans la version précédente]
    # connect_db(), create_scrap_reference(), save_scraped_product(), close(), 
    # extract_ean_from_page(), extract_product_data(), extract_product_data_fallback(),
    # parse_category_page(), run()

    def connect_db(self):
        """Connexion à la base de données MySQL"""
        try:
            self.connection = mysql.connector.connect(**self.db_config)
            if self.connection.is_connected():
                print("✅ Database connection success")
                return True
        except Error as e:
            print(f"❌ Database connection refused: {e}")
            return False

    def create_scrap_reference(self, url):
        """Crée une nouvelle référence de scraping et retourne son ID"""
        try:
            cursor = self.connection.cursor()
            query = "INSERT INTO scrap_reference (web_site_id, path, tool, executed_at) VALUES (%s, %s, %s, %s)"
            executed_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            cursor.execute(query, (self.website_id, url, "BEAUTIFULSOUP_TOR", executed_at))
            self.connection.commit()
            scrap_reference_id = cursor.lastrowid
            cursor.close()
            print(f"📝 Nouvelle référence de scraping créée: ID {scrap_reference_id}")
            return scrap_reference_id
        except Error as e:
            print(f"❌ Erreur création référence scraping: {e}")
            return None

    def save_scraped_product(self, product_data, scrap_reference_id):
        """Sauvegarde un produit scrapé dans la nouvelle table"""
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

            # Insertion de la ligne
            query = """
                INSERT INTO scraped_product (
                    web_site_id, vendor, name, type, variation, 
                    prix_ht, currency, url, scrap_reference_id, image_url, ean
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """

            # Préparer les données pour la nouvelle structure
            vendor = product_data.get('vendor', 'N/A')
            name = product_data.get('name', 'N/A')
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
            print(f"  ✅ Produit sauvegardé: {name} - {variation}")
            return True

        except Error as e:
            print(f"❌ Erreur sauvegarde produit: {e}")
            return False

    def close(self):
        """Ferme la connexion"""
        if self.connection and self.connection.is_connected():
            self.connection.close()
            print("🔌 Connexion MySQL fermée")

    def extract_ean_from_page(self, soup, product_id=None):
        """
        Extrait l'EAN de différentes sources dans la page
        """
        ean = None
        
        # 1. Chercher dans les scripts JSON-LD
        json_ld_scripts = soup.find_all('script', type='application/ld+json')
        for script in json_ld_scripts:
            try:
                if script.string:
                    content = script.string.strip()
                    if content.startswith('<!--'):
                        content = content[4:]
                    if content.endswith('-->'):
                        content = content[:-3]
                    
                    json_ld = json.loads(content)
                    if isinstance(json_ld, dict):
                        for ean_field in ['gtin14', 'gtin13', 'gtin12', 'gtin', 'sku', 'mpn']:
                            if ean_field in json_ld and json_ld[ean_field]:
                                ean = json_ld[ean_field]
                                if ean:
                                    break
                    elif isinstance(json_ld, list):
                        for item in json_ld:
                            if isinstance(item, dict):
                                for ean_field in ['gtin14', 'gtin13', 'gtin12', 'gtin', 'sku', 'mpn']:
                                    if ean_field in item and item[ean_field]:
                                        ean = item[ean_field]
                                        if ean:
                                            break
            except (json.JSONDecodeError, AttributeError):
                continue
        
        if ean:
            return str(ean).strip()
        
        # 2. Chercher dans les attributs data-*
        ean_elements = soup.find_all(attrs={'data-ean': True})
        for elem in ean_elements:
            ean = elem.get('data-ean')
            if ean:
                elem_id = elem.get('data-product-id') or elem.get('data-id')
                if not product_id or str(elem_id) == str(product_id):
                    return str(ean).strip()
        
        # 3. Chercher dans le texte "Numéro d'article:" ou "EAN:"
        text = soup.get_text()
        patterns = [
            r'num[eé]ro\s+d[’\']article\s*[:\s]*(\d+)',
            r'article\s+number\s*[:\s]*(\d+)',
            r'ean\s*[:\s]*(\d+)',
            r'gtin\s*[:\s]*(\d+)'
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                return match.group(1)
        
        return None

    def extract_product_data(self, html_content, product_url):
        """
        Extrait toutes les données produit du HTML
        """
        soup = BeautifulSoup(html_content, 'html.parser')
        
        # Récupérer l'image du produit
        image_element = soup.select_one('.splide__slide.dx_product-image__main-image picture img')
        if not image_element:
            image_element = soup.select_one('.c-image img')
        
        image_url = None
        if image_element:
            image_url = image_element.get('src')
            if image_url and image_url.startswith('//'):
                image_url = 'https:' + image_url
        
        # Récupérer les données JSON du produit
        product_div = soup.find('div', id='dx_product-page')
        if not product_div or not product_div.get('data-product'):
            print("⚠️  Données produit JSON non trouvées")
            return self.extract_product_data_fallback(soup, product_url, image_url)
        
        try:
            json_str = product_div['data-product']
            json_str = json_str.replace('&quot;', '"').replace('&amp;', '&')
            product_json = json.loads(json_str)
        except json.JSONDecodeError as e:
            print(f"❌ Erreur de parsing JSON: {e}")
            return self.extract_product_data_fallback(soup, product_url, image_url)
        
        # Extraire le nom du vendeur (marque)
        name_parts = product_json.get('name', '').split()
        vendor = name_parts[0] if name_parts else 'N/A'
        
        if vendor == 'N/A':
            brand_elem = soup.select_one('.dx_property-values--value a')
            if brand_elem:
                vendor = brand_elem.get_text(strip=True)
        
        # Produit principal
        main_product = {
            'id': product_json.get('id'),
            'name': product_json.get('name'),
            'type': product_json.get('type', 'N/A'),
            'content': product_json.get('content'),
            'price': product_json.get('price'),
            'url': product_url,
            'image_url': image_url,
            'vendor': vendor
        }
        
        # Chercher l'EAN pour le produit principal
        main_ean = self.extract_ean_from_page(soup, main_product['id'])
        main_product['ean'] = main_ean if main_ean else ''
        
        # Liste pour stocker tous les produits (principal + variations)
        all_products = []
        
        # Ajouter le produit principal
        all_products.append({
            'vendor': vendor,
            'name': main_product['name'],
            'product_type': main_product['type'],
            'variation': main_product['content'] or 'Standard',
            'prix_ht': main_product['price'],
            'url': main_product['url'],
            'image_url': main_product['image_url'],
            'ean': main_product['ean'],
            'is_main': True
        })
        
        # Extraire toutes les variations
        if 'variants' in product_json and product_json['variants']:
            print(f"  📦 {len(product_json['variants'])} variations trouvées")
            
            for variant in product_json['variants']:
                variant_url = variant.get('url')
                if variant_url:
                    if variant_url.startswith('/'):
                        variant_url = 'https://www.deloox.be' + variant_url
                else:
                    variant_url = product_url
                
                variation_product = {
                    'vendor': vendor,
                    'name': variant.get('name', main_product['name']),
                    'product_type': variant.get('type', main_product['type']),
                    'variation': variant.get('content', 'Standard'),
                    'prix_ht': variant.get('price', main_product['price']),
                    'url': variant_url,
                    'image_url': image_url,
                    'ean': '',  # EAN rarement présent dans les variations
                    'is_main': False
                }
                all_products.append(variation_product)
        
        return all_products

    def extract_product_data_fallback(self, soup, product_url, image_url):
        """
        Méthode de secours pour extraire les données quand le JSON n'est pas disponible
        """
        print("  🔍 Utilisation de la méthode de secours")
        
        name_elem = soup.select_one('h1')
        name = name_elem.get_text(strip=True) if name_elem else 'N/A'
        
        type_elem = soup.select_one('.c-subtitle-rating')
        product_type = type_elem.get_text(strip=True) if type_elem else 'N/A'
        
        price_elem = soup.select_one('.c-price .c-new')
        price = 0
        if price_elem:
            price_text = price_elem.get_text(strip=True)
            price_match = re.search(r'[\d\.,]+', price_text.replace(',', '.'))
            if price_match:
                try:
                    price = float(price_match.group().replace(',', '.'))
                except ValueError:
                    pass
        
        vendor = 'N/A'
        vendor_elem = soup.select_one('.c-name span')
        if vendor_elem:
            vendor = vendor_elem.get_text(strip=True)
        
        variations = []
        variant_elems = soup.select('.variant-container')
        for variant in variant_elems:
            content_elem = variant.select_one('.var-content-container')
            if content_elem:
                content_text = content_elem.get_text(strip=True)
                volume_match = re.search(r'(\d+\s*(?:ml|cl|L))', content_text, re.IGNORECASE)
                if volume_match:
                    variations.append(volume_match.group(1))
        
        main_product = {
            'vendor': vendor,
            'name': name,
            'product_type': product_type,
            'variation': variations[0] if variations else 'Standard',
            'prix_ht': price,
            'url': product_url,
            'image_url': image_url,
            'ean': self.extract_ean_from_page(soup) or ''
        }
        
        all_products = [main_product]
        
        if len(variations) > 1:
            for var in variations[1:]:
                all_products.append({
                    'vendor': vendor,
                    'name': name,
                    'product_type': product_type,
                    'variation': var,
                    'prix_ht': price,
                    'url': product_url,
                    'image_url': image_url,
                    'ean': '',
                    'is_main': False
                })
        
        return all_products

    def parse_category_page(self, url):
        """Parse une page de catégorie pour extraire les produits"""
        html_content = self.get_page_content(url)
        if not html_content:
            return []
        
        soup = BeautifulSoup(html_content, 'html.parser')
        product_elements = soup.select(".c-article-block")
        
        products = []
        for product in product_elements:
            try:
                link = product.select_one(".c-fullname a")
                if not link:
                    continue
                
                href = link.get("href")
                if href.startswith('/'):
                    href = "https://www.deloox.be" + href
                
                span_vendor = product.select_one(".c-name span")
                vendor = span_vendor.get_text(strip=True) if span_vendor else "No brand"
                
                product_info = product.select_one("span.c-name > span:nth-of-type(2)")
                if product_info:
                    lines = product_info.get_text(strip=True).split("\n")
                    product_name = lines[0].strip() if lines else "No name"
                    product_type = lines[1].strip() if len(lines) > 1 else "No type"
                else:
                    product_name = "No name"
                    product_type = "No type"
                
                variations = []
                variation_elements = product.select(".variation-badge")
                for var_elem in variation_elements:
                    var_text = var_elem.get_text(strip=True)
                    if var_text and var_text != '...':
                        variations.append(var_text)
                
                products.append({
                    'url': href,
                    'vendor': vendor,
                    'name': product_name,
                    'type': product_type,
                    'variations_displayed': variations
                })
                
            except Exception as e:
                print(f"⚠️  Erreur: {e}")
                continue
        
        return products

    def run(self, url, scrap_reference_id):
        """Exécute le scraping pour une catégorie"""
        current_url = url
        page_num = 1
        
        while True:
            print(f"\n📄 Page {page_num}: {current_url}")
            
            category_products = self.parse_category_page(current_url)
            print(f"🔍 {len(category_products)} produits trouvés")
            
            successful_products = 0
            
            for i, cat_product in enumerate(category_products, 1):
                try:
                    print(f"\n  [{i}/{len(category_products)}] {cat_product['name']}")
                    
                    product_html = self.get_page_content(cat_product['url'])
                    if not product_html:
                        continue
                    
                    all_products = self.extract_product_data(product_html, cat_product['url'])
                    
                    if not all_products:
                        continue
                    
                    for prod in all_products:
                        if prod['vendor'] == 'N/A':
                            prod['vendor'] = cat_product['vendor']
                        if prod['name'] == 'N/A':
                            prod['name'] = cat_product['name']
                        if prod['product_type'] == 'N/A':
                            prod['product_type'] = cat_product['type']
                        
                        self.save_scraped_product(prod, scrap_reference_id)
                    
                    successful_products += 1
                    
                    delay = random.uniform(2, 5)
                    print(f"  ⏳ Pause de {delay:.1f}s...")
                    time.sleep(delay)
                    
                except Exception as e:
                    print(f"  ❌ Erreur: {e}")
                    continue
            
            print(f"\n✅ {successful_products}/{len(category_products)} produits traités")
            
            # Vérifier page suivante
            html_content = self.get_page_content(current_url)
            if not html_content:
                break
            
            soup = BeautifulSoup(html_content, 'html.parser')
            next_page = soup.select_one('.dx_button.dx_button-cta.dx_button-secondary[data-dir="down"]')
            
            if next_page:
                next_url = next_page.get("href")
                if next_url:
                    current_url = "https://www.deloox.be" + next_url
                    page_num += 1
                    print(f"\n➡ Page suivante: {current_url}")
                    
                    # Changer d'IP avant la page suivante
                    if self.use_tor:
                        print("🔄 Changement d'IP pour la nouvelle page...")
                        self.renew_tor_ip()
                    
                    time.sleep(10)
                else:
                    break
            else:
                break


def main():
    # Configuration de la base de données
    db_config = {
        'host': '127.0.0.1',
        'user': 'hary',
        'password': 'hary@4Xg!9#Tz&Pq7',
        'database': 'benchmark_cosma',
    }

    categories = [
	{'nom': 'Fragrances', 'url': 'https://www.deloox.com/category/1000003/fragrances.html'},
	{'nom': 'Skincare', 'url': 'https://www.deloox.com/category/1000004/skincare.html'},
	{'nom': 'Makeup', 'url': 'https://www.deloox.com/category/1000007/makeup.html'},
        {'nom': 'Parfum', 'url': 'https://www.deloox.be/categorie/1000003/parfum.html'},
        {'nom': 'Soin', 'url': 'https://www.deloox.be/categorie/1000004/soin-de-la-peau.html'},
        {'nom': 'Maquillage', 'url': 'https://www.deloox.be/categorie/1000007/maquillage.html'},
        {'nom': 'LifeStyle', 'url': 'https://www.deloox.be/categorie/1119084/lifestyle.html'}
    ]

    # Configuration Tor
    USE_TOR = True  # Mettre à False pour désactiver Tor
    TOR_PORT = 9050  # Port SOCKS par défaut
    TOR_CONTROL_PORT = 9051  # Port de contrôle
    
    # Initialisation du scraper avec Tor
    scraper = Scraper(
        db_config, 
        use_tor=USE_TOR,
        tor_port=TOR_PORT,
        tor_control_port=TOR_CONTROL_PORT
    )

    try:
        # Vérifier la connexion Tor si activée
        if USE_TOR and not scraper.check_tor_connection():
            print("❌ Problème avec Tor. Désactivez Tor ou corrigez la configuration.")
            response = input("Continuer sans Tor ? (o/n): ")
            if response.lower() != 'o':
                return 1
            scraper.use_tor = False
            scraper.session = scraper._create_session()

        # Connexion à la base de données
        if not scraper.connect_db():
            print("❌ Impossible de continuer sans connexion DB")
            return 1

        start_time = datetime.now()
        print(f"\n🚀 Début du scraping: {start_time.strftime('%Y-%m-%d %H:%M:%S')}")
        print("="*60)

        total_products = 0
        
        for cat_index, cat in enumerate(categories, 1):
            print(f"\n{'='*60}")
            print(f"📁 CATÉGORIE {cat_index}/{len(categories)}: {cat['nom']}")
            print(f"{'='*60}")

            # Changer d'IP pour chaque catégorie
            if USE_TOR:
                print("🔄 Nouvelle IP pour cette catégorie...")
                scraper.renew_tor_ip()

            scrap_reference_id = scraper.create_scrap_reference(cat['url'])
            if not scrap_reference_id:
                continue

            scraper.run(cat['url'], scrap_reference_id)
            
            cursor = scraper.connection.cursor()
            cursor.execute("SELECT COUNT(*) FROM scraped_product WHERE scrap_reference_id = %s", (scrap_reference_id,))
            count = cursor.fetchone()[0]
            cursor.close()
            total_products += count
            print(f"\n📊 {count} produits sauvegardés")

            if cat_index < len(categories):
                print(f"\n⏳ Pause de 60 secondes...")
                time.sleep(60)

        end_time = datetime.now()
        duration = end_time - start_time
        
        print(f"\n{'='*60}")
        print(f"✅ SCRAPING TERMINÉ")
        print(f"📊 Total: {total_products} produits")
        print(f"⏱️  Durée: {duration}")
        print(f"{'='*60}")

    except Exception as e:
        print(f"❌ Erreur: {e}")
        import traceback
        traceback.print_exc()
        return 1
    finally:
        scraper.close()


if __name__ == "__main__":
    import re
    # Installation des dépendances Tor nécessaires :
    # pip install pysocks stem
    main()
