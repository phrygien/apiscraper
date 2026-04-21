# scrapers/casadelprofumo.py

import re
import json
import time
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
#     'connection_timeout': 300,
#     'autocommit': True
# }

DB_CONFIG = {
    'host': '127.0.0.1',
    'user': 'hary',
    'password': 'hary@4Xg!9#Tz&Pq7',
    'database': 'benchmark_cosma',
    'connection_timeout': 300,
    'autocommit': True
}

WEBSITE_ID = 23
BASE_URL = 'https://www.casadelprofumo.it'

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
                product_data.get('image_url', 'N/A'),
                product_data.get('ean', '')
            )
        )
        connection.commit()
        cursor.close()
        print(f"  ✅ Sauvegardé: {product_data.get('variation', 'Standard')} "
              f"- {product_data.get('prix_ht', '')}€ "
              f"- EAN: {product_data.get('ean', 'N/A')}")
        return True
    except Error as e:
        print(f"❌ Erreur sauvegarde produit: {e}")
        return False

# ─── Extraction ───────────────────────────────────────────────────────────────

def _extract_ean(soup):
    """Extrait le GTIN/EAN depuis les blocs JSON-LD application/ld+json."""
    for script in soup.find_all("script", {"type": "application/ld+json"}):
        try:
            data = json.loads(script.string)
            if isinstance(data, dict) and data.get("@type") == "Product":
                gtin = (
                    data.get("gtin13") or data.get("gtin14") or
                    data.get("gtin") or data.get("sku")
                )
                if gtin:
                    return str(gtin)
        except Exception:
            continue
    return ""


def _scrape_product_page(context, url):
    """
    Ouvre la page produit dans un nouvel onglet et retourne
    une liste de dicts (un par variation) prêts à insérer.
    """
    tab = context.new_page()
    tab.set_default_timeout(20000)

    try:
        tab.goto(url, timeout=20000, wait_until="domcontentloaded")
        try:
            tab.wait_for_selector("span.product-producer-name, span.h1", timeout=10000)
        except Exception:
            pass
        tab.wait_for_timeout(1500)

        soup = BeautifulSoup(tab.content(), "html.parser")

        # Vendor
        vendor_elem = soup.select_one("span.product-producer-name a")
        vendor = vendor_elem.get_text(strip=True) if vendor_elem else "N/A"

        # Name
        h1 = soup.select_one("span.h1")
        name = h1.get_text(strip=True) if h1 else "N/A"

        # Type + variation (depuis span.h3 au format "Type - Variation")
        product_type = variation = "N/A"
        h3 = soup.select_one("span.h3")
        if h3:
            text = h3.get_text(strip=True)
            parts = text.split('-')
            product_type = parts[0].strip() if parts else "N/A"
            variation = parts[-1].strip() if len(parts) > 1 else "Standard"

        # Prix
        price = 0.0
        price_elem = soup.select_one('.product-price-block p.price')
        if price_elem:
            m = re.search(r"(\d+[.,]?\d*)", price_elem.get_text(strip=True))
            if m:
                price = float(m.group(1).replace(",", "."))

        # Image
        image_url = "N/A"
        img = tab.query_selector('a[data-rel="gallery"] img')
        if img:
            src = img.get_attribute("src") or ""
            if src.startswith("/"):
                src = BASE_URL + src
            image_url = src or "N/A"

        # EAN
        ean = _extract_ean(soup)

        print(f"  🏷️ {vendor} | {name[:40]} | {product_type} | {variation} | {price}€ | EAN: {ean}")

        return [{
            'vendor': vendor,
            'name': name,
            'product_type': product_type,
            'variation': variation,
            'prix_ht': price,
            'image_url': image_url,
            'url': url,
            'ean': ean,
        }]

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
            context.set_default_timeout(30000)
            context.set_default_navigation_timeout(45000)

            # Page d'accueil pour gérer les banners cookies/popups sur le domaine
            home = context.new_page()
            home.goto(BASE_URL, timeout=60000, wait_until="domcontentloaded")
            home.wait_for_timeout(2000)

            try:
                home.wait_for_selector('button[data-cookie-bar="simpleAccept"]', timeout=5000)
                home.click('button[data-cookie-bar="simpleAccept"]')
                print("🍪 Cookies acceptés")
                home.wait_for_timeout(1000)
            except Exception:
                pass

            try:
                home.wait_for_selector('.close_popup .close_button', timeout=5000)
                home.click('.close_popup .close_button')
                print("📋 Popup fermé")
                home.wait_for_timeout(1000)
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

        print(f"\n✅ {saved}/{len(products)} produit(s) sauvegardé(s)")
        return products

    finally:
        if connection and connection.is_connected():
            connection.close()
            print("🔌 Connexion MySQL fermée")