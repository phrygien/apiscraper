# scrapers/primor.py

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

WEBSITE_ID = 10
BASE_URL = 'https://www.primor.eu'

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
        print(f"  ✅ Sauvegardé: {product_data.get('name', '')[:40]} "
              f"- {product_data.get('variation', '')} "
              f"- {product_data.get('prix_ht', '')}€ "
              f"- EAN: {product_data.get('ean', 'N/A')}")
        return True
    except Error as e:
        print(f"❌ Erreur sauvegarde produit: {e}")
        return False

# ─── Extraction ───────────────────────────────────────────────────────────────

def _extract_ean_from_datalayer(tab):
    """Extrait EAN et prix depuis le dataLayer JS."""
    return tab.evaluate("""
        () => {
            try {
                if (!window.dataLayer) return null;
                const ecom = window.dataLayer.find(d => d.ecommerce && d.ecommerce.items);
                if (!ecom) return null;
                const item = ecom.ecommerce.items[0];
                return { ean: item.ean || null, price: item.price || null };
            } catch(e) {
                return null;
            }
        }
    """)


def _scrape_product_page(context, url):
    """
    Ouvre la page produit dans un nouvel onglet et retourne
    une liste de dicts (un par variation) prêts à insérer.
    """
    tab = context.new_page()
    try:
        tab.goto(url, timeout=60000)
        tab.wait_for_load_state("networkidle")

        soup = BeautifulSoup(tab.content(), "html.parser")

        # Vendor & name
        h1 = soup.select_one("h1.page-title")
        vendor = h1.find("a").get_text(strip=True) if h1 and h1.find("a") else "N/A"
        name   = h1.find("span").get_text(strip=True) if h1 and h1.find("span") else "N/A"

        # Type
        h2 = soup.select_one("h2.text-sm")
        product_type = h2.get_text(strip=True) if h2 else "N/A"

        # Image
        img = tab.query_selector("picture img")
        image_url = img.get_attribute("src") if img else "N/A"

        print(f"  Vendor: {vendor} | Name: {name} | Type: {product_type}")

        # EAN + prix depuis dataLayer
        ean_data = _extract_ean_from_datalayer(tab)

        if ean_data:
            print(f"  ✔ EAN: {ean_data['ean']} | Prix: {ean_data['price']}€")
            return [{
                'vendor': vendor,
                'name': name,
                'product_type': product_type,
                'url': url,
                'image_url': image_url,
                'variation': '-',
                'prix_ht': ean_data.get('price') or 0,
                'ean': ean_data.get('ean') or '',
            }]

        print("  ❌ Aucun EAN trouvé dans dataLayer")
        return []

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
                args=["--no-sandbox", "--disable-dev-shm-usage"]
            )
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                viewport={"width": 920, "height": 900}
            )

            # Page d'accueil pour gérer les banners cookies/modals sur le domaine
            home = context.new_page()
            home.goto(BASE_URL)

            try:
                home.wait_for_selector(".ambar-btn-decline", timeout=8000)
                home.click(".ambar-btn-decline")
                print("✔ Cookies refusés")
            except Exception:
                pass

            try:
                home.wait_for_selector("button.link-text", timeout=8000)
                home.click("button:has-text('I want to continue in France')")
                print("✔ Modal langue fermée")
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