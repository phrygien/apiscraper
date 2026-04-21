# scrapers/deloox.py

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
from stem import Signal
from stem.control import Controller
import random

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

WEBSITE_ID = 18
TOR_PORT = 9050
TOR_CONTROL_PORT = 9051
TOR_PASSWORD = None
USE_TOR = True

BASE_URL = 'https://www.deloox.be'

# ─── Session ──────────────────────────────────────────────────────────────────

_session = None
_current_ip = None
_request_count = 0
_requests_before_new_ip = random.randint(5, 10)


def _get_random_user_agent():
    user_agents = [
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36',
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/121.0',
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:121.0) Gecko/20100101 Firefox/121.0',
    ]
    return random.choice(user_agents)


def _create_session():
    global _current_ip

    session = requests.Session()

    if USE_TOR:
        session.proxies = {
            'http': f'socks5h://127.0.0.1:{TOR_PORT}',
            'https': f'socks5h://127.0.0.1:{TOR_PORT}'
        }
        _current_ip = _get_current_ip(session)
        print(f"🔄 Tor initialisé - IP: {_current_ip}")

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
        'User-Agent': _get_random_user_agent(),
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
        'Accept-Language': 'fr,fr-FR;q=0.8,en-US;q=0.5,en;q=0.3',
        'Accept-Encoding': 'gzip, deflate, br',
        'Connection': 'keep-alive',
        'Upgrade-Insecure-Requests': '1',
        'Cache-Control': 'max-age=0',
    })

    return session


def _get_current_ip(session=None):
    global _session
    s = session or _session
    try:
        response = s.get('https://api.ipify.org?format=json', timeout=10)
        if response.status_code == 200:
            return response.json()['ip']
    except:
        pass
    return "Inconnue"


def _renew_tor_ip():
    global _session, _current_ip
    if not USE_TOR:
        return False
    try:
        with Controller.from_port(port=TOR_CONTROL_PORT) as controller:
            if TOR_PASSWORD:
                controller.authenticate(password=TOR_PASSWORD)
            else:
                controller.authenticate()
            controller.signal(Signal.NEWNYM)
            time.sleep(5)
        _session = _create_session()
        _current_ip = _get_current_ip()
        print(f"🔄 Nouvelle IP Tor: {_current_ip}")
        return True
    except Exception as e:
        print(f"❌ Erreur renouvellement IP Tor: {e}")
        return False


def _get_page_content(url, max_retries=3):
    global _session, _request_count, _requests_before_new_ip

    for attempt in range(max_retries):
        try:
            _request_count += 1
            print(f"  🌐 Tentative {attempt + 1}/{max_retries} pour {url}")
            if USE_TOR:
                print(f"  🕵️  IP actuelle: {_current_ip}")

            response = _session.get(url, timeout=15)
            response.raise_for_status()

            if len(response.content) < 1000:
                print(f"  ⚠️ Réponse trop petite ({len(response.content)} bytes)")
                if USE_TOR and attempt < max_retries - 1:
                    print("  🔄 Changement d'IP Tor...")
                    _renew_tor_ip()
                    time.sleep(3)
                    continue

            return response.text

        except requests.exceptions.ConnectionError as e:
            print(f"  ⚠️ Erreur de connexion: {e}")
            if USE_TOR and attempt < max_retries - 1:
                _renew_tor_ip()
            wait_time = 5 * (attempt + 1)
            print(f"  ⏳ Attente de {wait_time}s...")
            time.sleep(wait_time)

        except requests.exceptions.Timeout:
            print(f"  ⚠️ Timeout")
            if attempt < max_retries - 1:
                time.sleep(3 * (attempt + 1))

        except requests.exceptions.HTTPError as e:
            print(f"  ❌ Erreur HTTP {e.response.status_code}")
            if e.response.status_code == 429:
                if USE_TOR:
                    _renew_tor_ip()
                time.sleep(30 * (attempt + 1))
            elif e.response.status_code in [500, 502, 503, 504]:
                if attempt < max_retries - 1:
                    time.sleep(10 * (attempt + 1))
            break

        except Exception as e:
            print(f"  ❌ Erreur inattendue: {e}")
            if attempt < max_retries - 1:
                time.sleep(5)
            else:
                break

    if USE_TOR and _request_count >= _requests_before_new_ip:
        print(f"\n🔄 Changement périodique d'IP après {_request_count} requêtes")
        _renew_tor_ip()
        _request_count = 0
        _requests_before_new_ip = random.randint(5, 10)

    return None

# ─── Database ─────────────────────────────────────────────────────────────────

def _connect_db():
    try:
        connection = mysql.connector.connect(**DB_CONFIG)
        if connection.is_connected():
            print("✅ Database connection success")
            return connection
    except Error as e:
        print(f"❌ Database connection refused: {e}")
    return None


