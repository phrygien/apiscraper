# scrapers/pieper.py

import re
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

WEBSITE_ID = 21
BASE_URL = 'https://www.pieper.de'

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
        print(f"  ✅ Sauvegardé: {product_data.get('variation', '')} "
              f"- {product_data.get('prix_ht', '')}€ "
              f"- EAN: {product_data.get('ean', 'N/A')}")
        return True
    except Error as e:
        print(f"❌ Erreur sauvegarde produit: {e}")
        return False

# ─── Extraction ───────────────────────────────────────────────────────────────

def _extract_product_info(soup):
    """
    Extrait vendor, name, product_type depuis le HTML.
    Gère 3 structures différentes (product-name, h1 simple, fallback).
    """
    vendor = name = product_type = "N/A"

    try:
        # Structure 1 : h1.product-name (ex: Chanel)
        product_name_elem = soup.find("h1", class_="product-name")
        if product_name_elem:
            brand_span = product_name_elem.find("span", class_="brand-name")
            if brand_span:
                meta_brand = brand_span.find("meta", {"itemprop": "name"})
                if meta_brand:
                    vendor = meta_brand.get("content", "N/A")
                else:
                    inner = brand_span.find("span")
                    if inner:
                        vendor = inner.get_text(strip=True)

            line_span = product_name_elem.find("span", class_="line-name")
            if line_span:
                product_type = line_span.get_text(strip=True)

            real_span = product_name_elem.find("span", class_="real-name")
            if real_span:
                name = real_span.get_text(strip=True)

        # Structure 2 : h1 avec product--supplier-link (ex: Givenchy)
        if "N/A" in (vendor, name, product_type):
            h1 = soup.find("h1")
            if h1:
                supplier_link = h1.find("a", class_="product--supplier-link")
                if supplier_link:
                    label = supplier_link.find("span", class_="product--supplier-label")
                    if label:
                        vendor = label.get_text(strip=True)

                cat_span = h1.find("span", class_="product--category")
                if cat_span:
                    product_type = cat_span.get_text(strip=True)

                title_span = h1.find("span", class_="product--title")
                if title_span:
                    name = title_span.get_text(strip=True)

        # Structure 3 : fallback
        if vendor == "N/A":
            meta = soup.find("meta", {"name": "brand"})
            if meta:
                vendor = meta.get("content", "N/A")
            if vendor == "N/A":
                link = soup.find("a", class_="product--supplier-link")
                if link:
                    vendor = link.get_text(strip=True)

        if name == "N/A":
            elem = soup.find("h1", class_="product--title") or soup.find("span", class_="product--title")
            if elem:
                name = elem.get_text(strip=True)

        if product_type == "N/A":
            breadcrumb = soup.find("ul", class_="breadcrumb--list")
            if breadcrumb:
                items = breadcrumb.find_all("li", class_="breadcrumb--entry")
                if len(items) > 1:
                    product_type = items[-1].get_text(strip=True)
            if product_type == "N/A":
                cat = soup.find("span", class_="product--category")
                if cat:
                    product_type = cat.get_text(strip=True)

    except Exception as e:
        print(f"  ⚠️ Erreur extraction infos produit: {e}")

    return vendor.strip(), name.strip(), product_type.strip()


