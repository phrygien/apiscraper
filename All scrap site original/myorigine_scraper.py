import requests
from bs4 import BeautifulSoup
import time
import json
import csv
from urllib.parse import urljoin, urlparse, parse_qs, urlencode, urlunparse
import mysql.connector
from mysql.connector import Error
from datetime import datetime
from decimal import Decimal
import re
import logging
import sys
import os


class MyOriginesScraper:
    def __init__(self, db_config=None):
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        })
        self.base_url = "https://www.my-origines.com"
        self.source_domain = "my-origines.com"

        # Configuration MySQL
        self.db_config = db_config
        self.connection = None

        # ID du site web dans la table web_site (à adapter selon votre configuration)
        self.web_site_id = 2  # MyOrigines

        # Statistiques
        self.stats = {
            'nouveaux': 0,
            'mis_a_jour': 0,
            'ignores': 0,
            'erreurs': 0,
            'prix_max_atteints': 0,
            'variations_ajoutees': 0,
            'variations_maj': 0
        }

        # Configuration du logging
        self.setup_logging()

        if self.db_config:
            self.connect_to_database()
            self.create_scrap_reference()

    def setup_logging(self):
        """Configure le système de logs avec encodage UTF-8"""
        log_dir = "logs"
        os.makedirs(log_dir, exist_ok=True)

        # Forcer l'encodage UTF-8 pour éviter les problèmes de caractères
        if sys.platform.startswith('win'):
            if hasattr(sys.stdout, 'reconfigure'):
                sys.stdout.reconfigure(encoding='utf-8')
            if hasattr(sys.stderr, 'reconfigure'):
                sys.stderr.reconfigure(encoding='utf-8')

        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(levelname)s - %(message)s',
            handlers=[
                logging.FileHandler(f"{log_dir}/myorigines_scraper_{datetime.now().strftime('%Y%m%d')}.log",
                                    encoding='utf-8'),
                logging.StreamHandler(sys.stdout)
            ]
        )
        self.logger = logging.getLogger(__name__)

    def safe_log_info(self, message):
        """Méthode sécurisée pour logger les messages avec caractères Unicode"""
        try:
            self.logger.info(message)
        except UnicodeEncodeError:
            safe_message = message.encode('utf-8', errors='replace').decode('utf-8')
            self.logger.info(safe_message)

    def connect_to_database(self):
        """Établit la connexion à la base de données MySQL"""
        try:
            self.connection = mysql.connector.connect(**self.db_config)
            if self.connection.is_connected():
                self.safe_log_info("Connexion à MySQL établie")
        except Error as e:
            self.safe_log_info(f"Erreur de connexion MySQL: {e}")
            self.connection = None

    def create_scrap_reference(self):
        """Crée une entrée dans scrap_reference pour ce scraping"""
        if not self.connection:
            return None

        try:
            cursor = self.connection.cursor()
            query = """
                INSERT INTO scrap_reference
                (web_site_id, path, executed_at, tool)
                VALUES (%s, %s, %s, %s)
            """
            values = (
                self.web_site_id,
                'scraping_myorigines',
                datetime.now(),
                'python_scraper'
            )
            cursor.execute(query, values)
            self.scrap_reference_id = cursor.lastrowid
            self.connection.commit()
            cursor.close()

            self.safe_log_info(f"Référence de scraping créée: ID {self.scrap_reference_id}")
            return self.scrap_reference_id
        except Error as e:
            self.safe_log_info(f"Erreur création scrap_reference: {e}")
            return None

    def update_scrap_reference_finished(self):
        """Met à jour la date de fin du scraping"""
        if not self.connection or not hasattr(self, 'scrap_reference_id'):
            return

        try:
            cursor = self.connection.cursor()
            query = """
                UPDATE scrap_reference
                SET finished_at = %s
                WHERE id = %s
            """
            values = (datetime.now(), self.scrap_reference_id)
            cursor.execute(query, values)
            self.connection.commit()
            cursor.close()

            self.safe_log_info(f"Référence de scraping terminée: ID {self.scrap_reference_id}")
        except Error as e:
            self.safe_log_info(f"Erreur mise à jour scrap_reference: {e}")

    def parse_price(self, price_str):
        """Convertit un prix en string vers un Decimal"""
        if not price_str:
            return None

        clean_price = price_str.replace('€', '').replace(' ', '').replace(',', '.').strip()
        try:
            return Decimal(clean_price)
        except:
            return None

    def extract_quantity_from_text(self, text):
        """Extrait la quantité en ML d'un texte donné"""
        if not text:
            return None

        quantity_patterns = [
            r'(\d+)\s*ml',  # 100 ml
            r'(\d+)\s*ml\.',  # 100 ml.
            r'(\d+)\s*mL',  # 100 mL
            r'(\d+)\s*ML',  # 100 ML
            r'(\d+(?:[.,]\d+)?)\s*ml',  # 100.5 ml
            r'(\d+)\s*l',  # 1 l (convertir en ml)
            r'(\d+(?:[.,]\d+)?)\s*L',  # 1.5 L (convertir en ml)
        ]

        for pattern in quantity_patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                quantity = float(matches[0].replace(',', '.'))

                # Conversion litres → millilitres
                if 'l' in pattern.lower():
                    quantity = quantity * 1000

                return int(quantity)
        return None

    def extract_ean_from_gtm_script(self, soup):
        """
        Extrait les EANs depuis le script GTMDataLayer
        Retourne un dictionnaire avec:
        - 'principal': EAN principal du produit
        - 'eans_list': Liste complète des EANs avec leurs infos
        - 'product_id': ID principal du produit
        """
        try:
            # Trouver le script GTMDataLayer
            script_tag = soup.find('script', {'id': 'GTMDataLayer'})
            if not script_tag or not script_tag.string:
                return None

            # Parser le JSON
            data = json.loads(script_tag.string.strip())
            product_data = data.get('product', {})

            # Extraire les informations importantes
            product_id = product_data.get('id', '')
            principal_ean = product_data.get('ean', '')
            eans_list = product_data.get('eans', [])

            return {
                'principal': principal_ean,
                'eans_list': eans_list,
                'product_id': product_id
            }

        except json.JSONDecodeError as e:
            self.safe_log_info(f"Erreur parsing JSON GTMDataLayer: {e}")
            return None
        except Exception as e:
            self.safe_log_info(f"Erreur extraction EAN GTM: {e}")
            return None

    def get_ean_for_variation(self, variation_pid, ean_data, variation_index):
        """
        Détermine l'EAN pour une variation spécifique
        """
        if not ean_data:
            return ''

        eans_list = ean_data.get('eans_list', [])

        # Si on a une liste d'EANs, essayer de mapper avec la variation
        if eans_list:
            # Cas 1: Si on a exactement autant d'EANs que de variations
            # On utilise l'index de la variation
            if len(eans_list) > variation_index:
                return eans_list[variation_index].get('ean', '')

            # Cas 2: Chercher un EAN avec disponibilité correspondante
            for ean_item in eans_list:
                if ean_item.get('availability', True):
                    return ean_item.get('ean', '')

            # Cas 3: Retourner le premier EAN
            if eans_list:
                return eans_list[0].get('ean', '')

        # Par défaut, retourner l'EAN principal
        return ean_data.get('principal', '')

    def extract_variations_from_details(self, soup, id_produit_principal):
        """
        Extrait les variations de produit depuis la page de détail MyOrigines
        avec leurs EANs respectifs
        """
        variations = []

        try:
            # Extraire les données EAN du script GTM
            ean_data = self.extract_ean_from_gtm_script(soup)

            # Recherche des variations dans le conteneur des tailles
            # Essayer d'abord le conteneur spécifique pour produit simple
            size_container = soup.find('div', class_='mo-productdetail-infos-single')

            # Si pas trouvé, chercher le conteneur général
            if not size_container:
                size_container = soup.find('div', class_='mo-productdetail-infos-size')

            if not size_container:
                return variations

            # Trouver tous les labels de variation
            variation_labels = size_container.find_all('label', class_='mo-custom-label')

            for index, label in enumerate(variation_labels):
                variation_data = {}

                # ID de la variation depuis l'input radio
                input_radio = label.find('input', {'name': 'product-variant'})
                if input_radio:
                    # Extraire le PID de différentes manières
                    variation_pid = ''

                    # Méthode 1: depuis data-url
                    if input_radio.get('data-url'):
                        data_url = input_radio.get('data-url', '')
                        pid_match = re.search(r'pid=(\d+\w+)', data_url)
                        if pid_match:
                            variation_pid = pid_match.group(1)

                    # Méthode 2: depuis data-pid
                    if not variation_pid and input_radio.get('data-pid'):
                        variation_pid = input_radio.get('data-pid')

                    # Méthode 3: utiliser l'ID principal si pas trouvé
                    if not variation_pid:
                        variation_pid = id_produit_principal

                    variation_data['id_variation'] = variation_pid

                    # Déterminer l'EAN pour cette variation
                    ean = self.get_ean_for_variation(variation_pid, ean_data, index)
                    variation_data['ean'] = ean

                # ID produit principal
                variation_data['id_produit'] = id_produit_principal

                # Extraire les informations de variation
                type_parts = []
                quantite_ml = None

                # Trouver tous les éléments de prix/info
                pricer_elems = label.find_all('p', class_='mo-text-pricer')

                for pricer in pricer_elems:
                    text = pricer.get_text(strip=True)
                    if text:
                        type_parts.append(text)
                        # Essayer d'extraire la quantité
                        if quantite_ml is None:
                            quantite_ml = self.extract_quantity_from_text(text)

                # Si pas d'éléments mo-text-pricer, chercher dans d'autres classes
                if not pricer_elems:
                    # Chercher dans le contenu du label
                    content_div = label.find('div', class_='mo-custom-content')
                    if content_div:
                        # Extraire tout le texte
                        text_content = content_div.get_text(strip=True)
                        type_parts.append(text_content)
                        quantite_ml = self.extract_quantity_from_text(text_content)

                variation_data['type_variation'] = ' '.join(type_parts) if type_parts else ''
                variation_data['quantite_ml'] = quantite_ml

                # Prix
                price_div = label.find('div', class_='mo-text-price')
                if price_div:
                    price_text = price_div.get_text(strip=True)
                    variation_data['prix'] = self.parse_price(price_text)
                    variation_data['prix_affiche'] = price_text
                    variation_data['prix_ht'] = str(self.parse_price(price_text)) if price_text else ''
                else:
                    # Chercher le prix dans d'autres endroits
                    price_elem = label.find(string=re.compile(r'[\d,]+\s*€'))
                    if price_elem:
                        price_text = price_elem.strip()
                        variation_data['prix'] = self.parse_price(price_text)
                        variation_data['prix_affiche'] = price_text
                        variation_data['prix_ht'] = str(self.parse_price(price_text)) if price_text else ''

                # Disponibilité
                disponibilite_text = label.get('data-text', '')
                if not disponibilite_text:
                    # Vérifier s'il y a des classes indiquant la disponibilité
                    content_div = label.find('div', class_='mo-custom-content')
                    if content_div and 'selected' in content_div.get('class', []):
                        # Produit sélectionné, probablement disponible
                        disponibilite_text = 'Produit disponible'

                variation_data['disponibilite'] = 'En stock' if 'indisponible' not in disponibilite_text.lower() and 'épuisée' not in disponibilite_text.lower() else 'Indisponible'

                # Date et heure
                variation_data['date_scraping'] = datetime.now().strftime('%Y-%m-%d')
                variation_data['heure_scraping'] = datetime.now().strftime('%H:%M:%S')

                # Vérifier que nous avons les données essentielles
                if variation_data.get('id_variation') and variation_data.get('prix'):
                    variations.append(variation_data)
                    self.safe_log_info(f"    Variation extraite: {variation_data.get('type_variation', '')} - {variation_data.get('prix')}€ - EAN: {variation_data.get('ean', 'Non trouvé')}")

        except Exception as e:
            self.safe_log_info(f"Erreur extraction variations: {e}")
            import traceback
            self.safe_log_info(traceback.format_exc())

        return variations

    def product_exists_by_ean(self, ean):
        """
        Vérifie si un produit existe déjà dans la table scraped_product par EAN et site ID
        C'est la méthode principale pour vérifier l'unicité
        """
        if not self.connection or not ean:
            return None

        try:
            cursor = self.connection.cursor(dictionary=True)
            query = """
                SELECT id, prix_ht, ean, name, vendor, type, variation
                FROM scraped_product
                WHERE web_site_id = %s
                AND ean = %s
                ORDER BY created_at DESC
                LIMIT 1
            """
            values = (self.web_site_id, ean)
            cursor.execute(query, values)
            result = cursor.fetchone()
            cursor.close()
            return result
        except Error as e:
            self.safe_log_info(f"Erreur lors de la vérification du produit par EAN: {e}")
            return None

    def save_scraped_product(self, product_data):
        """Sauvegarde un produit dans la table scraped_product"""
        try:
            cursor = self.connection.cursor()

            query = """
                INSERT INTO scraped_product (
                    web_site_id, vendor, image_url, name, type,
                    variation, prix_ht, currency, url, scrap_reference_id, ean
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
            """
            values = (
                self.web_site_id,
                product_data.get('vendor', ''),
                product_data.get('image_url', ''),
                product_data.get('name', ''),
                product_data.get('type', ''),
                product_data.get('variation', ''),
                product_data.get('prix_ht', ''),
                product_data.get('currency', '€'),
                product_data.get('url', ''),
                self.scrap_reference_id,
                product_data.get('ean', '')
            )

            cursor.execute(query, values)
            product_id = cursor.lastrowid
            self.connection.commit()
            cursor.close()

            self.stats['nouveaux'] += 1
            ean_info = f"EAN: {product_data.get('ean', 'Non renseigné')}"
            self.safe_log_info(
                f"Nouveau produit: {product_data.get('name', '')[:50]} - Variation: {product_data.get('variation', '')[:30]} - {product_data.get('prix_ht', '')}€ ({ean_info})")

            return product_id
        except Error as e:
            self.safe_log_info(f"Erreur insertion scraped_product: {e}")
            self.stats['erreurs'] += 1
            return None

    def update_scraped_product(self, product_data, existing_data):
        """Met à jour un produit existant dans scraped_product"""
        try:
            cursor = self.connection.cursor()

            query = """
                UPDATE scraped_product SET
                    image_url = %s,
                    prix_ht = %s,
                    url = %s,
                    scrap_reference_id = %s,
                    vendor = %s,
                    name = %s,
                    type = %s,
                    variation = %s,
                    ean = %s,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
            """
            values = (
                product_data.get('image_url', ''),
                product_data.get('prix_ht', ''),
                product_data.get('url', ''),
                self.scrap_reference_id,
                product_data.get('vendor', ''),
                product_data.get('name', ''),
                product_data.get('type', ''),
                product_data.get('variation', ''),
                product_data.get('ean', ''),
                existing_data['id']
            )

            cursor.execute(query, values)
            self.connection.commit()
            cursor.close()

            self.stats['mis_a_jour'] += 1
            self.safe_log_info(f"Mise à jour produit EAN: {product_data.get('ean', '')} - {product_data.get('name', '')[:50]}")

            return existing_data['id']
        except Error as e:
            self.safe_log_info(f"Erreur mise à jour scraped_product: {e}")
            self.stats['erreurs'] += 1
            return None

    def save_or_update_scraped_product(self, product_data):
        """
        Sauvegarde ou met à jour un produit dans scraped_product en utilisant l'EAN comme clé unique
        C'est la méthode principale qui gère l'unicité par EAN et site ID
        """
        if not product_data or not product_data.get('prix_ht'):
            return None

        ean = product_data.get('ean', '')

        # Vérifier si le produit existe déjà par EAN
        existing = self.product_exists_by_ean(ean) if ean else None

        if existing:
            # Vérifier si le prix a changé
            if existing['prix_ht'] != product_data.get('prix_ht', ''):
                # Prix a changé - mettre à jour
                self.safe_log_info(f"Prix changé pour EAN {ean}: {existing['prix_ht']}€ -> {product_data.get('prix_ht', '')}€")
                return self.update_scraped_product(product_data, existing)
            else:
                # Prix identique - ignorer
                self.stats['ignores'] += 1
                self.safe_log_info(f"Produit ignoré (EAN identique, prix inchangé): {ean} - {product_data.get('name', '')[:30]}")
                return existing['id']
        else:
            # Nouveau produit
            if ean:
                self.safe_log_info(f"Nouveau produit avec EAN: {ean}")
            else:
                self.safe_log_info(f"⚠️ Attention: Produit sans EAN - {product_data.get('name', '')[:50]}")
            return self.save_scraped_product(product_data)

    def scrape_product_details(self, product_url, id_produit_principal, main_product_data=None):
        """
        Scrape les détails complémentaires d'un produit depuis sa page dédiée
        et insère directement chaque variation dans la base
        """
        try:
            self.safe_log_info(f"Scraping détails: {product_url}")
            response = self.session.get(product_url)
            response.raise_for_status()
            soup = BeautifulSoup(response.content, 'html.parser')

            details = {}

            # Extraire l'EAN principal du produit
            ean_data = self.extract_ean_from_gtm_script(soup)
            if ean_data:
                details['ean_principal'] = ean_data.get('principal', '')
                self.safe_log_info(f"EAN principal trouvé: {details['ean_principal']}")

            # Extraire les variations de produit
            variations = self.extract_variations_from_details(soup, id_produit_principal)
            details['variations'] = variations

            # Si aucune variation n'a été trouvée, créer une variation à partir des infos principales
            if not variations and main_product_data:
                # Essayer d'extraire les infos depuis la page
                product_title = soup.find('h1', class_='mo-productdetail-infos-title')
                description_elem = soup.find('div', class_='mo-productdetail-infos-description')

                # Créer une variation par défaut avec les infos disponibles
                default_variation = {
                    'id_variation': id_produit_principal,
                    'id_produit': id_produit_principal,
                    'ean': details.get('ean_principal', ''),
                    'prix': self.parse_price(main_product_data.get('prix_ht', '')),
                    'prix_ht': main_product_data.get('prix_ht', ''),
                    'prix_affiche': main_product_data.get('current_price', ''),
                    'date_scraping': datetime.now().strftime('%Y-%m-%d'),
                    'heure_scraping': datetime.now().strftime('%H:%M:%S'),
                    'disponibilite': 'En stock'
                }

                # Essayer de déterminer le type de variation
                variation_text = []
                if product_title:
                    title_text = product_title.get_text(strip=True)
                    # Extraire la quantité du titre
                    quantite_ml = self.extract_quantity_from_text(title_text)
                    if quantite_ml:
                        default_variation['quantite_ml'] = quantite_ml
                        variation_text.append(f"{quantite_ml} ml")

                    # Ajouter d'autres infos du titre
                    variation_text.append(title_text)

                if description_elem:
                    desc_text = description_elem.get_text(strip=True)[:100]  # Limiter la longueur
                    variation_text.append(desc_text)

                default_variation['type_variation'] = ' | '.join(variation_text) if variation_text else 'Produit standard'
                variations = [default_variation]
                details['variations'] = variations

                self.safe_log_info(f"  Aucune variation spécifique trouvée, création d'une variation par défaut")

            # INSÉRER DIRECTEMENT CHAQUE VARIATION
            variations_inserted = 0
            if variations and self.connection and main_product_data:
                for variation_data in variations:
                    # Créer un objet produit pour chaque variation
                    variation_product = {
                        'vendor': main_product_data.get('vendor', ''),
                        'name': main_product_data.get('name', ''),
                        'type': main_product_data.get('type', ''),
                        'variation': variation_data.get('type_variation', ''),
                        'prix_ht': variation_data.get('prix_ht', ''),
                        'image_url': main_product_data.get('image_url', ''),
                        'url': main_product_data.get('url', ''),
                        'ean': variation_data.get('ean', '')
                    }

                    # Sauvegarder la variation directement (avec vérification d'unicité par EAN)
                    variation_id = self.save_or_update_scraped_product(variation_product)
                    if variation_id:
                        variations_inserted += 1
                        self.stats['variations_ajoutees'] += 1

                self.safe_log_info(f"  {variations_inserted} variations insérées directement")

            # Extraire la quantité depuis le titre principal
            product_title = soup.find('h1', class_='mo-productdetail-infos-title')
            if product_title:
                title_text = product_title.get_text()
                details['quantite_ml'] = self.extract_quantity_from_text(title_text)

            # Description
            description_elem = soup.find('div', class_='mo-productdetail-infos-description')
            if description_elem:
                details['description'] = description_elem.get_text(strip=True)

            return details

        except Exception as e:
            self.safe_log_info(f"Erreur scraping détails {product_url}: {e}")
            import traceback
            self.safe_log_info(traceback.format_exc())
            return {}

    def get_page_products(self, soup):
        """Récupère les produits d'une page à partir du BeautifulSoup et les insère directement"""
        try:
            products_data = []

            # Trouver tous les articles de produits
            product_articles = soup.find_all('article', class_='mo-producttile')

            for article in product_articles:
                product_data = self.extract_product_data(article)
                if product_data:
                    products_data.append(product_data)

            return products_data

        except Exception as e:
            self.safe_log_info(f"Erreur lors de l'extraction des produits: {e}")
            return []

    def extract_product_data(self, article):
        """Extrait les données d'un produit depuis l'article et les insère directement"""
        try:
            product = {}

            # ID du produit
            product['product_id'] = article.get('data-pid', '')

            # Marque (vendor)
            brand_elem = article.find('div', class_='mo-text-brand')
            product['vendor'] = brand_elem.get_text(strip=True) if brand_elem else ''

            # Nom du produit
            label_elem = article.find('div', class_='mo-text-label')
            product['name'] = label_elem.get_text(strip=True) if label_elem else ''

            # Description/type
            second_label = article.find('p', class_='mo-text-label--secondline')
            product['type'] = second_label.get_text(strip=True) if second_label else ''

            # Prix
            price_data = self.extract_price_data(article)
            product.update(price_data)

            # Prix HT pour la table scraped_product
            if product.get('current_price'):
                parsed_price = self.parse_price(product.get('current_price', ''))
                product['prix_ht'] = str(parsed_price) if parsed_price else ''

            # Image
            image_data = self.extract_image_data(article)
            product.update(image_data)

            # URL du produit
            product_url = self.extract_product_url(article)
            product['url'] = urljoin(self.base_url, product_url) if product_url else ''

            # D'abord scraper les détails pour obtenir les variations
            variations_data = []
            variation_to_use = 'Standard'  # Valeur par défaut
            product_ean = ''  # EAN par défaut

            if product['url'] and product['url'] != 'N/A':
                try:
                    details = self.scrape_product_details(product['url'], product['product_id'], product)

                    # Mettre à jour les données du produit avec les détails
                    product['quantite_ml'] = details.get('quantite_ml')
                    product['description'] = details.get('description')
                    product['ean'] = details.get('ean_principal', '')
                    product_ean = details.get('ean_principal', '')

                    # Récupérer les variations
                    variations_data = details.get('variations', [])

                    # Si on a des variations, utiliser la première comme variation principale
                    if variations_data:
                        first_variation = variations_data[0]
                        variation_to_use = first_variation.get('type_variation', 'Standard')
                        # Mettre à jour le prix avec celui de la première variation
                        if first_variation.get('prix_ht'):
                            product['prix_ht'] = first_variation.get('prix_ht')

                        self.safe_log_info(f"  Variation principale détectée: {variation_to_use}")

                    # Pause pour éviter de surcharger le serveur
                    time.sleep(0.5)
                except Exception as e:
                    self.safe_log_info(f"Erreur lors du scraping des détails: {e}")

            # Utiliser la variation réelle au lieu de "Standard"
            product['variation'] = variation_to_use

            # Assurer que nous avons l'EAN
            if not product.get('ean'):
                product['ean'] = product_ean

            # INSÉRER LE PRODUIT AVEC LA BONNE VARIATION (vérification par EAN)
            if self.connection and product.get('prix_ht'):
                produit_id = self.save_or_update_scraped_product(product)
                if produit_id:
                    self.safe_log_info(f"Produit principal inséré: {product.get('name', '')[:50]} - {variation_to_use[:30]} - EAN: {product.get('ean', 'Non renseigné')}")

            return product

        except Exception as e:
            self.safe_log_info(f"Erreur lors de l'extraction des données produit: {e}")
            import traceback
            self.safe_log_info(traceback.format_exc())
            return None

    def extract_price_data(self, article):
        """Extrait les informations de prix"""
        price_data = {
            'current_price': '',
            'old_price': '',
            'discount': False
        }

        try:
            # Prix actuel
            current_price_elem = article.find('p', class_='mo-text-current-price')
            if current_price_elem:
                price_data['current_price'] = current_price_elem.get_text(strip=True)

            # Ancien prix (si en promotion)
            old_price_elem = article.find('p', class_='mo-text-old-price')
            if old_price_elem:
                price_data['old_price'] = old_price_elem.get_text(strip=True)
                price_data['discount'] = True

        except Exception as e:
            self.safe_log_info(f"Erreur extraction prix: {e}")

        return price_data

    def extract_image_data(self, article):
        """Extrait les URLs des images"""
        image_data = {
            'image_url': '',
            'image_alt': ''
        }

        try:
            img = article.find('img')
            if img:
                src = img.get('src', '')
                if src:
                    image_data['image_url'] = urljoin(self.base_url, src)
                image_data['image_alt'] = img.get('alt', '')

        except Exception as e:
            self.safe_log_info(f"Erreur extraction image: {e}")

        return image_data

    def extract_product_url(self, article):
        """Extrait l'URL du produit"""
        try:
            link = article.find('a', href=True)
            return link.get('href') if link else ''
        except:
            return ''

    def has_voir_la_suite_button(self, soup):
        """
        Vérifie si le bouton "VOIR LA SUITE" est présent dans la page
        Retourne True si le bouton existe, False sinon
        """
        try:
            button_container = soup.find('div', class_='inf-scroll-btn-container')
            if button_container:
                button = button_container.find('button', class_='activate-infinite-scroll-btn')
                if button and 'Voir la suite' in button.get_text():
                    return True
            return False
        except Exception as e:
            self.safe_log_info(f"Erreur lors de la vérification du bouton: {e}")
            return False

    def has_voir_tous_les_produits_button(self, soup):
        """
        Vérifie si le bouton "VOIR TOUS LES PRODUITS" est présent dans la page
        Retourne l'élément du bouton s'il existe, False sinon
        """
        try:
            # Rechercher par différentes méthodes
            # Méthode 1: Par la classe et le texte
            button = soup.find('a', class_='mo-button mo-pd-button gtm-see-all-product')
            if button and 'voir tous les produits' in button.get_text().lower():
                return button

            # Méthode 2: Par le data-text
            button = soup.find('a', {'data-text': 'voir tous les produits'})
            if button:
                return button

            # Méthode 3: Par le texte uniquement
            all_links = soup.find_all('a')
            for link in all_links:
                if 'voir tous les produits' in link.get_text().lower():
                    return link

            return False
        except Exception as e:
            self.safe_log_info(f"Erreur lors de la vérification du bouton 'voir tous les produits': {e}")
            return False

    def click_voir_la_suite(self, url):
        """
        Simule le clic sur le bouton "VOIR LA SUITE" et retourne le nouveau contenu HTML
        """
        try:
            # Récupérer la page actuelle
            response = self.session.get(url)
            response.raise_for_status()
            soup = BeautifulSoup(response.content, 'html.parser')

            # Vérifier si le bouton existe
            if not self.has_voir_la_suite_button(soup):
                return None

            # Trouver le bouton
            button_container = soup.find('div', class_='inf-scroll-btn-container')
            button = button_container.find('button', class_='activate-infinite-scroll-btn')

            # Récupérer l'URL de chargement (souvent dans un attribut data-*)
            load_url = None

            # Méthode 1: Chercher dans les attributs data-*
            for attr in ['data-url', 'data-href', 'data-load-url']:
                if button.get(attr):
                    load_url = button.get(attr)
                    break

            # Méthode 2: Chercher dans les scripts associés
            if not load_url:
                # Chercher des scripts avec des patterns de chargement infini
                scripts = soup.find_all('script')
                for script in scripts:
                    if script.string and 'infinite-scroll' in script.string.lower():
                        # Extraire l'URL du pattern
                        url_match = re.search(r'url\s*:\s*[\'"]([^\'"]+)[\'"]', script.string)
                        if url_match:
                            load_url = url_match.group(1)
                            break

            # Si on a trouvé une URL, l'utiliser
            if load_url:
                full_url = urljoin(self.base_url, load_url)
                self.safe_log_info(f"Chargement de la page suivante via: {full_url}")

                # Faire la requête AJAX
                ajax_response = self.session.get(full_url)
                ajax_response.raise_for_status()

                # Retourner le contenu HTML de la réponse AJAX
                return ajax_response.text
            else:
                self.safe_log_info("Impossible de trouver l'URL de chargement pour 'Voir la suite'")
                return None

        except Exception as e:
            self.safe_log_info(f"Erreur lors du clic sur 'Voir la suite': {e}")
            return None

    def click_voir_tous_les_produits(self, button_element, current_url):
        """
        Simule le clic sur le bouton "VOIR TOUS LES PRODUITS"
        Retourne l'URL vers laquelle redirige le bouton
        """
        try:
            # Extraire l'URL du bouton
            target_url = button_element.get('href')

            if target_url:
                # Construire l'URL complète si nécessaire
                full_url = urljoin(self.base_url, target_url)
                self.safe_log_info(f"Bouton 'VOIR TOUS LES PRODUITS' trouvé - Redirection vers: {full_url}")
                return full_url
            else:
                self.safe_log_info("Le bouton 'VOIR TOUS LES PRODUITS' n'a pas d'URL associée")
                return None

        except Exception as e:
            self.safe_log_info(f"Erreur lors du clic sur 'VOIR TOUS LES PRODUITS': {e}")
            return None

    def scrape_category_with_smart_detection(self, category_url, category_name=None, max_iterations=50):
        """
        Scrape une catégorie avec détection intelligente:
        1. Vérifie la présence du bouton "VOIR TOUS LES PRODUITS"
        2. Si présent, clique dessus d'abord
        3. Ensuite, utilise le système de défilement infini avec "VOIR LA SUITE"
        4. Si aucun bouton, scrape directement les produits visibles

        Args:
            category_url: URL de la catégorie
            category_name: Nom de la catégorie (optionnel)
            max_iterations: Nombre maximum d'itérations pour le défilement infini
        """
        if category_name:
            self.safe_log_info(f"=== CATÉGORIE: {category_name} (Détection intelligente) ===")

        # Étape 1: Charger la page initiale
        try:
            response = self.session.get(category_url)
            response.raise_for_status()
            soup = BeautifulSoup(response.content, 'html.parser')
        except Exception as e:
            self.safe_log_info(f"Erreur lors du chargement de {category_url}: {e}")
            return 0

        # Étape 2: Vérifier la présence du bouton "VOIR TOUS LES PRODUITS"
        voir_tous_button = self.has_voir_tous_les_produits_button(soup)
        current_url = category_url

        if voir_tous_button:
            self.safe_log_info("🔍 Bouton 'VOIR TOUS LES PRODUITS' détecté - Clic pour voir tous les produits")
            new_url = self.click_voir_tous_les_produits(voir_tous_button, current_url)

            if new_url:
                # Naviguer vers la page avec tous les produits
                try:
                    response = self.session.get(new_url)
                    response.raise_for_status()
                    soup = BeautifulSoup(response.content, 'html.parser')
                    current_url = new_url
                    self.safe_log_info(f"✅ Redirigé vers la page complète: {new_url}")
                except Exception as e:
                    self.safe_log_info(f"Erreur lors du chargement de la page complète: {e}")
                    # Continuer avec la page originale si erreur
            else:
                self.safe_log_info("⚠️ Impossible de suivre le lien 'VOIR TOUS LES PRODUITS'")
        else:
            self.safe_log_info("📄 Aucun bouton 'VOIR TOUS LES PRODUITS' détecté - Scraping direct")

        # Étape 3: Extraire les produits de la page courante
        products_data = self.get_page_products(soup)
        total_products = len(products_data)
        self.safe_log_info(f"📦 {total_products} produits trouvés sur la page initiale")

        # Étape 4: Vérifier si on a le système de défilement infini
        if self.has_voir_la_suite_button(soup):
            self.safe_log_info("🔄 Bouton 'VOIR LA SUITE' détecté - Démarrage du défilement infini")

            # Continuer avec le défilement infini
            iteration = 1
            consecutive_empty_pages = 0
            max_empty_pages = 3

            while iteration <= max_iterations:
                self.safe_log_info(f"Iteration {iteration} - Vérification du bouton 'VOIR LA SUITE'...")

                # Vérifier si le bouton existe encore
                if not self.has_voir_la_suite_button(soup):
                    self.safe_log_info(f"Le bouton 'VOIR LA SUITE' a disparu - Fin du chargement")
                    break

                # Cliquer pour charger plus de contenu
                self.safe_log_info(f"Clic sur 'VOIR LA SUITE'...")
                new_content = self.click_voir_la_suite(current_url)

                if not new_content:
                    self.safe_log_info("Impossible de charger plus de contenu - Arrêt")
                    break

                # Créer un nouveau BeautifulSoup avec le contenu chargé
                new_soup = BeautifulSoup(new_content, 'html.parser')

                # Extraire les nouveaux produits
                new_products = self.get_page_products(new_soup)

                if new_products:
                    # Éviter les doublons basés sur l'ID produit
                    # Note: Pour éviter les doublons, on peut garder une trace des IDs déjà vus
                    # Pour simplifier, on suppose que le contenu chargé contient uniquement les nouveaux produits
                    total_products += len(new_products)
                    self.safe_log_info(f"✅ {len(new_products)} nouveaux produits chargés (Total: {total_products})")
                    consecutive_empty_pages = 0
                else:
                    consecutive_empty_pages += 1
                    self.safe_log_info(f"⚠️ Aucun nouveau produit chargé (pages vides consécutives: {consecutive_empty_pages})")

                    if consecutive_empty_pages >= max_empty_pages:
                        self.safe_log_info(f"Arrêt: {max_empty_pages} chargements vides consécutifs")
                        break

                # Mettre à jour soup pour la prochaine itération
                soup = new_soup

                # Passer à l'itération suivante
                iteration += 1

                # Pause pour être gentil avec le serveur
                time.sleep(2)
        else:
            self.safe_log_info("📄 Pas de bouton 'VOIR LA SUITE' - Scraping terminé")

        # Résumé de la catégorie
        self.safe_log_info(f"=== Catégorie '{category_name}' terminée: {total_products} produits au total ===")

        return total_products

    def scrape_multiple_categories_smart(self, categories, max_iterations_per_category=50):
        """
        Scrape plusieurs catégories avec détection intelligente des boutons

        Args:
            categories: Liste des catégories à scraper
            max_iterations_per_category: Nombre maximum d'itérations par catégorie
        """
        results = {
            'categories': [],
            'total_products': 0,
            'total_categories': len(categories),
            'successful_categories': 0,
            'failed_categories': 0
        }

        start_time = time.time()

        self.safe_log_info("=== DEBUT DU SCRAPING MULTI-CATEGORIES AVEC DETECTION INTELLIGENTE ===")
        self.safe_log_info(f"Nombre de catégories à scraper: {len(categories)}")

        for index, category in enumerate(categories, 1):
            category_name = category.get('name', 'Sans nom')
            category_url = category.get('url')

            self.safe_log_info(f"\n{'='*60}")
            self.safe_log_info(f"Progression globale: {index}/{len(categories)} catégories")
            self.safe_log_info(f"{'='*60}")

            try:
                # Scraper la catégorie avec détection intelligente
                products_count = self.scrape_category_with_smart_detection(
                    category_url=category_url,
                    category_name=category_name,
                    max_iterations=max_iterations_per_category
                )

                # Enregistrer les résultats
                category_result = {
                    'name': category_name,
                    'url': category_url,
                    'products_count': products_count,
                    'status': 'success'
                }
                results['categories'].append(category_result)
                results['total_products'] += products_count
                results['successful_categories'] += 1

                self.safe_log_info(f"✅ Catégorie '{category_name}' terminée avec succès ({products_count} produits)")

            except Exception as e:
                self.safe_log_info(f"❌ Erreur lors du scraping de '{category_name}': {e}")
                import traceback
                self.safe_log_info(traceback.format_exc())
                category_result = {
                    'name': category_name,
                    'url': category_url,
                    'products_count': 0,
                    'status': 'failed',
                    'error': str(e)
                }
                results['categories'].append(category_result)
                results['failed_categories'] += 1

            # Pause entre les catégories
            if index < len(categories):
                wait_time = 3
                self.safe_log_info(f"⏳ Pause de {wait_time}s avant la prochaine catégorie...")
                time.sleep(wait_time)

        # Résumé final
        elapsed_time = time.time() - start_time
        self.print_final_summary(results, elapsed_time)

        # Mettre à jour la référence de scraping
        self.update_scrap_reference_finished()

        return results

    def validate_ean_uniqueness(self):
        """
        Vérifie l'unicité des EANs dans la base de données pour le site actuel
        """
        if not self.connection:
            return

        try:
            cursor = self.connection.cursor(dictionary=True)

            # Vérifier les doublons d'EAN
            query = """
                SELECT ean, COUNT(*) as count, GROUP_CONCAT(id) as ids,
                       GROUP_CONCAT(name) as names
                FROM scraped_product
                WHERE web_site_id = %s
                AND ean IS NOT NULL
                AND ean != ''
                GROUP BY ean
                HAVING COUNT(*) > 1
            """
            cursor.execute(query, (self.web_site_id,))
            duplicates = cursor.fetchall()

            if duplicates:
                self.safe_log_info("=== ⚠️ ATTENTION: EANs DUPLIQUÉS TROUVÉS ===")
                for dup in duplicates:
                    self.safe_log_info(f"EAN {dup['ean']} apparaît {dup['count']} fois")
                    self.safe_log_info(f"  IDs: {dup['ids']}")
                    self.safe_log_info(f"  Noms: {dup['names'][:100]}")
            else:
                self.safe_log_info("✓ Aucun EAN dupliqué trouvé - L'unicité par EAN est respectée")

            # Vérifier les produits sans EAN
            query = """
                SELECT COUNT(*) as count
                FROM scraped_product
                WHERE web_site_id = %s
                AND (ean IS NULL OR ean = '')
            """
            cursor.execute(query, (self.web_site_id,))
            result = cursor.fetchone()
            if result and result['count'] > 0:
                self.safe_log_info(f"⚠️ {result['count']} produits sans EAN dans la base (ne peuvent pas être vérifiés pour l'unicité)")

            # Statistiques globales
            query = """
                SELECT
                    COUNT(*) as total_produits,
                    COUNT(DISTINCT ean) as ean_uniques,
                    COUNT(CASE WHEN ean IS NOT NULL AND ean != '' THEN 1 END) as produits_avec_ean
                FROM scraped_product
                WHERE web_site_id = %s
            """
            cursor.execute(query, (self.web_site_id,))
            stats = cursor.fetchone()
            if stats:
                self.safe_log_info("=== STATISTIQUES D'UNICITÉ ===")
                self.safe_log_info(f"Total produits: {stats['total_produits']}")
                self.safe_log_info(f"Produits avec EAN: {stats['produits_avec_ean']}")
                self.safe_log_info(f"EANs uniques: {stats['ean_uniques']}")

            cursor.close()

        except Error as e:
            self.safe_log_info(f"Erreur lors de la validation des EANs: {e}")

    def print_final_summary(self, results, elapsed_time):
        """Affiche un résumé détaillé du scraping multi-catégories"""
        self.safe_log_info("\n" + "="*60)
        self.safe_log_info("=== SCRAPING TERMINE ===")
        self.safe_log_info(f"⏱️  Temps total: {elapsed_time:.2f} secondes ({elapsed_time / 60:.2f} minutes)")
        self.safe_log_info(f"📊 Catégories traitées: {results['total_categories']}")
        self.safe_log_info(f"   ✅ Succès: {results['successful_categories']}")
        self.safe_log_info(f"   ❌ Échecs: {results['failed_categories']}")
        self.safe_log_info(f"📦 Total produits scrapés: {results['total_products']}")

        # Afficher les statistiques détaillées
        self.safe_log_info("\n=== STATISTIQUES DETAILLEES ===")
        self.safe_log_info(f"🆕 Nouveaux produits: {self.stats['nouveaux']}")
        self.safe_log_info(f"🔄 Produits mis à jour: {self.stats['mis_a_jour']}")
        self.safe_log_info(f"⏭️  Produits ignorés (prix inchangé): {self.stats['ignores']}")
        self.safe_log_info(f"🔄 Variations ajoutées: {self.stats['variations_ajoutees']}")
        self.safe_log_info(f"❌ Erreurs: {self.stats['erreurs']}")

        # Valider l'unicité des EANs
        self.validate_ean_uniqueness()

    def test_variations_extraction(self, test_url=None):
        """Teste l'extraction des variations sur un produit spécifique"""
        if not test_url:
            test_url = "https://www.my-origines.com/fr/terre-d-hermes-47118X01.html"

        # Créer un ID produit fictif pour le test
        id_produit_test = "test_47118X01"

        # Créer des données produit fictives pour le test
        test_product_data = {
            'vendor': 'Hermès',
            'name': 'Terre d\'Hermès',
            'type': 'Eau de Toilette',
            'image_url': '',
            'url': test_url,
            'prix_ht': '100.00',
            'current_price': '100,00 €'
        }

        details = self.scrape_product_details(test_url, id_produit_test, test_product_data)
        variations = details.get('variations', [])
        self.safe_log_info(f"Test extraction variations - URL: {test_url}")
        self.safe_log_info(f"EAN principal: {details.get('ean_principal', 'Non trouvé')}")
        self.safe_log_info(f"Nombre de variations trouvées: {len(variations)}")
        for i, variation in enumerate(variations, 1):
            self.safe_log_info(
                f"Variation {i}: {variation.get('type_variation', '')} - "
                f"{variation.get('prix')}€ - {variation.get('quantite_ml')}ml - "
                f"EAN: {variation.get('ean', 'Non trouvé')}")
        return details

    def close_connection(self):
        """Ferme la connexion à la base de données"""
        if self.connection and self.connection.is_connected():
            self.connection.close()
            self.safe_log_info("Connexion MySQL fermée")


