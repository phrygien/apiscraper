# scrapers/incenza_playwright.py

import re
import json
import mysql.connector
from mysql.connector import Error
from datetime import datetime
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup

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

WEBSITE_ID = 8
BASE_URL = 'https://www.incenza.com'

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
            (WEBSITE_ID, url, "PLAYWRIGHT", datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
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
                product_data.get('ean', 'N/A'),
            )
        )
        connection.commit()
        cursor.close()
        print(f"  ✅ Sauvegardé: {product_data.get('name', '')[:40]} "
              f"- {product_data.get('variation', '')[:20]} "
              f"- {product_data.get('prix_ht', '')}€")
        return True
    except Error as e:
        print(f"❌ Erreur sauvegarde produit: {e}")
        return False

# ─── Extraction ───────────────────────────────────────────────────────────────

def _fix_combinations_json(raw):
    """Corrige le JS non-standard de PrestaShop vers du JSON valide."""
    raw = re.sub(r'"list":"\'(\d+)\',\'(\d+)\'"', r'"list":["\1","\2"]', raw)
    raw = re.sub(r'"list":""(\d+)"\s*,\s*"(\d+)""', r'"list":["\1","\2"]', raw)
    raw = re.sub(r'"list":"\[(.*?)\]"', r'"list":[\1]', raw)
    raw = raw.replace("'", '"')
    raw = re.sub(r"/\*.*?\*/", "", raw, flags=re.S)
    raw = re.sub(r"//.*", "", raw)
    raw = re.sub(r",\s*([\]}])", r"\1", raw)
    last = raw.rfind("}")
    if last != -1:
        raw = raw[:last + 1]
    return raw


def _extract_combinations(soup):
    """Extrait et parse le bloc `var combinations` depuis les scripts de la page."""
    for script in soup.find_all("script"):
        if script.string and "var combinations =" in script.string:
            match = re.search(r"var combinations\s*=\s*(\{.*?\});", script.string, re.DOTALL)
            if match:
                try:
                    return json.loads(_fix_combinations_json(match.group(1)))
                except Exception as e:
                    print(f"❌ Erreur parsing combinations JSON: {e}")
    return None


def _scrape_product_page(context, href):
    """
    Ouvre une page produit dans un nouvel onglet et retourne
    une liste de dicts (un par variation) prêts à insérer.
    """
    tab = context.new_page()
    try:
        tab.goto(href, timeout=90000, wait_until="domcontentloaded")
        tab.wait_for_timeout(9000)

        soup = BeautifulSoup(tab.content(), "html.parser")

        # Vendor
        span_vendor = tab.query_selector("h1.heading span")
        vendor = span_vendor.inner_text().strip() if span_vendor else "N/A"

        # Type
        type_elem = soup.select_one('h1.heading span.sous-titre')
        product_type = type_elem.get_text(strip=True) if type_elem else "N/A"

        # Name
        span_name = tab.query_selector("h1.heading")
        name = span_name.inner_text().strip() if span_name else "N/A"
        name = re.sub(re.escape(vendor), "", name, flags=re.IGNORECASE)
        name = re.sub(re.escape(product_type), "", name, flags=re.IGNORECASE)
        name = name.strip()

        # Image
        image_elem = tab.query_selector('#view_full_size img')
        image_url = image_elem.get_attribute("src") if image_elem else "N/A"

        base = {
            'vendor': vendor,
            'name': name,
            'product_type': product_type,
            'url': href,
            'image_url': image_url,
        }

        print(f"  Vendor: {vendor} | Name: {name} | Type: {product_type}")

        # Variants
        combinations = _extract_combinations(soup)

        if not combinations:
            print("  ⚠️ Aucune variation trouvée")
            return [{**base, 'variation': 'Standard', 'prix_ht': 0, 'ean': 'N/A'}]

        print(f"  📦 {len(combinations)} variation(s) trouvée(s)")
        products = []
        for variant in combinations.values():
            products.append({
                **base,
                'variation': variant.get('full_name', 'Standard'),
                'prix_ht': variant.get('lowest_price_tax_incl', 0),
                'ean': variant.get('ean13', 'N/A'),
            })
        return products

    finally:
        tab.close()

# ─── Public entrypoint ────────────────────────────────────────────────────────

def scrape(url: str):
    connection = _connect_db()
    if not connection:
        print("❌ Impossible de continuer sans connexion DB")
        return None

    try:
        scrap_reference_id = _create_scrap_reference(connection, url)
        if not scrap_reference_id:
            return None

        with sync_playwright() as p:
            browser = p.chromium.launch(
                channel="chrome",
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-gpu",
                    "--disable-web-security",
                ]
            )
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                viewport={"width": 920, "height": 900}
            )

            # Page d'accueil d'abord pour gérer les banners cookies sur le domaine
            home = context.new_page()
            home.goto(BASE_URL)
            home.wait_for_timeout(3000)

            for selector in [
                '.spm_close_button.spm_close_button_active.spm_icon-cancel-3',
                '#spm_receive_push_no_button',
            ]:
                try:
                    home.wait_for_selector(selector, timeout=8000)
                    home.click(selector)
                    print(f"✔ Banner fermé ({selector})")
                except Exception:
                    pass

            home.close()

            # Scraper directement la page produit
            products = _scrape_product_page(context, url)

            browser.close()

        saved = 0
        for prod in products:
            if _save_product(connection, prod, scrap_reference_id):
                saved += 1

        print(f"\n✅ {saved}/{len(products)} variation(s) sauvegardée(s)")
        return products

    finally:
        if connection and connection.is_connected():
            connection.close()
            print("🔌 Connexion MySQL fermée")