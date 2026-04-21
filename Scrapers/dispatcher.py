# scrapers/dispatcher.py

from Scrapers import delooxNL, delooxBE, Incenza, myorigine, parfumdo, parfumdreamsFR, parfumdreamsBE, parfumdreamsDE, pieperDE, primorES, profumoIT

def scrape(site_id: int, url: str):
    if site_id == 24:
        return delooxNL.scrape(url)
    elif site_id == 18:
        return delooxBE.scrape(url)
    elif site_id == 8:
        return Incenza.scrape(url)
    elif site_id == 2:
        return myorigine.scrape(url)
    elif site_id == 1:
        return parfumdo.scrape(url)
    elif site_id == 16:
        return parfumdreamsFR.scrape(url)
    elif site_id == 19:
        return parfumdreamsBE.scrape(url)
    elif site_id == 20:
        return parfumdreamsDE.scrape(url)
    elif site_id == 21:
        return pieperDE.scrape(url)
    elif site_id == 10:
        return primorES.scrape(url)
    elif site_id == 23:
        return profumoIT.scrape(url)
    else:
        raise ValueError("Site non supporté")