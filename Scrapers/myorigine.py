# scrapers/myorigines.py

import requests
from bs4 import BeautifulSoup
import time
import json
import re
from urllib.parse import urljoin
import mysql.connector
from mysql.connector import Error
from datetime import datetime
from decimal import Decimal

# ─── Configuration ────────────────────────────────────────────────────────────

# DB_CONFIG = {
#     'host': '127.0.0.1',
#     'user': 'root',
#     'password': '',
#     'database': 'benchmark_cosma',
# }

DB_CONFIG = {
    'host': '127.0.0.1',
    'user': 'hary',
    'password': 'hary@4Xg!9#Tz&Pq7',
    'database': 'benchmark_cosma',
}

WEBSITE_ID = 2
BASE_URL = 'https://www.my-origines.com'

# ─── Session ──────────────────────────────────────────────────────────────────

_session = None


def _create_session():
    session = requests.Session()
    session.headers.update({
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
    })
    return session


def _get_page(url):
    try:
        response = _session.get(url)
        response.raise_for_status()
        return BeautifulSoup(response.content, 'html.parser')
    except Exception as e:
        print(f"❌ Erreur chargement {url}: {e}")
        return None

# ─── Database ─────────────────────────────────────────────────────────────────

def _connect_db():
    try:
        connection = mysql.connector.connect(**DB_CONFIG)
        if connection.is_connected():
            print("✅ Connexion MySQL établie")
            return connection
    except Error as e:
        print(f"❌ Connexion MySQL échouée: {e}")
    return None


def _create_scrap_reference(connection, url):
    try:
        cursor = connection.cursor()
        cursor.execute(
            "INSERT INTO scrap_reference (web_site_id, path, executed_at, tool) VALUES (%s, %s, %s, %s)",
            (WEBSITE_ID, url, datetime.now(), 'python_scraper')
        )
        connection.commit()
        scrap_reference_id = cursor.lastrowid
        cursor.close()
        print(f"📝 Référence de scraping créée: ID {scrap_reference_id}")
        return scrap_reference_id
    except Error as e:
        print(f"❌ Erreur création scrap_reference: {e}")
        return None


def _product_exists_by_ean(connection, ean):
    if not ean:
        return None
    try:
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """SELECT id, prix_ht FROM scraped_product
               WHERE web_site_id = %s AND ean = %s
               ORDER BY created_at DESC LIMIT 1""",
            (WEBSITE_ID, ean)
        )
        result = cursor.fetchone()
        cursor.close()
        return result
    except Error as e:
        print(f"❌ Erreur vérification produit: {e}")
        return None


