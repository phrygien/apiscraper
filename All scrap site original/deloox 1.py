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
        self.website_id = 24
        self.use_tor = use_tor
        self.tor_port = tor_port
        self.tor_control_port = tor_control_port
        self.tor_password = tor_password
        self.current_ip = None
        self.request_count = 0
        self.requests_before_new_ip = random.randint(5, 10)
        
        # Configuration de la session
        self.session = self._create_session()
        
        self.current_variations = []
        self.processed_variations = set()  # Pour éviter les doublons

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
                time.sleep(5)
                
                self.current_ip = self._get_current_ip()
                print(f"🔄 Nouvelle IP Tor: {self.current_ip}")
                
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
            with Controller.from_port(port=self.tor_control_port) as controller:
                controller.authenticate()
                print("✅ Connexion Tor établie")
            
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
                self.request_count += 1
                
                print(f"  🌐 Tentative {attempt + 1}/{max_retries} pour {url}")
                if self.use_tor:
                    print(f"  🕵️  IP actuelle: {self.current_ip}")
                
                response = self.session.get(url, timeout=15)
                response.raise_for_status()
                
                if len(response.content) < 1000:
                    print(f"  ⚠️ Réponse trop petite ({len(response.content)} bytes)")
                    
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
                
                if e.response.status_code == 429:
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
        
        if self.use_tor and self.request_count >= self.requests_before_new_ip:
            print(f"\n🔄 Changement périodique d'IP après {self.request_count} requêtes")
            self.renew_tor_ip()
            self.request_count = 0
            self.requests_before_new_ip = random.randint(5, 10)
        
        return None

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

            # Suppression des doublons basée sur EAN + variation
            delete_query = """
                DELETE FROM scraped_product 
                WHERE web_site_id = %s AND ean = %s AND variation = %s
            """
            delete_values = (
                self.website_id,
                product_data.get('ean', ''),
                product_data.get('variation', 'Standard')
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
            
            # Créer une clé unique pour éviter les doublons en mémoire
            unique_key = f"{ean}_{variation}"
            self.processed_variations.add(unique_key)
            
            print(f"  ✅ Produit sauvegardé: {name[:30]}... - {variation} - {prix_ht}€ - EAN: {ean}")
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
                    
                    # Fonction récursive pour chercher l'EAN
                    def find_ean(obj):
                        if isinstance(obj, dict):
                            # Chercher dans les champs EAN
                            for ean_field in ['gtin14', 'gtin13', 'gtin12', 'gtin', 'sku', 'mpn']:
                                if ean_field in obj and obj[ean_field]:
                                    return str(obj[ean_field])
                            
                            # Chercher dans les variations
                            if 'hasVariant' in obj:
                                for variant in obj['hasVariant']:
                                    ean = find_ean(variant)
                                    if ean:
                                        return ean
                            
                            # Chercher récursivement
                            for key, value in obj.items():
                                if isinstance(value, (dict, list)):
                                    ean = find_ean(value)
                                    if ean:
                                        return ean
                        
                        elif isinstance(obj, list):
                            for item in obj:
                                ean = find_ean(item)
                                if ean:
                                    return ean
                        
                        return None
                    
                    ean = find_ean(json_ld)
                    if ean:
                        return ean
                        
            except (json.JSONDecodeError, AttributeError):
                continue
        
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
            r'ean\s*[:\s]*(\d{13})',
            r'gtin\s*[:\s]*(\d{13})',
            r'\b(871\d{10})\b',  # EAN néerlandais souvent 871...
            r'\b(\d{13})\b'       # Tout nombre de 13 chiffres
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                return match.group(1)
        
        return None

    def extract_product_data(self, html_content, product_url):
        """
        Extrait toutes les données produit du HTML et retourne TOUTES les variations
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
            elif image_url and image_url.startswith('/'):
                image_url = 'https://www.deloox.nl' + image_url
        
        # Récupérer les données JSON du produit
        product_div = soup.find('div', id='dx_product-page')
        if not product_div or not product_div.get('data-product'):
            print("⚠️  Données produit JSON non trouvées, utilisation de la méthode de secours")
            return self.extract_product_data_fallback(soup, product_url, image_url)
        
        try:
            json_str = product_div['data-product']
            json_str = json_str.replace('&quot;', '"').replace('&amp;', '&')
            product_json = json.loads(json_str)
        except json.JSONDecodeError as e:
            print(f"❌ Erreur de parsing JSON: {e}")
            return self.extract_product_data_fallback(soup, product_url, image_url)
        
        # Extraire le nom du vendeur (marque)
        vendor = 'N/A'
        brand_elem = soup.select_one('.dx_property-values--value a')
        if brand_elem:
            vendor = brand_elem.get_text(strip=True)
        
        if vendor == 'N/A' and product_json.get('name'):
            name_parts = product_json.get('name', '').split()
            vendor = name_parts[0] if name_parts else 'N/A'
        
        # Produit principal
        main_product = {
            'vendor': vendor,
            'name': product_json.get('name', 'N/A'),
            'product_type': product_json.get('type', 'N/A'),
            'variation': product_json.get('content', 'Standard'),
            'prix_ht': product_json.get('price', 0),
            'url': product_url,
            'image_url': image_url,
            'ean': ''
        }
        
        # Chercher l'EAN pour le produit principal
        main_ean = self.extract_ean_from_page(soup)
        main_product['ean'] = main_ean if main_ean else ''
        
        # Liste pour stocker tous les produits (principal + variations)
        all_products = []
        
        # Ajouter le produit principal avec une clé unique
        main_key = f"{main_product['ean']}_{main_product['variation']}"
        if main_key not in self.processed_variations:
            all_products.append(main_product)
        
        # Extraire toutes les variations
        if 'variants' in product_json and product_json['variants']:
            print(f"  📦 {len(product_json['variants'])} variations trouvées")
            
            for variant in product_json['variants']:
                variant_url = variant.get('url')
                if variant_url:
                    if variant_url.startswith('/'):
                        variant_url = 'https://www.deloox.nl' + variant_url
                else:
                    variant_url = product_url
                
                variation_product = {
                    'vendor': vendor,
                    'name': variant.get('name', main_product['name']),
                    'product_type': variant.get('type', main_product['product_type']),
                    'variation': variant.get('content', 'Standard'),
                    'prix_ht': variant.get('price', main_product['prix_ht']),
                    'url': variant_url,
                    'image_url': image_url,
                    'ean': ''  # Sera rempli si trouvé
                }
                
                # Chercher l'EAN pour cette variation
                if 'ean' in variant and variant['ean']:
                    variation_product['ean'] = str(variant['ean'])
                else:
                    # Essayer d'extraire l'EAN de la page de variation si différente
                    if variant_url != product_url:
                        try:
                            var_html = self.get_page_content(variant_url)
                            if var_html:
                                var_soup = BeautifulSoup(var_html, 'html.parser')
                                var_ean = self.extract_ean_from_page(var_soup)
                                if var_ean:
                                    variation_product['ean'] = var_ean
                        except:
                            pass
                
                # Vérifier si cette variation a déjà été traitée
                var_key = f"{variation_product['ean']}_{variation_product['variation']}"
                if var_key not in self.processed_variations:
                    all_products.append(variation_product)
        
        # Chercher aussi dans les badges de variations sur la page
        variation_badges = soup.select('.variation-badge')
        if variation_badges and not all_products:
            print(f"  📦 {len(variation_badges)} variations trouvées (badges)")
            
            for badge in variation_badges:
                var_text = badge.get_text(strip=True)
                if var_text and var_text != '...':
                    var_product = main_product.copy()
                    var_product['variation'] = var_text
                    
                    var_key = f"{var_product['ean']}_{var_text}"
                    if var_key not in self.processed_variations:
                        all_products.append(var_product)
        
        return all_products

    def extract_product_data_fallback(self, soup, product_url, image_url):
        """
        Méthode de secours pour extraire les données quand le JSON n'est pas disponible
        """
        print("  🔍 Utilisation de la méthode de secours")
        
        # Nom du produit
        name_elem = soup.select_one('h1')
        name = name_elem.get_text(strip=True) if name_elem else 'N/A'
        
        # Type
        type_elem = soup.select_one('.c-subtitle-rating')
        product_type = type_elem.get_text(strip=True) if type_elem else 'N/A'
        
        # Prix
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
        
        # Vendor
        vendor = 'N/A'
        vendor_elem = soup.select_one('.c-name span')
        if vendor_elem:
            vendor = vendor_elem.get_text(strip=True)
        
        # EAN
        ean = self.extract_ean_from_page(soup) or ''
        
        # Variations
        variations = []
        variant_elems = soup.select('.variant-container')
        for variant in variant_elems:
            content_elem = variant.select_one('.var-content-container')
            if content_elem:
                content_text = content_elem.get_text(strip=True)
                volume_match = re.search(r'(\d+\s*(?:ml|cl|L))', content_text, re.IGNORECASE)
                if volume_match:
                    variations.append(volume_match.group(1))
        
        # Si pas de variations dans variant-container, chercher les badges
        if not variations:
            badge_elems = soup.select('.variation-badge')
            for badge in badge_elems:
                var_text = badge.get_text(strip=True)
                if var_text and var_text != '...':
                    variations.append(var_text)
        
        # Créer la liste de tous les produits
        all_products = []
        
        # Produit principal (première variation ou Standard)
        if variations:
            main_variation = variations[0]
            main_key = f"{ean}_{main_variation}"
            if main_key not in self.processed_variations:
                all_products.append({
                    'vendor': vendor,
                    'name': name,
                    'product_type': product_type,
                    'variation': main_variation,
                    'prix_ht': price,
                    'url': product_url,
                    'image_url': image_url,
                    'ean': ean
                })
            
            # Autres variations
            for var in variations[1:]:
                var_key = f"{ean}_{var}"
                if var_key not in self.processed_variations:
                    all_products.append({
                        'vendor': vendor,
                        'name': name,
                        'product_type': product_type,
                        'variation': var,
                        'prix_ht': price,
                        'url': product_url,
                        'image_url': image_url,
                        'ean': ean
                    })
        else:
            # Pas de variations
            main_key = f"{ean}_Standard"
            if main_key not in self.processed_variations:
                all_products.append({
                    'vendor': vendor,
                    'name': name,
                    'product_type': product_type,
                    'variation': 'Standard',
                    'prix_ht': price,
                    'url': product_url,
                    'image_url': image_url,
                    'ean': ean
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
                    href = "https://www.deloox.nl" + href
                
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
                
                # Récupérer les variations affichées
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
        
        # Réinitialiser les variations traitées pour cette catégorie
        self.processed_variations = set()
        
        while True:
            print(f"\n📄 Page {page_num}: {current_url}")
            
            category_products = self.parse_category_page(current_url)
            print(f"🔍 {len(category_products)} produits trouvés")
            
            successful_products = 0
            total_variations = 0
            
            for i, cat_product in enumerate(category_products, 1):
                try:
                    print(f"\n  [{i}/{len(category_products)}] {cat_product['name']}")
                    if cat_product['variations_displayed']:
                        print(f"      Variations affichées: {', '.join(cat_product['variations_displayed'])}")
                    
                    product_html = self.get_page_content(cat_product['url'])
                    if not product_html:
                        continue
                    
                    all_products = self.extract_product_data(product_html, cat_product['url'])
                    
                    if not all_products:
                        continue
                    
                    # Sauvegarder toutes les variations
                    variations_saved = 0
                    for prod in all_products:
                        # Compléter avec les infos de la catégorie si manquantes
                        if prod['vendor'] == 'N/A':
                            prod['vendor'] = cat_product['vendor']
                        if prod['name'] == 'N/A':
                            prod['name'] = cat_product['name']
                        if prod['product_type'] == 'N/A':
                            prod['product_type'] = cat_product['type']
                        
                        if self.save_scraped_product(prod, scrap_reference_id):
                            variations_saved += 1
                    
                    if variations_saved > 0:
                        successful_products += 1
                        total_variations += variations_saved
                        print(f"  📊 {variations_saved} variations sauvegardées")
                    
                    delay = random.uniform(2, 5)
                    print(f"  ⏳ Pause de {delay:.1f}s...")
                    time.sleep(delay)
                    
                except Exception as e:
                    print(f"  ❌ Erreur: {e}")
                    continue
            
            print(f"\n✅ {successful_products}/{len(category_products)} produits traités, {total_variations} variations totales")
            
            # Vérifier page suivante
            html_content = self.get_page_content(current_url)
            if not html_content:
                break
            
            soup = BeautifulSoup(html_content, 'html.parser')
            next_page = soup.select_one('.dx_button.dx_button-cta.dx_button-secondary[data-dir="down"]')
            
            if next_page:
                next_url = next_page.get("href")
                if next_url:
                    current_url = "https://www.deloox.nl" + next_url
                    page_num += 1
                    print(f"\n➡ Page suivante: {current_url}")
                    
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
        {'nom': 'Fragrances', 'url': 'https://www.deloox.nl/categorie/1000003/parfum.html'},
        {'nom': 'Skincare', 'url': 'https://www.deloox.nl/categorie/1000004/skincare.html'},
        {'nom': 'Haircare', 'url': 'https://www.deloox.nl/categorie/1000002/haircare.html'},
        {'nom': 'Makeup', 'url': 'https://www.deloox.nl/categorie/1000007/make-up.html'},
        {'nom': 'Lifestyle', 'url': 'https://www.deloox.nl/categorie/1119084/lifestyle.html'}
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
        total_variations = 0
        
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
            
            # Compter les variations uniques
            cursor = scraper.connection.cursor()
            cursor.execute("""
                SELECT COUNT(DISTINCT CONCAT(ean, '_', variation)) 
                FROM scraped_product 
                WHERE scrap_reference_id = %s
            """, (scrap_reference_id,))
            var_count = cursor.fetchone()[0]
            cursor.close()
            
            total_products += count
            total_variations += var_count
            print(f"\n📊 {count} produits sauvegardés ({var_count} variations uniques)")

            if cat_index < len(categories):
                print(f"\n⏳ Pause de 60 secondes...")
                time.sleep(60)

        end_time = datetime.now()
        duration = end_time - start_time
        
        print(f"\n{'='*60}")
        print(f"✅ SCRAPING TERMINÉ")
        print(f"📊 Total: {total_products} entrées, {total_variations} variations uniques")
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