def _extract_gtin(html_content):
    """
    Extrait le GTIN/EAN depuis le HTML via 6 méthodes successives.
    """
    soup = BeautifulSoup(html_content, "html.parser")

    # 1. JSON-LD
    for script in soup.find_all("script", type="application/ld+json"):
        content = script.string
        if not content:
            continue
        content = re.sub(r'^<!--', '', content).strip()
        content = re.sub(r'-->$', '', content).strip()
        for pattern in [r'"gtin"\s*:\s*"(\d{13})"', r'"sku"\s*:\s*"(\d{13})"']:
            m = re.search(pattern, content)
            if m:
                return m.group(1)

    # 2. Meta tags
    for selector in [
        'meta[property="product:retailer_item_id"]',
        'meta[name="gtin"]',
        'meta[itemprop="gtin"]',
        'meta[itemprop="sku"]',
    ]:
        meta = soup.select_one(selector)
        if meta:
            val = re.sub(r'[\s\-]', '', meta.get('content', ''))
            if re.match(r'^\d{13}$', val):
                return val

    # 3. data-ordernumber
    for elem in soup.find_all(attrs={'data-ordernumber': True}):
        val = elem.get('data-ordernumber', '')
        if re.match(r'^\d{13}$', val):
            return val

    # 4. SKU span
    sku_li = soup.find("li", class_="base-info--entry entry--sku")
    if sku_li:
        span = sku_li.find("span", class_="entry--content")
        if span:
            val = span.get_text(strip=True)
            if re.match(r'^\d{13}$', val):
                return val

    # 5. dataLayer scripts
    for script in soup.find_all("script", string=re.compile(r"dataLayer\.push")):
        text = script.string or ''
        for pattern in [r'ecomm_prodid["\']?\s*:\s*["\']?(\d{13})', r'itemID["\']?\s*:\s*["\']?(\d{13})']:
            m = re.search(pattern, text)
            if m:
                return m.group(1)

    # 6. Texte brut
    for m in re.findall(r'\b(\d{13})\b', soup.get_text()):
        if re.match(r'^\d{13}$', m):
            return m

    return ""


def _extract_image(soup):
    """Extrait l'URL de l'image principale."""
    image_url = "N/A"
    media = soup.find("span", class_="image--media")
    img = media.find("img") if media else None
    if img:
        src = img.get("srcset") or img.get("src") or ""
        if src.startswith("//"):
            src = "https:" + src
        elif src.startswith("/"):
            src = BASE_URL + src
        else:
            src = src.split(",")[0].strip()
        image_url = src
    return image_url


