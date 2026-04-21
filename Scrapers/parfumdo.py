# scrapers/parfumdo.py

import re
import mysql.connector
from mysql.connector import Error
from datetime import datetime
from playwright.sync_api import sync_playwright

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

WEBSITE_ID = 1
BASE_URL = 'https://www.parfumdo.com'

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

        # Supprimer l'ancien enregistrement avec le même EAN si présent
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
                product_data.get('type', 'N/A'),
                product_data.get('variation', 'Standard'),
                product_data.get('prix_ht', '0'),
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

def _clean_price(raw):
    """Nettoie une chaîne de prix vers un float string."""
    if not raw:
        return '0'
    return re.sub(r'[^\d.]', '', raw.replace(',', '.').replace('€', '').replace('$', '').strip())


def _scrape_product_page(context, url):
    """
    Ouvre la page produit dans un nouvel onglet et retourne
    une liste de dicts (un par variation) prêts à insérer.
    """
    tab = context.new_page()
    try:
        tab.goto(url, timeout=90000, wait_until="domcontentloaded")
        tab.wait_for_timeout(5000)

        # Vendor, name, type — fallback depuis la page produit si absent
        def _get_text(selector):
            try:
                elem = tab.query_selector(selector)
                return elem.inner_text().strip() if elem else ''
            except Exception:
                return ''

        vendor = _get_text('.page-heading-manuf-name.h1')
        name   = _get_text('.product-title')
        ptype  = _get_text('.sous-titre')

        # Image
        image_url = ''
        img = tab.query_selector('.mc-elem.is-current img')
        if img:
            image_url = img.get_attribute('src') or ''

        base = {
            'vendor': vendor,
            'name': name,
            'type': ptype,
            'url': url,
            'image_url': image_url,
        }

        products = []

        # ── Cas 1 : variations par texte (.attribute_radio) ──────────────────
        text_variations = tab.query_selector_all('.attribute_radio')
        text_variations = [
            v for v in text_variations
            if v.query_selector('.group_id.pdo-attribut-2')
        ]

        if text_variations:
            print(f"  📦 {len(text_variations)} variation(s) texte trouvée(s)")
            for variation in text_variations:
                try:
                    var_name  = variation.query_selector('.group_id.pdo-attribut-2').inner_text().strip()
                    var_price = _clean_price(
                        variation.query_selector('.lcac-price').get_attribute('content')
                        if variation.query_selector('.lcac-price') else ''
                    )
                    ean = tab.evaluate(
                        "el => el.querySelector('span.hidden')?.textContent.trim() ?? ''",
                        variation
                    )

                    products.append({
                        **base,
                        'variation': var_name,
                        'prix_ht': var_price,
                        'ean': ean or '',
                    })
                    print(f"    Variation: {var_name} | Prix: {var_price}€ | EAN: {ean}")
                except Exception as e:
                    print(f"    ⚠️ Erreur variation texte: {e}")
                    continue

        else:
            # ── Cas 2 : variations par couleur (.slick-slide) ─────────────────
            color_variations = tab.query_selector_all('.slick-slide')
            color_variations = [
                v for v in color_variations
                if v.query_selector('.color_pick')
            ]

            if color_variations:
                print(f"  🎨 {len(color_variations)} variation(s) couleur trouvée(s)")
                for variation in color_variations:
                    try:
                        color_pick = variation.query_selector('.color_pick')
                        var_name   = color_pick.get_attribute('data-name') or ''
                        var_price  = _clean_price(color_pick.get_attribute('data-price') or '')

                        products.append({
                            **base,
                            'variation': var_name,
                            'prix_ht': var_price,
                            'ean': '',
                        })
                        print(f"    Variation: {var_name} | Prix: {var_price}€")
                    except Exception as e:
                        print(f"    ⚠️ Erreur variation couleur: {e}")
                        continue

            else:
                # ── Cas 3 : produit sans variation ────────────────────────────
                price_elem = tab.query_selector('.lcac-price')
                prix_ht = _clean_price(
                    price_elem.get_attribute('content') if price_elem else ''
                )
                products.append({**base, 'variation': 'Standard', 'prix_ht': prix_ht, 'ean': ''})
                print(f"  📦 Produit unique | Prix: {prix_ht}€")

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
                viewport={"width": 1280, "height": 900}
            )

            # Page d'accueil pour gérer les banners cookies sur le domaine
            home = context.new_page()
            home.goto(BASE_URL)
            home.wait_for_timeout(4000)

            # Fermer le banner RGPD
            try:
                home.wait_for_selector('#e-rgpd-allRefused', timeout=8000)
                home.click('#e-rgpd-allRefused')
                print("✔ Cookie banner RGPD fermé")
            except Exception:
                pass

            # Fermer la popin notification
            try:
                home.wait_for_selector(
                    '.popin-center-middle-btn-close.btn-notifSimple-42-success.popin-generic-action-close.can-close-popin',
                    timeout=8000
                )
                home.click(
                    '.popin-center-middle-btn-close.btn-notifSimple-42-success.popin-generic-action-close.can-close-popin'
                )
                print("✔ Popin notification fermée")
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