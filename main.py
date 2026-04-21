from fastapi import FastAPI
from pydantic import BaseModel
from Scrapers import dispatcher

app = FastAPI()

class ScrapRequest(BaseModel):
    site_id: int
    url_site: str

@app.get("/")
def read_root():
    return {"message": "Hello World"}

@app.post("/scrap")
def read_produit(data: ScrapRequest):
    result = dispatcher.scrape(data.site_id, data.url_site)
    return {"result" : result}