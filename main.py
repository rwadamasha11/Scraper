from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from scraper import scrape_leads, write_to_sheet

app = FastAPI(title="LeadScraperPro")
PASSWORD = "rwad123"

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.post("/run", response_class=HTMLResponse)
def run(
    request: Request,
    password: str = Form(...),
    city: str = Form(...),
    keywords: str = Form(...),
    limit: int = Form(...),
    sheet_url: str = Form(...),
):
    if password != PASSWORD:
        return HTMLResponse("<h2>Wrong password</h2>")

    kw_list = [k.strip() for k in keywords.split(",") if k.strip()]

    leads = scrape_leads(city, keywords, limit)
    write_to_sheet(sheet_url, leads)

    return HTMLResponse(f"<h2>Done!</h2><p>Added {len(leads)} leads.</p>")