def _scrape_product_page(context, url):
    """
    Ouvre la page produit, clique sur chaque variation activée dans un nouvel onglet
    pour récupérer son GTIN, et retourne une liste de dicts prêts à insérer.
    """
    tab = context.new_page()
    tab.set_default_timeout(20000)
    products = []

    try:
        print(f"  📄 Chargement: {url}")
        tab.goto(url, timeout=20000, wait_until="domcontentloaded")

        try:
            tab.wait_for_selector(".product--configurator, .product--price, h1", timeout=10000)
        except Exception:
            pass

        content = tab.content()
        soup = BeautifulSoup(content, "html.parser")

        vendor, name, product_type = _extract_product_info(soup)
        image_url = _extract_image(soup)

        print(f"  📝 {vendor} | {name} | {product_type}")

        # ── Variations ────────────────────────────────────────────────────────
        configurator = (
            soup.find("div", class_="product--configurator") or
            soup.find("div", class_="configurator--variant")
        )

        active_variations = []

        if configurator:
            for idx, option in enumerate(configurator.find_all("div", class_="variant--option")):
                try:
                    radio = option.find("input", type="radio", class_="option--input")
                    if not radio or radio.has_attr("disabled"):
                        continue

                    # Nom de la variation
                    label = option.find("label", class_="option--label")
                    if label:
                        name_span = label.find("span", class_="variant--option--name")
                        if name_span:
                            var_name = name_span.get_text(strip=True)
                        else:
                            amount = label.find("div", class_="amount")
                            var_name = amount.get_text(strip=True) if amount else radio.get("title", "")
                    else:
                        var_name = radio.get("title", "")

                    # Prix
                    price = 0.0
                    if label:
                        price_elem = (
                            label.find("span", class_="table-price--content") or
                            label.find("span", class_="price--content")
                        )
                        if price_elem:
                            m = re.search(r'(\d+[.,]?\d*)', price_elem.get_text(strip=True))
                            if m:
                                price = float(m.group(1).replace(",", "."))

                    active_variations.append({
                        'radio_id': radio.get('id', ''),
                        'variation_name': var_name,
                        'price': price,
                    })
                    print(f"    🔘 Variation activée: {var_name} - {price}€")

                except Exception as e:
                    print(f"    ⚠️ Erreur lecture variation: {e}")
                    continue

        # ── Traitement de chaque variation activée ────────────────────────────
        if active_variations:
            for i, var in enumerate(active_variations):
                var_tab = None
                try:
                    print(f"    📄 Variation {i+1}/{len(active_variations)}: {var['variation_name']}")

                    if not var['radio_id']:
                        continue

                    # Cliquer sur la variation pour obtenir l'URL
                    tab.evaluate(f'''
                        document.getElementById("{var['radio_id']}").click();
                        var e = new Event('change', {{ bubbles: true }});
                        document.getElementById("{var['radio_id']}").dispatchEvent(e);
                    ''')
                    tab.wait_for_timeout(3000)

                    click_url = tab.url

                    # Ouvrir dans un nouvel onglet pour extraire le GTIN
                    var_tab = context.new_page()
                    var_tab.set_default_timeout(20000)
                    var_tab.goto(click_url, timeout=20000, wait_until="domcontentloaded")
                    var_tab.wait_for_timeout(5000)

                    variation_url = var_tab.url
                    ean = _extract_gtin(var_tab.content())

                    # Fallback: numéro d'article dans l'URL
                    if not ean and "?number=" in variation_url:
                        article = variation_url.split("?number=")[-1].split("&")[0]
                        if re.match(r'^\d{13}$', article):
                            ean = article

                    print(f"      EAN: {ean or '⚠️ non trouvé'}")

                    products.append({
                        'vendor': vendor,
                        'name': name,
                        'product_type': product_type,
                        'variation': var['variation_name'],
                        'prix_ht': var['price'],
                        'url': variation_url,
                        'image_url': image_url,
                        'ean': ean
                    })

                    var_tab.close()
                    var_tab = None

                    # Revenir à la page principale pour la prochaine variation
                    tab.goto(url, timeout=20000, wait_until="domcontentloaded")
                    tab.wait_for_timeout(2000)
                    time.sleep(2)

                except Exception as e:
                    print(f"      ❌ Erreur: {e}")
                    products.append({
                        'vendor': vendor, 'name': name, 'product_type': product_type,
                        'variation': var['variation_name'], 'prix_ht': var['price'],
                        'url': url, 'image_url': image_url, 'ean': ''
                    })
                    if var_tab:
                        try:
                            var_tab.close()
                        except Exception:
                            pass

        # ── Produit simple (aucune variation) ─────────────────────────────────
        if not products:
            ean = _extract_gtin(content)

            price = 0.0
            price_elem = (
                soup.find("span", class_="price--content") or
                soup.find("span", class_="table-price--content")
            )
            if price_elem:
                m = re.search(r'(\d+[.,]?\d*)', price_elem.get_text(strip=True))
                if m:
                    price = float(m.group(1).replace(",", "."))

            products.append({
                'vendor': vendor, 'name': name, 'product_type': product_type,
                'variation': 'Standard', 'prix_ht': price,
                'url': url, 'image_url': image_url, 'ean': ean
            })
            print(f"  ℹ️ Produit simple | Prix: {price}€ | EAN: {ean or '⚠️ non trouvé'}")

        unique_eans = {p['ean'] for p in products if p['ean']}
        print(f"  📊 {len(products)} variation(s), {len(unique_eans)} EAN(s) unique(s)")
        return products

    except Exception as e:
        print(f"❌ Erreur scraping {url}: {e}")
        return []

    finally:
        try:
            tab.close()
        except Exception:
            pass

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
                args=['--disable-dev-shm-usage']
            )
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                viewport={"width": 1280, "height": 900},
                ignore_https_errors=True
            )
            context.set_default_timeout(30000)

            # Page d'accueil pour gérer le banner cookies sur le domaine
            home = context.new_page()
            home.goto(BASE_URL)
            try:
                home.wait_for_selector('button[data-testid="uc-accept-all-button"]', timeout=5000)
                home.click('button[data-testid="uc-accept-all-button"]')
                print("🍪 Cookies acceptés")
                time.sleep(1)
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