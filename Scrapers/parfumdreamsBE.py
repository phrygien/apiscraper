# scrapers/parfumdreams.py

import json
import mysql.connector
from mysql.connector import Error
from datetime import datetime
from urllib.parse import urljoin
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

WEBSITE_ID = 19
BASE_URL = 'https://www.parfumdreams.be'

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

        # Suppression doublon par EAN
        if product_data.get('ean'):
            cursor.execute(
                "DELETE FROM scraped_product WHERE web_site_id = %s AND ean = %s",
                (WEBSITE_ID, product_data['ean'])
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
                product_data.get('image_url', ''),
                product_data.get('ean', '')
            )
        )
        connection.commit()
        cursor.close()
        print(f"  ✅ Sauvegardé: {product_data.get('name', '')[:40]} "
              f"- {product_data.get('variation', '')[:20]} "
              f"- {product_data.get('prix_ht', '')}€ "
              f"- EAN: {product_data.get('ean', 'N/A')}")
        return True
    except Error as e:
        print(f"❌ Erreur sauvegarde produit: {e}")
        return False

# ─── Extraction ───────────────────────────────────────────────────────────────

def _extract_variants_from_ld_json(soup):
    """
    Extrait les variantes depuis les blocs JSON-LD (ProductGroup ou Product).
    Retourne une liste de dicts ou None si rien trouvé.
    """
    for block in soup.find_all("script", {"type": "application/ld+json"}):
        if not block.string:
            continue
        try:
            data = json.loads(block.string.strip())

            # Si c'est une liste, chercher ProductGroup ou Product avec hasVariant
            if isinstance(data, list):
                for item in data:
                    if item.get("@type") in ["ProductGroup", "Product"] and "hasVariant" in item:
                        data = item
                        break

            if not isinstance(data, dict) or "hasVariant" not in data:
                continue

            variants = []
            for var in data["hasVariant"]:
                ean = (
                    var.get("gtin13") or var.get("gtin12") or
                    var.get("gtin8") or var.get("gtin") or ''
                )
                size = var.get("size") or var.get("name") or ''

                image = var.get("image", "")
                if isinstance(image, list) and image:
                    image = image[0]

                offers = var.get("offers", {})
                if isinstance(offers, list) and offers:
                    offers = offers[0]

                price = (
                    offers.get("price") or
                    offers.get("priceSpecification", {}).get("price") or ''
                )
                variant_url = offers.get("url") or var.get("url") or ''

                variants.append({
                    'variation': size,
                    'prix_ht': price,
                    'image_url': image,
                    'url': variant_url,
                    'ean': ean,
                })

            if variants:
                print(f"  📦 {len(variants)} variante(s) JSON-LD trouvée(s)")
                return variants

        except Exception as e:
            print(f"  ⚠️ Erreur parsing JSON-LD: {e}")
            continue

    return None


def _scrape_product_page(context, url):
    """
    Ouvre la page produit dans un nouvel onglet et retourne
    une liste de dicts (un par variation) prêts à insérer.
    """
    tab = context.new_page()
    try:
        tab.goto(url, timeout=120000, wait_until="domcontentloaded")
        tab.wait_for_timeout(2000)

        soup = BeautifulSoup(tab.content(), "html.parser")

        # Infos de base
        vendor_elem = soup.select_one("h1.flex.flex-col span.font-bold")
        vendor = vendor_elem.get_text(strip=True) if vendor_elem else "N/A"

        name_elem = soup.select_one("h1.flex.flex-col span.text-2xl")
        name = name_elem.get_text(strip=True) if name_elem else "N/A"

        type_elem = soup.select_one('span.col-span-full > span.block.text-darkgraystrong.text-sm')
        product_type = type_elem.get_text(strip=True) if type_elem else "N/A"

        img_elem = soup.select_one('img.w-full.h-full.object-contain.object-center')
        product_image = img_elem["src"] if img_elem and img_elem.has_attr("src") else ""

        print(f"  Vendor: {vendor} | Name: {name} | Type: {product_type}")

        base = {
            'vendor': vendor,
            'name': name,
            'product_type': product_type,
            'image_url': product_image,
            'url': url,
        }

        # Variantes JSON-LD
        variants = _extract_variants_from_ld_json(soup)

        if variants:
            return [
                {
                    **base,
                    'variation': v['variation'],
                    'prix_ht': v['prix_ht'],
                    'image_url': v['image_url'] or product_image,
                    'url': v['url'] or url,
                    'ean': v['ean'],
                }
                for v in variants
            ]

        # Fallback — produit sans variante
        print("  ⚠️ Aucune variante JSON-LD trouvée — produit standard")
        return [{**base, 'variation': 'Standard', 'prix_ht': '0', 'ean': ''}]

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
                ]
            )
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                viewport={"width": 1280, "height": 900}
            )
            context.set_default_timeout(120000)
            context.set_default_navigation_timeout(120000)

            # Page d'accueil pour gérer le banner cookies sur le domaine
            home = context.new_page()
            home.goto(BASE_URL)
            try:
                home.wait_for_selector('[data-testid="uc-accept-all-button"]', timeout=8000)
                home.click('[data-testid="uc-accept-all-button"]')
                print("✔ Cookie banner fermé")
            except Exception:
                pass
            home.wait_for_timeout(2000)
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