def _save_product(connection, product_data, scrap_reference_id):
    try:
        cursor = connection.cursor()

        cursor.execute(
            "DELETE FROM scraped_product WHERE web_site_id = %s AND ean = %s AND variation = %s",
            (WEBSITE_ID, product_data.get('ean', ''), product_data.get('variation', 'Standard'))
        )

        cursor.execute(
            """INSERT INTO scraped_product (
                web_site_id, vendor, image_url, name, type,
                variation, prix_ht, currency, url, scrap_reference_id, ean
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                WEBSITE_ID,
                product_data.get('vendor', ''),
                product_data.get('image_url', ''),
                product_data.get('name', ''),
                product_data.get('type', ''),
                product_data.get('variation', ''),
                product_data.get('prix_ht', ''),
                product_data.get('currency', '€'),
                product_data.get('url', ''),
                scrap_reference_id,
                product_data.get('ean', '')
            )
        )
        connection.commit()
        product_id = cursor.lastrowid
        cursor.close()
        print(f"  ✅ Sauvegardé: {product_data.get('name', '')[:40]} "
              f"- {product_data.get('variation', '')[:20]} "
              f"- {product_data.get('prix_ht', '')}€ "
              f"- EAN: {product_data.get('ean', 'N/A')}")
        return product_id
    except Error as e:
        print(f"❌ Erreur insertion produit: {e}")
        return None


def _update_product(connection, product_data, existing, scrap_reference_id):
    try:
        cursor = connection.cursor()
        cursor.execute(
            """UPDATE scraped_product SET
                image_url = %s, prix_ht = %s, url = %s,
                scrap_reference_id = %s, vendor = %s, name = %s,
                type = %s, variation = %s, ean = %s,
                updated_at = CURRENT_TIMESTAMP
               WHERE id = %s""",
            (
                product_data.get('image_url', ''),
                product_data.get('prix_ht', ''),
                product_data.get('url', ''),
                scrap_reference_id,
                product_data.get('vendor', ''),
                product_data.get('name', ''),
                product_data.get('type', ''),
                product_data.get('variation', ''),
                product_data.get('ean', ''),
                existing['id']
            )
        )
        connection.commit()
        cursor.close()
        print(f"  🔄 Mis à jour: EAN {product_data.get('ean', '')} - {product_data.get('name', '')[:40]}")
        return existing['id']
    except Error as e:
        print(f"❌ Erreur mise à jour produit: {e}")
        return None


def _save_or_update_product(connection, product_data, scrap_reference_id):
    if not product_data or not product_data.get('prix_ht'):
        return None

    ean = product_data.get('ean', '')
    existing = _product_exists_by_ean(connection, ean)

    if existing:
        return _update_product(connection, product_data, existing, scrap_reference_id)

    return _save_product(connection, product_data, scrap_reference_id)

# ─── Extraction ───────────────────────────────────────────────────────────────

def _parse_price(price_str):
    if not price_str:
        return None
    clean = price_str.replace('€', '').replace(' ', '').replace(',', '.').strip()
    try:
        return Decimal(clean)
    except Exception:
        return None


def _extract_quantity_ml(text):
    if not text:
        return None
    for pattern in [r'(\d+(?:[.,]\d+)?)\s*ml', r'(\d+(?:[.,]\d+)?)\s*L']:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            qty = float(match.group(1).replace(',', '.'))
            if 'L' in pattern:
                qty *= 1000
            return int(qty)
    return None


def _extract_ean_data(soup):
    """Extrait les EANs depuis le script GTMDataLayer."""
    try:
        script_tag = soup.find('script', {'id': 'GTMDataLayer'})
        if not script_tag or not script_tag.string:
            return None

        data = json.loads(script_tag.string.strip())
        product_data = data.get('product', {})

        return {
            'principal': product_data.get('ean', ''),
            'eans_list': product_data.get('eans', []),
            'product_id': product_data.get('id', '')
        }
    except Exception as e:
        print(f"❌ Erreur extraction EAN GTM: {e}")
        return None


def _get_ean_for_variation(ean_data, index):
    """Retourne l'EAN correspondant à l'index de variation."""
    if not ean_data:
        return ''

    eans_list = ean_data.get('eans_list', [])

    if eans_list:
        if index < len(eans_list):
            return eans_list[index].get('ean', '')
        for item in eans_list:
            if item.get('availability', True):
                return item.get('ean', '')
        return eans_list[0].get('ean', '')

    return ean_data.get('principal', '')


def _extract_variations(soup, ean_data):
    """Extrait les variations depuis les labels de taille."""
    variations = []

    size_container = (
        soup.find('div', class_='mo-productdetail-infos-single') or
        soup.find('div', class_='mo-productdetail-infos-size')
    )
    if not size_container:
        return variations

    for index, label in enumerate(size_container.find_all('label', class_='mo-custom-label')):
        var = {}

        # ID variation
        input_radio = label.find('input', {'name': 'product-variant'})
        if not input_radio:
            continue

        variation_pid = ''
        if input_radio.get('data-url'):
            match = re.search(r'pid=(\d+\w+)', input_radio.get('data-url', ''))
            if match:
                variation_pid = match.group(1)
        if not variation_pid:
            variation_pid = input_radio.get('data-pid', '')

        var['id_variation'] = variation_pid
        var['ean'] = _get_ean_for_variation(ean_data, index)

        # Type/label de variation
        type_parts = []
        for pricer in label.find_all('p', class_='mo-text-pricer'):
            text = pricer.get_text(strip=True)
            if text:
                type_parts.append(text)

        if not type_parts:
            content_div = label.find('div', class_='mo-custom-content')
            if content_div:
                type_parts.append(content_div.get_text(strip=True))

        var['type_variation'] = ' '.join(type_parts)
        var['type_variation'] = re.sub(r'\s+', ' ', var['type_variation'])   # replace all whitespace (newline, tabs, spaces) with one space
        var['type_variation'] = var['type_variation'].replace('- ', ' ')    # remove dash before newline

        # Prix
        price_div = label.find('div', class_='mo-text-price')
        if price_div:
            price_text = price_div.get_text(strip=True)
            parsed = _parse_price(price_text)
            var['prix_ht'] = str(parsed) if parsed else ''
        else:
            var['prix_ht'] = ''

        if var.get('type_variation') and var.get('prix_ht'):
            variations.append(var)
            print(f"    Variation: {var['type_variation']} - {var['prix_ht']}€ - EAN: {var['ean']}")

    return variations


def _scrape_product_page(url):
    """
    Scrape une page produit et retourne une liste de dicts
    (un par variation) prêts à insérer.
    """
    print(f"  🔍 Scraping produit: {url[:80]}...")

    soup = _get_page(url)
    if not soup:
        return []

    # EAN data
    ean_data = _extract_ean_data(soup)

    # Type
    product_type = ''
    type_elem = soup.find('span', class_='sr-only')
    if type_elem:
        product_type = type_elem.get_text(strip=True)[:100]
        product_type = re.sub(r'\s+', ' ', product_type)   # replace all whitespace (newline, tabs, spaces) with one space
        product_type = product_type.replace('- ', ' ')    # remove dash before newline
        product_type = product_type.strip()

    # Vendor
    vendor = ''
    vendor_elem = soup.select_one('a.mo-heading-lvl3')
    if vendor_elem:
        vendor = vendor_elem.get_text(strip=True)
        vendor = re.sub(r'\s+', ' ', vendor)   # replace all whitespace (newline, tabs, spaces) with one space
        vendor = vendor.replace('- ', ' ')    # remove dash before newline

    # Name
    name = ''
    name_elem = soup.find('h1', class_='mo-heading-lvl1')
    if name_elem:
        name = name_elem.get_text(strip=True)
        name = re.sub(r'\s+', ' ', name)   # replace all whitespace (newline, tabs, spaces) with one space
        name = name.replace('- ', ' ')    # remove dash before newline
        name = name.replace(product_type, '')    # remove dash before newline

    # Prix principal
    prix_ht = ''
    price_elem = soup.find('p', class_='mo-text-current-price')
    if price_elem:
        parsed = _parse_price(price_elem.get_text(strip=True))
        prix_ht = str(parsed) if parsed else ''

    # Image
    image_url = ''
    img = soup.find('img')
    if img and img.get('src'):
        image_url = urljoin(BASE_URL, img['src'])

    base = {
        'vendor': vendor,
        'name': name,
        'type': product_type,
        'url': url,
        'image_url': image_url,
    }

    # Variations
    variations = _extract_variations(soup, ean_data)

    if variations:
        print(f"  📦 {len(variations)} variation(s) trouvée(s)")
        return [
            {
                **base,
                'variation': v.get('type_variation', 'Standard'),
                'prix_ht': v.get('prix_ht', prix_ht),
                'ean': v.get('ean', ean_data.get('principal', '') if ean_data else '')
            }
            for v in variations
        ]

    # Aucune variation — produit unique
    qty = _extract_quantity_ml(name)
    variation = f"{qty} ml" if qty else (product_type or 'Standard')

    return [{
        **base,
        'variation': variation,
        'prix_ht': prix_ht,
        'ean': ean_data.get('principal', '') if ean_data else ''
    }]

# ─── Public entrypoint ────────────────────────────────────────────────────────

def scrape(url: str):
    global _session

    _session = _create_session()

    connection = _connect_db()
    if not connection:
        print("❌ Impossible de continuer sans connexion DB")
        return None

    try:
        scrap_reference_id = _create_scrap_reference(connection, url)
        if not scrap_reference_id:
            return None

        products = _scrape_product_page(url)

        if not products:
            print("❌ Aucun produit extrait")
            return None

        saved = 0
        for prod in products:
            if _save_or_update_product(connection, prod, scrap_reference_id):
                saved += 1

        print(f"\n✅ {saved}/{len(products)} variation(s) sauvegardée(s)")
        return products

    finally:
        if connection and connection.is_connected():
            connection.close()
            print("🔌 Connexion MySQL fermée")