def _create_scrap_reference(connection, url):
    try:
        cursor = connection.cursor()
        cursor.execute(
            "INSERT INTO scrap_reference (web_site_id, path, tool, executed_at) VALUES (%s, %s, %s, %s)",
            (WEBSITE_ID, url, "BEAUTIFULSOUP_TOR", datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        )
        connection.commit()
        scrap_reference_id = cursor.lastrowid
        cursor.close()
        print(f"📝 Référence de scraping créée: ID {scrap_reference_id}")
        return scrap_reference_id
    except Error as e:
        print(f"❌ Erreur création référence scraping: {e}")
        return None


def _save_product(connection, product_data, scrap_reference_id):
    try:
        cursor = connection.cursor()

        cursor.execute(
            "DELETE FROM scraped_product WHERE web_site_id = %s AND ean = %s AND variation = %s",
            (WEBSITE_ID, product_data.get('ean', ''), product_data.get('variation', 'Standard'))
        )
        connection.commit()

        cursor.execute(
            """INSERT INTO scraped_product (
                web_site_id, vendor, name, type, variation,
                prix_ht, currency, url, scrap_reference_id, image_url, ean
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                WEBSITE_ID,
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
        )
        connection.commit()
        cursor.close()

        print(f"  ✅ Sauvegardé: {product_data.get('name', '')[:30]}... "
              f"- {product_data.get('variation', 'Standard')} "
              f"- {product_data.get('prix_ht', 0)}€ "
              f"- EAN: {product_data.get('ean', '')}")
        return True

    except Error as e:
        print(f"❌ Erreur sauvegarde produit: {e}")
        return False

# ─── Extraction ───────────────────────────────────────────────────────────────

def _extract_ean(soup, product_id=None):
    # 1. JSON-LD
    for script in soup.find_all('script', type='application/ld+json'):
        try:
            content = script.string.strip()
            content = re.sub(r'^<!--', '', content).strip()
            content = re.sub(r'-->$', '', content).strip()
            json_ld = json.loads(content)

            def find_ean(obj):
                if isinstance(obj, dict):
                    for field in ['gtin14', 'gtin13', 'gtin12', 'gtin', 'sku', 'mpn']:
                        if obj.get(field):
                            return str(obj[field])
                    for variant in obj.get('hasVariant', []):
                        result = find_ean(variant)
                        if result:
                            return result
                    for value in obj.values():
                        if isinstance(value, (dict, list)):
                            result = find_ean(value)
                            if result:
                                return result
                elif isinstance(obj, list):
                    for item in obj:
                        result = find_ean(item)
                        if result:
                            return result
                return None

            ean = find_ean(json_ld)
            if ean:
                return ean
        except (json.JSONDecodeError, AttributeError):
            continue

    # 2. data-ean attributes
    for elem in soup.find_all(attrs={'data-ean': True}):
        ean = elem.get('data-ean')
        if ean:
            elem_id = elem.get('data-product-id') or elem.get('data-id')
            if not product_id or str(elem_id) == str(product_id):
                return str(ean).strip()

    # 3. Text patterns
    text = soup.get_text()
    for pattern in [
        r"num[eé]ro\s+d['\u2019]article\s*[:\s]*(\d+)",
        r'article\s+number\s*[:\s]*(\d+)',
        r'ean\s*[:\s]*(\d{13})',
        r'gtin\s*[:\s]*(\d{13})',
        r'\b(871\d{10})\b',
        r'\b(\d{13})\b'
    ]:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(1)

    return None


def _extract_image_url(soup):
    img = soup.select_one('.splide__slide.dx_product-image__main-image picture img') \
        or soup.select_one('.c-image img')
    if not img:
        return None
    src = img.get('src', '')
    if src.startswith('//'):
        return 'https:' + src
    if src.startswith('/'):
        return BASE_URL + src
    return src


def _extract_variations(soup, product_url, image_url, processed):
    """Extrait le produit principal et toutes ses variations depuis le JSON embarqué."""

    product_div = soup.find('div', id='dx_product-page')
    if not product_div or not product_div.get('data-product'):
        return _extract_variations_fallback(soup, product_url, image_url, processed)

    try:
        json_str = product_div['data-product'].replace('&quot;', '"').replace('&amp;', '&')
        product_json = json.loads(json_str)
    except json.JSONDecodeError as e:
        print(f"❌ Erreur parsing JSON: {e}")
        return _extract_variations_fallback(soup, product_url, image_url, processed)

    # Vendor
    vendor = 'N/A'
    brand_elem = soup.select_one('.dx_property-values--value a')
    if brand_elem:
        vendor = brand_elem.get_text(strip=True)
    if vendor == 'N/A':
        name_parts = product_json.get('name', '').split()
        vendor = name_parts[0] if name_parts else 'N/A'

    main_ean = _extract_ean(soup) or ''

    main = {
        'vendor': vendor,
        'name': product_json.get('name', 'N/A'),
        'product_type': product_json.get('type', 'N/A'),
        'variation': product_json.get('content', 'Standard'),
        'prix_ht': product_json.get('price', 0),
        'url': product_url,
        'image_url': image_url,
        'ean': main_ean
    }

    all_products = []
    if f"{main['ean']}_{main['variation']}" not in processed:
        all_products.append(main)

    # Variants
    for variant in product_json.get('variants', []):
        variant_url = variant.get('url', '')
        if variant_url.startswith('/'):
            variant_url = BASE_URL + variant_url
        elif not variant_url:
            variant_url = product_url

        prod = {
            'vendor': vendor,
            'name': variant.get('name', main['name']),
            'product_type': variant.get('type', main['product_type']),
            'variation': variant.get('content', 'Standard'),
            'prix_ht': variant.get('price', main['prix_ht']),
            'url': variant_url,
            'image_url': image_url,
            'ean': str(variant['ean']) if variant.get('ean') else ''
        }

        # Fetch variant page for EAN if needed
        if not prod['ean'] and variant_url != product_url:
            try:
                var_html = _get_page_content(variant_url)
                if var_html:
                    var_soup = BeautifulSoup(var_html, 'html.parser')
                    prod['ean'] = _extract_ean(var_soup) or ''
            except:
                pass

        key = f"{prod['ean']}_{prod['variation']}"
        if key not in processed:
            all_products.append(prod)

    # Fallback: variation badges
    if not all_products:
        for badge in soup.select('.variation-badge'):
            var_text = badge.get_text(strip=True)
            if var_text and var_text != '...':
                key = f"{main_ean}_{var_text}"
                if key not in processed:
                    prod = {**main, 'variation': var_text}
                    all_products.append(prod)

    return all_products


def _extract_variations_fallback(soup, product_url, image_url, processed):
    print("  🔍 Méthode de secours")

    name = (soup.select_one('h1') or soup).get_text(strip=True) if soup.select_one('h1') else 'N/A'
    product_type = soup.select_one('.c-subtitle-rating')
    product_type = product_type.get_text(strip=True) if product_type else 'N/A'

    price = 0
    price_elem = soup.select_one('.c-price .c-new')
    if price_elem:
        match = re.search(r'[\d\.,]+', price_elem.get_text(strip=True).replace(',', '.'))
        if match:
            try:
                price = float(match.group().replace(',', '.'))
            except ValueError:
                pass

    vendor_elem = soup.select_one('.c-name span')
    vendor = vendor_elem.get_text(strip=True) if vendor_elem else 'N/A'
    ean = _extract_ean(soup) or ''

    variations = []
    for variant in soup.select('.variant-container'):
        content_elem = variant.select_one('.var-content-container')
        if content_elem:
            match = re.search(r'(\d+\s*(?:ml|cl|L))', content_elem.get_text(strip=True), re.IGNORECASE)
            if match:
                variations.append(match.group(1))

    if not variations:
        for badge in soup.select('.variation-badge'):
            var_text = badge.get_text(strip=True)
            if var_text and var_text != '...':
                variations.append(var_text)

    if not variations:
        variations = ['Standard']

    base = {'vendor': vendor, 'name': name, 'product_type': product_type,
            'prix_ht': price, 'url': product_url, 'image_url': image_url, 'ean': ean}

    return [
        {**base, 'variation': var}
        for var in variations
        if f"{ean}_{var}" not in processed
    ]

# ─── Public entrypoint ────────────────────────────────────────────────────────

def scrape(url: str):
    global _session

    _session = _create_session()
    processed = set()

    connection = _connect_db()
    if not connection:
        print("❌ Impossible de continuer sans connexion DB")
        return None

    try:
        scrap_reference_id = _create_scrap_reference(connection, url)
        if not scrap_reference_id:
            return None

        html = _get_page_content(url)
        if not html:
            print(f"❌ Impossible de récupérer la page: {url}")
            return None

        soup = BeautifulSoup(html, 'html.parser')
        image_url = _extract_image_url(soup)
        products = _extract_variations(soup, url, image_url, processed)

        if not products:
            print("❌ Aucun produit extrait")
            return None

        print(f"  📦 {len(products)} variation(s) trouvée(s)")

        saved = 0
        for prod in products:
            if _save_product(connection, prod, scrap_reference_id):
                processed.add(f"{prod['ean']}_{prod['variation']}")
                saved += 1

        print(f"\n✅ {saved}/{len(products)} variation(s) sauvegardée(s)")
        return products

    finally:
        if connection and connection.is_connected():
            connection.close()
            print("🔌 Connexion MySQL fermée")