# Exemple d'utilisation
if __name__ == "__main__":
    # Configuration de la base de données
    db_config = {
        'host': 'localhost',
        'user': 'hary',
        'password': 'hary@4Xg!9#Tz&Pq7',
        'database': 'benchmark_cosma'
    }

    # Initialiser le scraper avec connexion MySQL
    scraper = MyOriginesScraper(db_config=db_config)

    try:
        # Test d'extraction des variations avec EAN
        scraper.safe_log_info("=== TEST EXTRACTION DES VARIATIONS AVEC EAN ===")
        test_result = scraper.test_variations_extraction("https://www.my-origines.com/fr/terre-d-hermes-47118X01.html")

        # Catégories à scraper avec le nouveau système intelligent
        categories = [
            {
                "nom": "ABERCROMBIE & FITCH",
                "url": "https://www.my-origines.com/fr/marques/abercrombie-fitch"
            },
            {
                "nom": "ABIB",
                "url": "https://www.my-origines.com/fr/marques/abib"
            },
            {
                "nom": "ACQUA DI PARMA",
                "url": "https://www.my-origines.com/fr/marques/acqua-di-parma"
            },
            {
                "nom": "A-DERMA",
                "url": "https://www.my-origines.com/fr/marques/a-derma"
            },
            {
                "nom": "AESOP",
                "url": "https://www.my-origines.com/fr/marques/aesop"
            },
            {
                "nom": "AIR-VAL",
                "url": "https://www.my-origines.com/fr/marques/air-val"
            },
            {
                "nom": "ALAENA",
                "url": "https://www.my-origines.com/fr/marques/alaena"
            },
            {
                "nom": "ALESSANDRO",
                "url": "https://www.my-origines.com/fr/marques/alessandro"
            },
            {
                "nom": "ALGOLOGIE",
                "url": "https://www.my-origines.com/fr/marques/algologie"
            },
            {
                "nom": "ALL TIGERS",
                "url": "https://www.my-origines.com/fr/marques/all-tigers"
            },
            {
                "nom": "ALPHANOVA",
                "url": "https://www.my-origines.com/fr/marques/alphanova"
            },
            {
                "nom": "ALYSSA ASHLEY",
                "url": "https://www.my-origines.com/fr/marques/alyssa-ashley"
            },
            {
                "nom": "AMERICAN CREW",
                "url": "https://www.my-origines.com/fr/marques/american-crew"
            },
            {
                "nom": "ANTIPODES",
                "url": "https://www.my-origines.com/fr/marques/antipodes"
            },
            {
                "nom": "ANTONIO PUIG",
                "url": "https://www.my-origines.com/fr/marques/antonio-puig"
            },
            {
                "nom": "ANUA",
                "url": "https://www.my-origines.com/fr/marques/anua"
            },
            {
                "nom": "APPLE BEAUTY",
                "url": "https://www.my-origines.com/fr/marques/apple-beauty"
            },
            {
                "nom": "ARAMIS",
                "url": "https://www.my-origines.com/fr/marques/aramis"
            },
            {
                "nom": "ARDELL",
                "url": "https://www.my-origines.com/fr/marques/ardell"
            },
            {
                "nom": "ARIANA GRANDE",
                "url": "https://www.my-origines.com/fr/marques/ariana-grande"
            },
            {
                "nom": "ARMANI",
                "url": "https://www.my-origines.com/fr/marques/armani"
            },
            {
                "nom": "ATELIER COLOGNE",
                "url": "https://www.my-origines.com/fr/marques/atelier-cologne"
            },
            {
                "nom": "ATELIER MATERI",
                "url": "https://www.my-origines.com/fr/marques/atelier-materi"
            },
            {
                "nom": "ATELIER VERSACE",
                "url": "https://www.my-origines.com/fr/marques/atelier-versace"
            },
            {
                "nom": "ATKINSONS",
                "url": "https://www.my-origines.com/fr/marques/atkinsons"
            },
            {
                "nom": "AUGUSTINUS BADER",
                "url": "https://www.my-origines.com/fr/marques/augustinus-bader"
            },
            {
                "nom": "AVEDA",
                "url": "https://www.my-origines.com/fr/marques/aveda"
            },
            {
                "nom": "AVÈNE",
                "url": "https://www.my-origines.com/fr/marques/avene"
            },
            {
                "nom": "AVRIL",
                "url": "https://www.my-origines.com/fr/marques/avril"
            },
            {
                "nom": "AZZARO",
                "url": "https://www.my-origines.com/fr/marques/azzaro"
            },
            {
                "nom": "BAÏJA",
                "url": "https://www.my-origines.com/fr/marques/baija"
            },
            {
                "nom": "BALDESSARINI",
                "url": "https://www.my-origines.com/fr/marques/baldessarini"
            },
            {
                "nom": "BAOBAB COLLECTION",
                "url": "https://www.my-origines.com/fr/marques/baobab-collection"
            },
            {
                "nom": "BAREMINERALS",
                "url": "https://www.my-origines.com/fr/marques/bareminerals"
            },
            {
                "nom": "BATISTE",
                "url": "https://www.my-origines.com/fr/marques/batiste"
            },
            {
                "nom": "BEAUTY OF JOSEON",
                "url": "https://www.my-origines.com/fr/marques/beauty-of-joseon"
            },
            {
                "nom": "BECKHAM",
                "url": "https://www.my-origines.com/fr/marques/beckham"
            },
            {
                "nom": "BELLEFONTAINE",
                "url": "https://www.my-origines.com/fr/marques/bellefontaine"
            },
            {
                "nom": "BENTLEY",
                "url": "https://www.my-origines.com/fr/marques/bentley"
            },
            {
                "nom": "BERDOUES",
                "url": "https://www.my-origines.com/fr/marques/berdoues"
            },
            {
                "nom": "BIAGIOTTI",
                "url": "https://www.my-origines.com/fr/marques/biagiotti"
            },
            {
                "nom": "BIODANCE",
                "url": "https://www.my-origines.com/fr/marques/biodance"
            },
            {
                "nom": "BIODERMA",
                "url": "https://www.my-origines.com/fr/marques/bioderma"
            },
            {
                "nom": "BI-OIL",
                "url": "https://www.my-origines.com/fr/marques/bi-oil"
            },
            {
                "nom": "BIOLAGE",
                "url": "https://www.my-origines.com/fr/marques/biolage"
            },
            {
                "nom": "BIOTHERM",
                "url": "https://www.my-origines.com/fr/marques/biotherm"
            },
            {
                "nom": "BOBBI BROWN",
                "url": "https://www.my-origines.com/fr/marques/bobbi-brown"
            },
            {
                "nom": "BODY GLORY",
                "url": "https://www.my-origines.com/fr/marques/body-glory"
            },
            {
                "nom": "BOGART",
                "url": "https://www.my-origines.com/fr/marques/bogart"
            },
            {
                "nom": "BONDI WASH",
                "url": "https://www.my-origines.com/fr/marques/bondi-wash"
            },
            {
                "nom": "BONNE TÊTE",
                "url": "https://www.my-origines.com/fr/marques/bonne-tete"
            },
            {
                "nom": "BONPOINT",
                "url": "https://www.my-origines.com/fr/marques/bonpoint"
            },
            {
                "nom": "BORSALINO",
                "url": "https://www.my-origines.com/fr/marques/borsalino"
            },
            {
                "nom": "BOTTEGA VENETA",
                "url": "https://www.my-origines.com/fr/marques/bottega-veneta"
            },
            {
                "nom": "BOUCHERON",
                "url": "https://www.my-origines.com/fr/marques/boucheron"
            },
            {
                "nom": "BOURJOIS",
                "url": "https://www.my-origines.com/fr/marques/bourjois"
            },
            {
                "nom": "BRÛMÉE",
                "url": "https://www.my-origines.com/fr/marques/brumee"
            },
            {
                "nom": "BRUME ORPIN",
                "url": "https://www.my-origines.com/fr/marques/brume-orpin"
            },
            {
                "nom": "BRUNELLO CUCINELLI",
                "url": "https://www.my-origines.com/fr/marques/brunello-cucinelli"
            },
            {
                "nom": "BUMBLE AND BUMBLE",
                "url": "https://www.my-origines.com/fr/marques/bumble-and-bumble"
            },
            {
                "nom": "BURBERRY",
                "url": "https://www.my-origines.com/fr/marques/burberry"
            },
            {
                "nom": "BVLGARI",
                "url": "https://www.my-origines.com/fr/marques/bvlgari"
            },
            {
                "nom": "BYREDO",
                "url": "https://www.my-origines.com/fr/marques/byredo"
            },
            {
                "nom": "BY TERRY",
                "url": "https://www.my-origines.com/fr/marques/by-terry"
            },
            {
                "nom": "CACHAREL",
                "url": "https://www.my-origines.com/fr/marques/cacharel"
            },
            {
                "nom": "CALVIN KLEIN",
                "url": "https://www.my-origines.com/fr/marques/calvin-klein"
            },
            {
                "nom": "CAROLINA HERRERA",
                "url": "https://www.my-origines.com/fr/marques/carolina-herrera"
            },
            {
                "nom": "CARON",
                "url": "https://www.my-origines.com/fr/marques/caron"
            },
            {
                "nom": "CARTIER",
                "url": "https://www.my-origines.com/fr/marques/cartier"
            },
            {
                "nom": "CARVEN",
                "url": "https://www.my-origines.com/fr/marques/carven"
            },
            {
                "nom": "CASAMORATI",
                "url": "https://www.my-origines.com/fr/marques/casamorati"
            },
            {
                "nom": "CATRICE",
                "url": "https://www.my-origines.com/fr/marques/catrice"
            },
            {
                "nom": "CATTIER",
                "url": "https://www.my-origines.com/fr/marques/cattier"
            },
            {
                "nom": "CAUDALIE",
                "url": "https://www.my-origines.com/fr/marques/caudalie"
            },
            {
                "nom": "CAVAILLÈS",
                "url": "https://www.my-origines.com/fr/marques/cavailles"
            },
            {
                "nom": "CERAVE",
                "url": "https://www.my-origines.com/fr/marques/cerave"
            },
            {
                "nom": "CERRUTI 1881",
                "url": "https://www.my-origines.com/fr/marques/cerruti-1881"
            },
            {
                "nom": "CHANTAL THOMASS",
                "url": "https://www.my-origines.com/fr/marques/chantal-thomass"
            },
            {
                "nom": "CHEVIGNON",
                "url": "https://www.my-origines.com/fr/marques/chevignon"
            },
            {
                "nom": "CHLOÉ",
                "url": "https://www.my-origines.com/fr/marques/chloe"
            },
            {
                "nom": "CHOPARD",
                "url": "https://www.my-origines.com/fr/marques/chopard"
            },
            {
                "nom": "CHRISTOPHE ROBIN",
                "url": "https://www.my-origines.com/fr/marques/christophe-robin"
            },
            {
                "nom": "CICABIAFINE",
                "url": "https://www.my-origines.com/fr/marques/cicabiafine"
            },
            {
                "nom": "CINQ MONDES",
                "url": "https://www.my-origines.com/fr/marques/cinq-mondes"
            },
            {
                "nom": "CLARINS",
                "url": "https://www.my-origines.com/fr/marques/clarins"
            },
            {
                "nom": "CLINIQUE",
                "url": "https://www.my-origines.com/fr/marques/clinique"
            },
            {
                "nom": "CND",
                "url": "https://www.my-origines.com/fr/marques/cnd"
            },
            {
                "nom": "COACH",
                "url": "https://www.my-origines.com/fr/marques/coach"
            },
            {
                "nom": "COLLISTAR",
                "url": "https://www.my-origines.com/fr/marques/collistar"
            },
            {
                "nom": "COLOMBANI",
                "url": "https://www.my-origines.com/fr/marques/colombani"
            },
            {
                "nom": "COLOR WOW",
                "url": "https://www.my-origines.com/fr/marques/color-wow"
            },
            {
                "nom": "COMPTOIR SUD PACIFIQUE",
                "url": "https://www.my-origines.com/fr/marques/comptoir-sud-pacifique"
            },
            {
                "nom": "CONCEPT V DESIGN",
                "url": "https://www.my-origines.com/fr/marques/concept-v-design"
            },
            {
                "nom": "COOLA",
                "url": "https://www.my-origines.com/fr/marques/coola"
            },
            {
                "nom": "CORSICAESSENCES",
                "url": "https://www.my-origines.com/fr/marques/corsicaessences"
            },
            {
                "nom": "COUP DE COEUR",
                "url": "https://www.my-origines.com/fr/marques/coup-de-coeur"
            },
            {
                "nom": "COURRÈGES",
                "url": "https://www.my-origines.com/fr/marques/courreges"
            },
            {
                "nom": "CREED",
                "url": "https://www.my-origines.com/fr/marques/creed"
            },
            {
                "nom": "CURÉL",
                "url": "https://www.my-origines.com/fr/marques/curel"
            },
            {
                "nom": "DANA",
                "url": "https://www.my-origines.com/fr/marques/dana"
            },
            {
                "nom": "DARPHIN",
                "url": "https://www.my-origines.com/fr/marques/darphin"
            },
            {
                "nom": "DAVIDOFF",
                "url": "https://www.my-origines.com/fr/marques/davidoff"
            },
            {
                "nom": "DAVINES",
                "url": "https://www.my-origines.com/fr/marques/davines"
            },
            {
                "nom": "DAY+",
                "url": "https://www.my-origines.com/fr/marques/day%2B"
            },
            {
                "nom": "DECLÉOR",
                "url": "https://www.my-origines.com/fr/marques/decleor"
            },
            {
                "nom": "DERMALOGICA",
                "url": "https://www.my-origines.com/fr/marques/dermalogica"
            },
            {
                "nom": "DESSANGE",
                "url": "https://www.my-origines.com/fr/marques/dessange"
            },
            {
                "nom": "DHC",
                "url": "https://www.my-origines.com/fr/marques/dhc"
            },
            {
                "nom": "DIESEL",
                "url": "https://www.my-origines.com/fr/marques/diesel"
            },
            {
                "nom": "DIOR",
                "url": "https://www.my-origines.com/fr/marques/dior"
            },
            {
                "nom": "DISNEY",
                "url": "https://www.my-origines.com/fr/marques/disney"
            },
            {
                "nom": "DKNY",
                "url": "https://www.my-origines.com/fr/marques/dkny"
            },
            {
                "nom": "D-LAB NUTRICOSMETICS",
                "url": "https://www.my-origines.com/fr/marques/d-lab-nutricosmetics"
            },
            {
                "nom": "DOCTEUR RENAUD",
                "url": "https://www.my-origines.com/fr/marques/docteur-renaud"
            },
            {
                "nom": "DOLCE & GABBANA",
                "url": "https://www.my-origines.com/fr/marques/dolce-gabbana"
            },
            {
                "nom": "DORÉ",
                "url": "https://www.my-origines.com/fr/marques/dore"
            },
            {
                "nom": "DR. BARBARA STURM",
                "url": "https://www.my-origines.com/fr/marques/dr.-barbara-sturm"
            },
            {
                "nom": "DR.HAUSCHKA",
                "url": "https://www.my-origines.com/fr/marques/dr-hauschka"
            },
            {
                "nom": "DR.JART+",
                "url": "https://www.my-origines.com/fr/marques/dr.jart%2B"
            },
            {
                "nom": "DR BRONNERS",
                "url": "https://www.my-origines.com/fr/marques/dr-bronners"
            },
            {
                "nom": "DSQUARED²",
                "url": "https://www.my-origines.com/fr/marques/dsquared%C2%B2"
            },
            {
                "nom": "DUCRAY",
                "url": "https://www.my-origines.com/fr/marques/ducray"
            },
            {
                "nom": "DUNHILL",
                "url": "https://www.my-origines.com/fr/marques/dunhill"
            },
            {
                "nom": "E .COUDRAY",
                "url": "https://www.my-origines.com/fr/marques/e-.coudray"
            },
            {
                "nom": "E. TAYLOR",
                "url": "https://www.my-origines.com/fr/marques/e.-taylor"
            },
            {
                "nom": "EAUDECOUVENT",
                "url": "https://www.my-origines.com/fr/marques/eaudecouvent"
            },
            {
                "nom": "EAU THERMALE JONZAC",
                "url": "https://www.my-origines.com/fr/marques/eau-thermale-jonzac"
            },
            {
                "nom": "EGYPTIAN MAGIC",
                "url": "https://www.my-origines.com/fr/marques/egyptian-magic"
            },
            {
                "nom": "ELANCYL",
                "url": "https://www.my-origines.com/fr/marques/elancyl"
            },
            {
                "nom": "ELIE SAAB",
                "url": "https://www.my-origines.com/fr/marques/elie-saab"
            },
            {
                "nom": "ELIZABETH ARDEN",
                "url": "https://www.my-origines.com/fr/marques/elizabeth-arden"
            },
            {
                "nom": "EMANUEL UNGARO",
                "url": "https://www.my-origines.com/fr/marques/emanuel-ungaro"
            },
            {
                "nom": "EMILY IN PARIS",
                "url": "https://www.my-origines.com/fr/marques/emily-in-paris"
            },
            {
                "nom": "ESCADA",
                "url": "https://www.my-origines.com/fr/marques/escada"
            },
            {
                "nom": "ESSENCE",
                "url": "https://www.my-origines.com/fr/marques/essence"
            },
            {
                "nom": "ESSIE",
                "url": "https://www.my-origines.com/fr/marques/essie"
            },
            {
                "nom": "ESTÉE LAUDER",
                "url": "https://www.my-origines.com/fr/marques/estee-lauder"
            },
            {
                "nom": "ETAT LIBRE D'ORANGE",
                "url": "https://www.my-origines.com/fr/marques/etat-libre-dorange"
            },
            {
                "nom": "ETRO",
                "url": "https://www.my-origines.com/fr/marques/etro"
            },
            {
                "nom": "EUCERIN",
                "url": "https://www.my-origines.com/fr/marques/eucerin"
            },
            {
                "nom": "EVERIE",
                "url": "https://www.my-origines.com/fr/marques/everie"
            },
            {
                "nom": "FCUK",
                "url": "https://www.my-origines.com/fr/marques/fcuk"
            },
            {
                "nom": "FERRAGAMO",
                "url": "https://www.my-origines.com/fr/marques/ferragamo"
            },
            {
                "nom": "FERRARI",
                "url": "https://www.my-origines.com/fr/marques/ferrari"
            },
            {
                "nom": "FILA",
                "url": "https://www.my-origines.com/fr/marques/fila"
            },
            {
                "nom": "FILORGA",
                "url": "https://www.my-origines.com/fr/marques/filorga"
            },
            {
                "nom": "FORÉO",
                "url": "https://www.my-origines.com/fr/marques/foreo"
            },
            {
                "nom": "FRAPIN",
                "url": "https://www.my-origines.com/fr/marques/frapin"
            },
            {
                "nom": "FREDERIC MALLE",
                "url": "https://www.my-origines.com/fr/marques/frederic-malle"
            },
            {
                "nom": "GARANCIA",
                "url": "https://www.my-origines.com/fr/marques/garancia"
            },
            {
                "nom": "GARNIER",
                "url": "https://www.my-origines.com/fr/marques/garnier"
            },
            {
                "nom": "GEOFFREY BEENE",
                "url": "https://www.my-origines.com/fr/marques/geoffrey-beene"
            },
            {
                "nom": "GEORGES RECH",
                "url": "https://www.my-origines.com/fr/marques/georges-rech"
            },
            {
                "nom": "GHD",
                "url": "https://www.my-origines.com/fr/marques/ghd"
            },
            {
                "nom": "GIORGIO BEVERLY HILLS",
                "url": "https://www.my-origines.com/fr/marques/giorgio-beverly-hills"
            },
            {
                "nom": "GIVENCHY",
                "url": "https://www.my-origines.com/fr/marques/givenchy"
            },
            {
                "nom": "GOLDFIELD & BANKS",
                "url": "https://www.my-origines.com/fr/marques/goldfield-banks"
            },
            {
                "nom": "GOUTAL PARIS",
                "url": "https://www.my-origines.com/fr/marques/goutal-paris"
            },
            {
                "nom": "GRES",
                "url": "https://www.my-origines.com/fr/marques/gres"
            },
            {
                "nom": "GROA",
                "url": "https://www.my-origines.com/fr/marques/groa"
            },
            {
                "nom": "GROWN ALCHEMIST",
                "url": "https://www.my-origines.com/fr/marques/grown-alchemist"
            },
            {
                "nom": "GUCCI",
                "url": "https://www.my-origines.com/fr/marques/gucci"
            },
            {
                "nom": "GUERLAIN",
                "url": "https://www.my-origines.com/fr/marques/guerlain"
            },
            {
                "nom": "GUESS",
                "url": "https://www.my-origines.com/fr/marques/guess"
            },
            {
                "nom": "GUY LAROCHE",
                "url": "https://www.my-origines.com/fr/marques/guy-laroche"
            },
            {
                "nom": "HAIR RITUEL BY SISLEY",
                "url": "https://www.my-origines.com/fr/marques/hair-rituel-by-sisley"
            },
            {
                "nom": "HANAE MORI",
                "url": "https://www.my-origines.com/fr/marques/hanae-mori"
            },
            {
                "nom": "HARRY POTTER",
                "url": "https://www.my-origines.com/fr/marques/harry-potter"
            },
            {
                "nom": "HAWAIIAN TROPIC",
                "url": "https://www.my-origines.com/fr/marques/hawaiian-tropic"
            },
            {
                "nom": "HEI POA",
                "url": "https://www.my-origines.com/fr/marques/hei-poa"
            },
            {
                "nom": "HELENA RUBINSTEIN",
                "url": "https://www.my-origines.com/fr/marques/helena-rubinstein"
            },
            {
                "nom": "HERMÈS",
                "url": "https://www.my-origines.com/fr/marques/hermes"
            },
            {
                "nom": "HERO",
                "url": "https://www.my-origines.com/fr/marques/hero"
            },
            {
                "nom": "HERÔME",
                "url": "https://www.my-origines.com/fr/marques/herome"
            },
            {
                "nom": "HOLLISTER",
                "url": "https://www.my-origines.com/fr/marques/hollister"
            },
            {
                "nom": "HOSANE",
                "url": "https://www.my-origines.com/fr/marques/hosane"
            },
            {
                "nom": "HUGO BOSS",
                "url": "https://www.my-origines.com/fr/marques/hugo-boss"
            },
            {
                "nom": "HURRAW",
                "url": "https://www.my-origines.com/fr/marques/hurraw"
            },
            {
                "nom": "HYGÉE",
                "url": "https://www.my-origines.com/fr/marques/hygee"
            },
            {
                "nom": "IKKS",
                "url": "https://www.my-origines.com/fr/marques/ikks"
            },
            {
                "nom": "IMIZA",
                "url": "https://www.my-origines.com/fr/marques/imiza"
            },
            {
                "nom": "IMMORTALE CORSICA",
                "url": "https://www.my-origines.com/fr/marques/immortale-corsica"
            },
            {
                "nom": "INNOVATOUCH",
                "url": "https://www.my-origines.com/fr/marques/innovatouch"
            },
            {
                "nom": "INSTITUT ESTHEDERM",
                "url": "https://www.my-origines.com/fr/marques/institut-esthederm"
            },
            {
                "nom": "INUWET",
                "url": "https://www.my-origines.com/fr/marques/inuwet"
            },
            {
                "nom": "INVISIBOBBLE",
                "url": "https://www.my-origines.com/fr/marques/invisibobble"
            },
            {
                "nom": "IOMA",
                "url": "https://www.my-origines.com/fr/marques/ioma"
            },
            {
                "nom": "ISDIN",
                "url": "https://www.my-origines.com/fr/marques/isdin"
            },
            {
                "nom": "ISSEY MIYAKE",
                "url": "https://www.my-origines.com/fr/marques/issey-miyake"
            },
            {
                "nom": "IT COSMETICS",
                "url": "https://www.my-origines.com/fr/marques/it-cosmetics"
            },
            {
                "nom": "J.C BROSSEAU",
                "url": "https://www.my-origines.com/fr/marques/j.c-brosseau"
            },
            {
                "nom": "JACADI",
                "url": "https://www.my-origines.com/fr/marques/jacadi"
            },
            {
                "nom": "JACOMO",
                "url": "https://www.my-origines.com/fr/marques/jacomo"
            },
            {
                "nom": "JACQUES FATH",
                "url": "https://www.my-origines.com/fr/marques/jacques-fath"
            },
            {
                "nom": "JAGUAR",
                "url": "https://www.my-origines.com/fr/marques/jaguar"
            },
            {
                "nom": "JEAN COUTURIER",
                "url": "https://www.my-origines.com/fr/marques/jean-couturier"
            },
            {
                "nom": "JEAN D'AVEZE",
                "url": "https://www.my-origines.com/fr/marques/jean-daveze"
            },
            {
                "nom": "JEANNE ARTHES",
                "url": "https://www.my-origines.com/fr/marques/jeanne-arthes"
            },
            {
                "nom": "JEANNE PIAUBERT",
                "url": "https://www.my-origines.com/fr/marques/jeanne-piaubert"
            },
            {
                "nom": "JEAN PATOU",
                "url": "https://www.my-origines.com/fr/marques/jean-patou"
            },
            {
                "nom": "JEAN PAUL GAULTIER",
                "url": "https://www.my-origines.com/fr/marques/jean-paul-gaultier"
            },
            {
                "nom": "JENNIFER LOPEZ",
                "url": "https://www.my-origines.com/fr/marques/jennifer-lopez"
            },
            {
                "nom": "JIL SANDER",
                "url": "https://www.my-origines.com/fr/marques/jil-sander"
            },
            {
                "nom": "JOD",
                "url": "https://www.my-origines.com/fr/marques/jod"
            },
            {
                "nom": "JOHN MASTERS ORGANICS",
                "url": "https://www.my-origines.com/fr/marques/john-masters-organics"
            },
            {
                "nom": "JOHN VARVATOS",
                "url": "https://www.my-origines.com/fr/marques/john-varvatos"
            },
            {
                "nom": "JOICO",
                "url": "https://www.my-origines.com/fr/marques/joico"
            },
            {
                "nom": "JOLEN",
                "url": "https://www.my-origines.com/fr/marques/jolen"
            },
            {
                "nom": "JO MALONE LONDON",
                "url": "https://www.my-origines.com/fr/marques/jo-malone-london"
            },
            {
                "nom": "JOOP",
                "url": "https://www.my-origines.com/fr/marques/joop"
            },
            {
                "nom": "JOVAN",
                "url": "https://www.my-origines.com/fr/marques/jovan"
            },
            {
                "nom": "JOWAÉ",
                "url": "https://www.my-origines.com/fr/marques/jowae"
            },
            {
                "nom": "JUICY COUTURE",
                "url": "https://www.my-origines.com/fr/marques/juicy-couture"
            },
            {
                "nom": "JULIETTE HAS A GUN",
                "url": "https://www.my-origines.com/fr/marques/juliette-has-a-gun"
            },
            {
                "nom": "KALOO",
                "url": "https://www.my-origines.com/fr/marques/kaloo"
            },
            {
                "nom": "KATE SPADE",
                "url": "https://www.my-origines.com/fr/marques/kate-spade"
            },
            {
                "nom": "KATY PERRY",
                "url": "https://www.my-origines.com/fr/marques/katy-perry"
            },
            {
                "nom": "KEA",
                "url": "https://www.my-origines.com/fr/marques/kea"
            },
            {
                "nom": "KENZO",
                "url": "https://www.my-origines.com/fr/marques/kenzo"
            },
            {
                "nom": "KÉRASTASE",
                "url": "https://www.my-origines.com/fr/marques/kerastase"
            },
            {
                "nom": "KEVIN MURPHY",
                "url": "https://www.my-origines.com/fr/marques/kevin-murphy"
            },
            {
                "nom": "KID'S",
                "url": "https://www.my-origines.com/fr/marques/kids"
            },
            {
                "nom": "KIEHL'S",
                "url": "https://www.my-origines.com/fr/marques/kiehls"
            },
            {
                "nom": "KILIAN PARIS",
                "url": "https://www.my-origines.com/fr/marques/kilian-paris"
            },
            {
                "nom": "KLORANE",
                "url": "https://www.my-origines.com/fr/marques/klorane"
            },
            {
                "nom": "KOKESHI",
                "url": "https://www.my-origines.com/fr/marques/kokeshi"
            },
            {
                "nom": "KORRES",
                "url": "https://www.my-origines.com/fr/marques/korres"
            },
            {
                "nom": "KYLIE SKIN",
                "url": "https://www.my-origines.com/fr/marques/kylie-skin"
            },
            {
                "nom": "L.O.L",
                "url": "https://www.my-origines.com/fr/marques/l.o.l"
            },
            {
                "nom": "L'ARTISAN PARFUMEUR",
                "url": "https://www.my-origines.com/fr/marques/lartisan-parfumeur"
            },
            {
                "nom": "L'ORÉAL PARIS",
                "url": "https://www.my-origines.com/fr/marques/loreal-paris"
            },
            {
                "nom": "L'ORÉAL PROFESSIONNEL",
                "url": "https://www.my-origines.com/fr/marques/loreal-professionnel"
            },
            {
                "nom": "L' ORIGINALE VIOLETTES DE TOULOUSE",
                "url": "https://www.my-origines.com/fr/marques/l-originale-violettes-de-toulouse"
            },
            {
                "nom": "LABELLO",
                "url": "https://www.my-origines.com/fr/marques/labello"
            },
            {
                "nom": "LAB SERIES",
                "url": "https://www.my-origines.com/fr/marques/lab-series"
            },
            {
                "nom": "LACOSTE",
                "url": "https://www.my-origines.com/fr/marques/lacoste"
            },
            {
                "nom": "LAGERFELD",
                "url": "https://www.my-origines.com/fr/marques/lagerfeld"
            },
            {
                "nom": "LALIQUE",
                "url": "https://www.my-origines.com/fr/marques/lalique"
            },
            {
                "nom": "LAMAZUNA",
                "url": "https://www.my-origines.com/fr/marques/lamazuna"
            },
            {
                "nom": "LA MER",
                "url": "https://www.my-origines.com/fr/marques/la-mer"
            },
            {
                "nom": "LANCASTER",
                "url": "https://www.my-origines.com/fr/marques/lancaster"
            },
            {
                "nom": "LANCÔME",
                "url": "https://www.my-origines.com/fr/marques/lancome"
            },
            {
                "nom": "LANVIN",
                "url": "https://www.my-origines.com/fr/marques/lanvin"
            },
            {
                "nom": "LA PRAIRIE",
                "url": "https://www.my-origines.com/fr/marques/la-prairie"
            },
            {
                "nom": "LA PROVENÇALE BIO",
                "url": "https://www.my-origines.com/fr/marques/la-proven%C3%A7ale-bio"
            },
            {
                "nom": "LA ROCHE-POSAY",
                "url": "https://www.my-origines.com/fr/marques/la-roche-posay"
            },
            {
                "nom": "LA SULTANE DE SABA",
                "url": "https://www.my-origines.com/fr/marques/la-sultane-de-saba"
            },
            {
                "nom": "LATTAFA",
                "url": "https://www.my-origines.com/fr/marques/lattafa"
            },
            {
                "nom": "LAURA MERCIER",
                "url": "https://www.my-origines.com/fr/marques/laura-mercier"
            },
            {
                "nom": "LAZARTIGUE",
                "url": "https://www.my-origines.com/fr/marques/lazartigue"
            },
            {
                "nom": "LE COQ SPORTIF",
                "url": "https://www.my-origines.com/fr/marques/le-coq-sportif"
            },
            {
                "nom": "LE COUVENT",
                "url": "https://www.my-origines.com/fr/marques/le-couvent"
            },
            {
                "nom": "LEONARD",
                "url": "https://www.my-origines.com/fr/marques/leonard"
            },
            {
                "nom": "LEONOR GREYL",
                "url": "https://www.my-origines.com/fr/marques/leonor-greyl"
            },
            {
                "nom": "LE PAPIER",
                "url": "https://www.my-origines.com/fr/marques/le-papier"
            },
            {
                "nom": "LES EAUX PRIMORDIALES",
                "url": "https://www.my-origines.com/fr/marques/les-eaux-primordiales"
            },
            {
                "nom": "LES PETITS BAINS DE PROVENCE",
                "url": "https://www.my-origines.com/fr/marques/les-petits-bains-de-provence"
            },
            {
                "nom": "LES PETITS PLAISIRS",
                "url": "https://www.my-origines.com/fr/marques/les-petits-plaisirs"
            },
            {
                "nom": "LES SECRETS DE LOLY",
                "url": "https://www.my-origines.com/fr/marques/les-secrets-de-loly"
            },
            {
                "nom": "LES SENTEURS GOURMANDES",
                "url": "https://www.my-origines.com/fr/marques/les-senteurs-gourmandes"
            },
            {
                "nom": "LIERAC",
                "url": "https://www.my-origines.com/fr/marques/lierac"
            },
            {
                "nom": "LIQUIDES IMAGINAIRES",
                "url": "https://www.my-origines.com/fr/marques/liquides-imaginaires"
            },
            {
                "nom": "LITTLE MARCEL",
                "url": "https://www.my-origines.com/fr/marques/little-marcel"
            },
            {
                "nom": "LIU JO",
                "url": "https://www.my-origines.com/fr/marques/liu-jo"
            },
            {
                "nom": "LIVING PROOF",
                "url": "https://www.my-origines.com/fr/marques/living-proof"
            },
            {
                "nom": "LOLITA LEMPICKA",
                "url": "https://www.my-origines.com/fr/marques/lolita-lempicka"
            },
            {
                "nom": "LT PIVER",
                "url": "https://www.my-origines.com/fr/marques/lt-piver"
            },
            {
                "nom": "LUBIN",
                "url": "https://www.my-origines.com/fr/marques/lubin"
            },
            {
                "nom": "MAC",
                "url": "https://www.my-origines.com/fr/marques/mac"
            },
            {
                "nom": "MADARA",
                "url": "https://www.my-origines.com/fr/marques/madara"
            },
            {
                "nom": "MADE WITH CARE",
                "url": "https://www.my-origines.com/fr/marques/made-with-care"
            },
            {
                "nom": "MAISON CRIVELLI",
                "url": "https://www.my-origines.com/fr/marques/maison-crivelli"
            },
            {
                "nom": "MAISON MARGIELA",
                "url": "https://www.my-origines.com/fr/marques/maison-margiela"
            },
            {
                "nom": "MAKEMYMASK",
                "url": "https://www.my-origines.com/fr/marques/makemymask"
            },
            {
                "nom": "MAKE UP ERASER",
                "url": "https://www.my-origines.com/fr/marques/make-up-eraser"
            },
            {
                "nom": "MANUCURIST",
                "url": "https://www.my-origines.com/fr/marques/manucurist"
            },
            {
                "nom": "MARC-ANTOINE BARROIS",
                "url": "https://www.my-origines.com/fr/marques/marc-antoine-barrois"
            },
            {
                "nom": "MARC JACOBS",
                "url": "https://www.my-origines.com/fr/marques/marc-jacobs"
            },
            {
                "nom": "MARGOT & TITA",
                "url": "https://www.my-origines.com/fr/marques/margot-tita"
            },
            {
                "nom": "MARIO BADESCU",
                "url": "https://www.my-origines.com/fr/marques/mario-badescu"
            },
            {
                "nom": "MARVIS",
                "url": "https://www.my-origines.com/fr/marques/marvis"
            },
            {
                "nom": "MASQUE BAR",
                "url": "https://www.my-origines.com/fr/marques/masque-bar"
            },
            {
                "nom": "MATRIX",
                "url": "https://www.my-origines.com/fr/marques/matrix"
            },
            {
                "nom": "MAUBOUSSIN",
                "url": "https://www.my-origines.com/fr/marques/mauboussin"
            },
            {
                "nom": "MAYBELLINE NEW YORK",
                "url": "https://www.my-origines.com/fr/marques/maybelline-new-york"
            },
            {
                "nom": "MELVITA",
                "url": "https://www.my-origines.com/fr/marques/melvita"
            },
            {
                "nom": "MEMO PARIS",
                "url": "https://www.my-origines.com/fr/marques/memo-paris"
            },
            {
                "nom": "MERCEDES-BENZ",
                "url": "https://www.my-origines.com/fr/marques/mercedes-benz"
            },
            {
                "nom": "MICHAEL KORS",
                "url": "https://www.my-origines.com/fr/marques/michael-kors"
            },
            {
                "nom": "MILLER HARRIS",
                "url": "https://www.my-origines.com/fr/marques/miller-harris"
            },
            {
                "nom": "MISSONI",
                "url": "https://www.my-origines.com/fr/marques/missoni"
            },
            {
                "nom": "MIU MIU",
                "url": "https://www.my-origines.com/fr/marques/miu-miu"
            },
            {
                "nom": "MIXA",
                "url": "https://www.my-origines.com/fr/marques/mixa"
            },
            {
                "nom": "MOLINARD",
                "url": "https://www.my-origines.com/fr/marques/molinard"
            },
            {
                "nom": "MOLTON BROWN",
                "url": "https://www.my-origines.com/fr/marques/molton-brown"
            },
            {
                "nom": "MOLYNEUX",
                "url": "https://www.my-origines.com/fr/marques/molyneux"
            },
            {
                "nom": "MONCLER",
                "url": "https://www.my-origines.com/fr/marques/moncler"
            },
            {
                "nom": "MONTANA",
                "url": "https://www.my-origines.com/fr/marques/montana"
            },
            {
                "nom": "MONTBLANC",
                "url": "https://www.my-origines.com/fr/marques/montblanc"
            },
            {
                "nom": "MOROCCANOIL",
                "url": "https://www.my-origines.com/fr/marques/moroccanoil"
            },
            {
                "nom": "MOSCHINO",
                "url": "https://www.my-origines.com/fr/marques/moschino"
            },
            {
                "nom": "MUGLER",
                "url": "https://www.my-origines.com/fr/marques/mugler"
            },
            {
                "nom": "MUSC INTIME",
                "url": "https://www.my-origines.com/fr/marques/musc-intime"
            },
            {
                "nom": "MUSTELA",
                "url": "https://www.my-origines.com/fr/marques/mustela"
            },
            {
                "nom": "MY CLARINS",
                "url": "https://www.my-origines.com/fr/marques/my-clarins"
            },
            {
                "nom": "MY JOLIE CANDLE",
                "url": "https://www.my-origines.com/fr/marques/my-jolie-candle"
            },
            {
                "nom": "MYORIGINES",
                "url": "https://www.my-origines.com/fr/marques/myorigines"
            },
            {
                "nom": "MYRIAM K",
                "url": "https://www.my-origines.com/fr/marques/myriam-k"
            },
            {
                "nom": "MYRURGIA",
                "url": "https://www.my-origines.com/fr/marques/myrurgia"
            },
            {
                "nom": "NARCISO RODRIGUEZ",
                "url": "https://www.my-origines.com/fr/marques/narciso-rodriguez"
            },
            {
                "nom": "NATURA SIBERICA",
                "url": "https://www.my-origines.com/fr/marques/natura-siberica"
            },
            {
                "nom": "NCLA BEAUTY",
                "url": "https://www.my-origines.com/fr/marques/ncla-beauty"
            },
            {
                "nom": "NEQI",
                "url": "https://www.my-origines.com/fr/marques/neqi"
            },
            {
                "nom": "NEUTRADERM",
                "url": "https://www.my-origines.com/fr/marques/neutraderm"
            },
            {
                "nom": "NEUTROGENA",
                "url": "https://www.my-origines.com/fr/marques/neutrogena"
            },
            {
                "nom": "NIKOS",
                "url": "https://www.my-origines.com/fr/marques/nikos"
            },
            {
                "nom": "NINA RICCI",
                "url": "https://www.my-origines.com/fr/marques/nina-ricci"
            },
            {
                "nom": "NIOXIN",
                "url": "https://www.my-origines.com/fr/marques/nioxin"
            },
            {
                "nom": "NOWA",
                "url": "https://www.my-origines.com/fr/marques/nowa"
            },
            {
                "nom": "NUXE",
                "url": "https://www.my-origines.com/fr/marques/nuxe"
            },
            {
                "nom": "NYX PROFESSIONAL MAKEUP",
                "url": "https://www.my-origines.com/fr/marques/nyx-professional-makeup"
            },
            {
                "nom": "OBVIOUS",
                "url": "https://www.my-origines.com/fr/marques/obvious"
            },
            {
                "nom": "ODEN",
                "url": "https://www.my-origines.com/fr/marques/oden"
            },
            {
                "nom": "OLAPLEX",
                "url": "https://www.my-origines.com/fr/marques/olaplex"
            },
            {
                "nom": "ONÉLOGY",
                "url": "https://www.my-origines.com/fr/marques/onelogy"
            },
            {
                "nom": "ON THE WILD SIDE",
                "url": "https://www.my-origines.com/fr/marques/on-the-wild-side"
            },
            {
                "nom": "OPALIS",
                "url": "https://www.my-origines.com/fr/marques/opalis"
            },
            {
                "nom": "OPI",
                "url": "https://www.my-origines.com/fr/marques/opi"
            },
            {
                "nom": "ORAL CARE",
                "url": "https://www.my-origines.com/fr/marques/oral-care"
            },
            {
                "nom": "ORIGINS",
                "url": "https://www.my-origines.com/fr/marques/origins"
            },
            {
                "nom": "OSCAR DE LA RENTA",
                "url": "https://www.my-origines.com/fr/marques/oscar-de-la-renta"
            },
            {
                "nom": "P.O.P!",
                "url": "https://www.my-origines.com/fr/marques/p.o.p"
            },
            {
                "nom": "PAALM COSMETICS",
                "url": "https://www.my-origines.com/fr/marques/paalm-cosmetics"
            },
            {
                "nom": "PAI",
                "url": "https://www.my-origines.com/fr/marques/pai"
            },
            {
                "nom": "PALOMA PICASSO",
                "url": "https://www.my-origines.com/fr/marques/paloma-picasso"
            },
            {
                "nom": "PARFUM D'EMPIRE",
                "url": "https://www.my-origines.com/fr/marques/parfum-dempire"
            },
            {
                "nom": "PARFUMS DE MARLY",
                "url": "https://www.my-origines.com/fr/marques/parfums-de-marly"
            },
            {
                "nom": "PARISAX",
                "url": "https://www.my-origines.com/fr/marques/parisax"
            },
            {
                "nom": "PASCAL MORABITO",
                "url": "https://www.my-origines.com/fr/marques/pascal-morabito"
            },
            {
                "nom": "PATYKA",
                "url": "https://www.my-origines.com/fr/marques/patyka"
            },
            {
                "nom": "PAUL & JOE",
                "url": "https://www.my-origines.com/fr/marques/paul-joe"
            },
            {
                "nom": "PAW PATROL",
                "url": "https://www.my-origines.com/fr/marques/paw-patrol"
            },
            {
                "nom": "PAYOT",
                "url": "https://www.my-origines.com/fr/marques/payot"
            },
            {
                "nom": "PENHALIGON'S",
                "url": "https://www.my-origines.com/fr/marques/penhaligons"
            },
            {
                "nom": "PEPE JEANS",
                "url": "https://www.my-origines.com/fr/marques/pepe-jeans"
            },
            {
                "nom": "PERROY PARFUM",
                "url": "https://www.my-origines.com/fr/marques/perroy-parfum"
            },
            {
                "nom": "PHYTO",
                "url": "https://www.my-origines.com/fr/marques/phyto"
            },
            {
                "nom": "PIN'UP SECRET",
                "url": "https://www.my-origines.com/fr/marques/pinup-secret"
            },
            {
                "nom": "PINK SUGAR",
                "url": "https://www.my-origines.com/fr/marques/pink-sugar"
            },
            {
                "nom": "PINO SILVESTRE",
                "url": "https://www.my-origines.com/fr/marques/pino-silvestre"
            },
            {
                "nom": "POLAAR",
                "url": "https://www.my-origines.com/fr/marques/polaar"
            },
            {
                "nom": "POLICE",
                "url": "https://www.my-origines.com/fr/marques/police"
            },
            {
                "nom": "POMELO+CO",
                "url": "https://www.my-origines.com/fr/marques/pomelo%2Bco"
            },
            {
                "nom": "POMPONNE",
                "url": "https://www.my-origines.com/fr/marques/pomponne"
            },
            {
                "nom": "PRADA",
                "url": "https://www.my-origines.com/fr/marques/prada"
            },
            {
                "nom": "PROFUSION COSMETICS",
                "url": "https://www.my-origines.com/fr/marques/profusion-cosmetics"
            },
            {
                "nom": "PRORASO",
                "url": "https://www.my-origines.com/fr/marques/proraso"
            },
            {
                "nom": "PURESSENTIEL",
                "url": "https://www.my-origines.com/fr/marques/puressentiel"
            },
            {
                "nom": "Q+A",
                "url": "https://www.my-origines.com/fr/marques/q%2Ba"
            },
            {
                "nom": "QIRINESS",
                "url": "https://www.my-origines.com/fr/marques/qiriness"
            },
            {
                "nom": "RABANNE",
                "url": "https://www.my-origines.com/fr/marques/rabanne"
            },
            {
                "nom": "RAINBOW HIGH",
                "url": "https://www.my-origines.com/fr/marques/rainbow-high"
            },
            {
                "nom": "RALPH LAUREN",
                "url": "https://www.my-origines.com/fr/marques/ralph-lauren"
            },
            {
                "nom": "REDKEN",
                "url": "https://www.my-origines.com/fr/marques/redken"
            },
            {
                "nom": "REMINISCENCE",
                "url": "https://www.my-origines.com/fr/marques/reminiscence"
            },
            {
                "nom": "RENÉ FURTERER",
                "url": "https://www.my-origines.com/fr/marques/rene-furterer"
            },
            {
                "nom": "REPETTO",
                "url": "https://www.my-origines.com/fr/marques/repetto"
            },
            {
                "nom": "RESULTIME",
                "url": "https://www.my-origines.com/fr/marques/resultime"
            },
            {
                "nom": "REVITALASH",
                "url": "https://www.my-origines.com/fr/marques/revitalash"
            },
            {
                "nom": "REVLON",
                "url": "https://www.my-origines.com/fr/marques/revlon"
            },
            {
                "nom": "REVLON PROFESSIONAL",
                "url": "https://www.my-origines.com/fr/marques/revlon-professional"
            },
            {
                "nom": "REXALINE",
                "url": "https://www.my-origines.com/fr/marques/rexaline"
            },
            {
                "nom": "RITUALS",
                "url": "https://www.my-origines.com/fr/marques/rituals"
            },
            {
                "nom": "ROBERTO CAVALLI",
                "url": "https://www.my-origines.com/fr/marques/roberto-cavalli"
            },
            {
                "nom": "ROCHAS",
                "url": "https://www.my-origines.com/fr/marques/rochas"
            },
            {
                "nom": "ROGER&GALLET",
                "url": "https://www.my-origines.com/fr/marques/roger-gallet"
            },
            {
                "nom": "ROSINE",
                "url": "https://www.my-origines.com/fr/marques/rosine"
            },
            {
                "nom": "RUBIS",
                "url": "https://www.my-origines.com/fr/marques/rubis"
            },
            {
                "nom": "RYKIEL",
                "url": "https://www.my-origines.com/fr/marques/rykiel"
            },
            {
                "nom": "S & VAE",
                "url": "https://www.my-origines.com/fr/marques/s-vae"
            },
            {
                "nom": "SABÉ MASSON",
                "url": "https://www.my-origines.com/fr/marques/sabe-masson"
            },
            {
                "nom": "SAINT HILAIRE",
                "url": "https://www.my-origines.com/fr/marques/saint-hilaire"
            },
            {
                "nom": "SAMSAR",
                "url": "https://www.my-origines.com/fr/marques/samsar"
            },
            {
                "nom": "SANOFLORE",
                "url": "https://www.my-origines.com/fr/marques/sanoflore"
            },
            {
                "nom": "SARAH JESSICA PARKER",
                "url": "https://www.my-origines.com/fr/marques/sarah-jessica-parker"
            },
            {
                "nom": "SCHERRER",
                "url": "https://www.my-origines.com/fr/marques/scherrer"
            },
            {
                "nom": "SCHWARZKOPF PROFESSIONAL",
                "url": "https://www.my-origines.com/fr/marques/schwarzkopf-professional"
            },
            {
                "nom": "SEBASTIAN",
                "url": "https://www.my-origines.com/fr/marques/sebastian"
            },
            {
                "nom": "SELAHATIN",
                "url": "https://www.my-origines.com/fr/marques/selahatin"
            },
            {
                "nom": "SÉLECTION PRIVÉE",
                "url": "https://www.my-origines.com/fr/marques/selection-privee"
            },
            {
                "nom": "SERGE D'ESTEL",
                "url": "https://www.my-origines.com/fr/marques/serge-destel"
            },
            {
                "nom": "SERGE LUTENS",
                "url": "https://www.my-origines.com/fr/marques/serge-lutens"
            },
            {
                "nom": "SHISEIDO",
                "url": "https://www.my-origines.com/fr/marques/shiseido"
            },
            {
                "nom": "SHU UEMURA",
                "url": "https://www.my-origines.com/fr/marques/shu-uemura"
            },
            {
                "nom": "SISLEY",
                "url": "https://www.my-origines.com/fr/marques/sisley"
            },
            {
                "nom": "SKIN1004",
                "url": "https://www.my-origines.com/fr/marques/skin1004"
            },
            {
                "nom": "SKINCEUTICALS",
                "url": "https://www.my-origines.com/fr/marques/skinceuticals"
            },
            {
                "nom": "SOLEIL NOIR",
                "url": "https://www.my-origines.com/fr/marques/soleil-noir"
            },
            {
                "nom": "SOLINOTES",
                "url": "https://www.my-origines.com/fr/marques/solinotes"
            },
            {
                "nom": "SOMATOLINE COSMETIC",
                "url": "https://www.my-origines.com/fr/marques/somatoline-cosmetic"
            },
            {
                "nom": "SOURCIER",
                "url": "https://www.my-origines.com/fr/marques/sourcier"
            },
            {
                "nom": "ST. TROPEZ",
                "url": "https://www.my-origines.com/fr/marques/st.-tropez"
            },
            {
                "nom": "STELLA CADENTE",
                "url": "https://www.my-origines.com/fr/marques/stella-cadente"
            },
            {
                "nom": "STRIVECTIN",
                "url": "https://www.my-origines.com/fr/marques/strivectin"
            },
            {
                "nom": "SVR",
                "url": "https://www.my-origines.com/fr/marques/svr"
            },
            {
                "nom": "SWAROVSKI",
                "url": "https://www.my-origines.com/fr/marques/swarovski"
            },
            {
                "nom": "SYSTEM PROFESSIONAL",
                "url": "https://www.my-origines.com/fr/marques/system-professional"
            },
            {
                "nom": "TABAC",
                "url": "https://www.my-origines.com/fr/marques/tabac"
            },
            {
                "nom": "TALIKA",
                "url": "https://www.my-origines.com/fr/marques/talika"
            },
            {
                "nom": "TANGLE TEEZER",
                "url": "https://www.my-origines.com/fr/marques/tangle-teezer"
            },
            {
                "nom": "TARTINE ET CHOCOLAT",
                "url": "https://www.my-origines.com/fr/marques/tartine-et-chocolat"
            },
            {
                "nom": "TED LAPIDUS",
                "url": "https://www.my-origines.com/fr/marques/ted-lapidus"
            },
            {
                "nom": "TENAX",
                "url": "https://www.my-origines.com/fr/marques/tenax"
            },
            {
                "nom": "THE DIFFERENT COMPANY",
                "url": "https://www.my-origines.com/fr/marques/the-different-company"
            },
            {
                "nom": "THE ORDINARY",
                "url": "https://www.my-origines.com/fr/marques/the-ordinary"
            },
            {
                "nom": "THE SMILIST",
                "url": "https://www.my-origines.com/fr/marques/the-smilist"
            },
            {
                "nom": "TIFFANY & CO",
                "url": "https://www.my-origines.com/fr/marques/tiffany-co"
            },
            {
                "nom": "TOM FORD",
                "url": "https://www.my-origines.com/fr/marques/tom-ford"
            },
            {
                "nom": "TOMMY HILFIGER",
                "url": "https://www.my-origines.com/fr/marques/tommy-hilfiger"
            },
            {
                "nom": "TOPICREM",
                "url": "https://www.my-origines.com/fr/marques/topicrem"
            },
            {
                "nom": "TOPPIK",
                "url": "https://www.my-origines.com/fr/marques/toppik"
            },
            {
                "nom": "TORRIDEN",
                "url": "https://www.my-origines.com/fr/marques/torriden"
            },
            {
                "nom": "TRAVALO",
                "url": "https://www.my-origines.com/fr/marques/travalo"
            },
            {
                "nom": "TRUDON",
                "url": "https://www.my-origines.com/fr/marques/trudon"
            },
            {
                "nom": "UKLASH",
                "url": "https://www.my-origines.com/fr/marques/uklash"
            },
            {
                "nom": "URIAGE",
                "url": "https://www.my-origines.com/fr/marques/uriage"
            },
            {
                "nom": "VALENTINO",
                "url": "https://www.my-origines.com/fr/marques/valentino"
            },
            {
                "nom": "VALMONT",
                "url": "https://www.my-origines.com/fr/marques/valmont"
            },
            {
                "nom": "VAN CLEEF & ARPELS",
                "url": "https://www.my-origines.com/fr/marques/van-cleef-arpels"
            },
            {
                "nom": "VANDERBILT",
                "url": "https://www.my-origines.com/fr/marques/vanderbilt"
            },
            {
                "nom": "VERSACE",
                "url": "https://www.my-origines.com/fr/marques/versace"
            },
            {
                "nom": "VICHY",
                "url": "https://www.my-origines.com/fr/marques/vichy"
            },
            {
                "nom": "VICTORIA'S SECRET",
                "url": "https://www.my-origines.com/fr/marques/victorias-secret"
            },
            {
                "nom": "VIKTOR & ROLF",
                "url": "https://www.my-origines.com/fr/marques/viktor-rolf"
            },
            {
                "nom": "VISCONTE DI MODRONE",
                "url": "https://www.my-origines.com/fr/marques/visconte-di-modrone"
            },
            {
                "nom": "WARNER BROS",
                "url": "https://www.my-origines.com/fr/marques/warner-bros"
            },
            {
                "nom": "WEDO",
                "url": "https://www.my-origines.com/fr/marques/wedo"
            },
            {
                "nom": "WEIL",
                "url": "https://www.my-origines.com/fr/marques/weil"
            },
            {
                "nom": "WELEDA",
                "url": "https://www.my-origines.com/fr/marques/weleda"
            },
            {
                "nom": "WELLA PROFESSIONALS",
                "url": "https://www.my-origines.com/fr/marques/wella-professionals"
            },
            {
                "nom": "WHAT MATTERS",
                "url": "https://www.my-origines.com/fr/marques/what-matters"
            },
            {
                "nom": "XERJOFF",
                "url": "https://www.my-origines.com/fr/marques/xerjoff"
            },
            {
                "nom": "YARDLEY",
                "url": "https://www.my-origines.com/fr/marques/yardley"
            },
            {
                "nom": "YVES ST LAURENT",
                "url": "https://www.my-origines.com/fr/marques/yves-st-laurent"
            },
            {
                "nom": "ZADIG & VOLTAIRE",
                "url": "https://www.my-origines.com/fr/marques/zadig-voltaire"
            },
            {
                "nom": "100BON",
                "url": "https://www.my-origines.com/fr/marques/100bon"
            },
            {
                "nom": "4711 PARFUMS",
                "url": "https://www.my-origines.com/fr/marques/4711-parfums"
            }
        ]

        # Scraper toutes les catégories avec détection intelligente
        scraper.safe_log_info("\n=== DEBUT DU SCRAPING COMPLET AVEC DETECTION INTELLIGENTE ===")
        results = scraper.scrape_multiple_categories_smart(
            categories=categories,
            max_iterations_per_category=50  # Maximum 50 itérations par catégorie
        )

        # Afficher un résumé détaillé des résultats
        scraper.safe_log_info("\n=== RÉSUMÉ DÉTAILLÉ PAR CATÉGORIE ===")
        for category in results['categories']:
            status_icon = "✅" if category['status'] == 'success' else "❌"
            scraper.safe_log_info(f"{status_icon} {category['name']}: {category['products_count']} produits")

    except KeyboardInterrupt:
        scraper.safe_log_info("\n=== SCRAPING INTERROMPU PAR L'UTILISATEUR ===")
    except Exception as e:
        scraper.safe_log_info(f"\n=== ERREUR GENERALE: {e} ===")
        import traceback
        scraper.safe_log_info(traceback.format_exc())
    finally:
        # Fermer la connexion
        scraper.close_connection()
