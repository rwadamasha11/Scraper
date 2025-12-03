import re
import time
import requests
import gspread
from urllib.parse import urljoin
from google.oauth2.service_account import Credentials
from bs4 import BeautifulSoup
from openai import OpenAI


# ------------------------------------
# CONFIG
# ------------------------------------
GOOGLE_API_KEY = "AIzaSyBbQtgfaAscZFSuAwzLrjREzY3QZUVkgb8"
OPENAI_API_KEY = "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"
SERVICE_ACCOUNT_FILE = "service_account.json"

client = OpenAI(api_key=OPENAI_API_KEY)


# ------------------------------------
# HELPERS
# ------------------------------------
def clean(v):
    if not v:
        return ""
    v = str(v).replace("\n", " ").replace("\r", " ")
    return re.sub(r"\s+", " ", v).strip()


EMAIL_REGEX = re.compile(
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    re.I
)


# ------------------------------------
# EMAIL SCRAPER
# ------------------------------------
def scrape_email(website):
    if not website or not website.startswith("http"):
        print("[EMAIL] No website.")
        return ""

    paths = ["", "/contact", "/about", "/contact-us"]

    for p in paths:
        try:
            html = requests.get(website.rstrip("/") + p, timeout=8).text
            emails = EMAIL_REGEX.findall(html)
            if emails:
                print(f"[EMAIL] Found email: {emails[0]}")
                return clean(emails[0])
        except:
            continue

    print("[EMAIL] No email found.")
    return ""


# ------------------------------------
# GPT ENRICHMENT
# ------------------------------------
def enrich(name, address):
    prompt = f"Describe this business in one clean short sentence:\n{name}\n{address}"

    try:
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1
        )
        text = clean(resp.choices[0].message.content)
        print(f"[GPT] Enrichment: {text}")
        return text
    except Exception as err:
        print("[GPT] Error:", err)
        return ""
    

# ------------------------------------
# GOOGLE — STABLE VERSION
# ------------------------------------
def geocode_city(city):
    print(f"[GEO] Geocoding city: {city}")
    url = "https://maps.googleapis.com/maps/api/geocode/json"
    params = {"address": city, "key": GOOGLE_API_KEY}
    r = requests.get(url, params=params).json()

    if not r.get("results"):
        print("[GEO] FAILED: No city results from Google!")
        return None

    loc = r["results"][0]["geometry"]["location"]
    print(f"[GEO] City resolved to: {loc['lat']}, {loc['lng']}")
    return loc["lat"], loc["lng"]


def google_search(keyword, city):
    coords = geocode_city(city)
    if not coords:
        print("[SEARCH] City failed → no coords.")
        return []

    lat, lng = coords

    url = "https://maps.googleapis.com/maps/api/place/nearbysearch/json"
    params = {
        "location": f"{lat},{lng}",
        "radius": 20000,
        "keyword": keyword,
        "key": GOOGLE_API_KEY
    }

    all_results = []
    print(f"[SEARCH] Searching for: '{keyword}' ...")

    while True:
        r = requests.get(url, params=params).json()
        res = r.get("results", [])
        print(f"[SEARCH] Found {len(res)} places in this page.")

        all_results.extend(res)

        if "next_page_token" not in r:
            break

        time.sleep(2)
        params = {"pagetoken": r["next_page_token"], "key": GOOGLE_API_KEY}

    print(f"[SEARCH] TOTAL for '{keyword}': {len(all_results)}")
    if len(all_results) > 0:
        print("[SEARCH] SAMPLE places:",
              [x.get("name") for x in all_results[:3]])

    return all_results


def google_details(place_id):
    url = "https://maps.googleapis.com/maps/api/place/details/json"
    params = {
        "place_id": place_id,
        "fields": "name,formatted_phone_number,website,formatted_address,url",
        "key": GOOGLE_API_KEY
    }
    r = requests.get(url, params=params).json()
    return r.get("result", {})


def scrape_leads(city, keywords, limit):
    leads = []

    # Fix: convert input string into a list of real keywords
    if isinstance(keywords, str):
        keywords = [kw.strip() for kw in keywords.split(",") if kw.strip()]

    print("[SCRAPER] Keywords to search:", keywords)

    for kw in keywords:

        print(f"[SCRAPER] Searching keyword: {kw}")
        results = google_search(kw, city)

        for r in results:
            if len(leads) >= limit:
                print(f"[SCRAPER] → FOUND {limit} NEW LEADS. STOPPING.")
                return leads

            pid = r.get("place_id")
            if not pid:
                continue

            details = google_details(pid)

            name = clean(details.get("name"))
            address = clean(details.get("formatted_address"))

            if not name:
                continue

            # Avoid duplicates: check name OR phone OR website
            phone = clean(details.get("formatted_phone_number"))
            website = clean(details.get("website"))

            unique_id = (name, phone, website)
            if any(l["name"] == name or 
                   l["phone"] == phone or 
                   l["website"] == website 
                   for l in leads):
                print(f"[SKIP] Local duplicate found: {name}")
                continue

            print(f"[NEW] {name} → scraping email + enrichment")

            email = scrape_email(website)
            enrichment = enrich(name, address)

            leads.append({
                "name": name,
                "phone": phone,
                "email": email,
                "website": website,
                "address": address,
                "enrichment": enrichment,
            })

            time.sleep(0.15)

    print(f"[SCRAPER] TOTAL NEW LEADS GENERATED: {len(leads)}")
    return leads




# ------------------------------------
# GOOGLE SHEETS WRITER
# ------------------------------------
def write_to_sheet(sheet_url, leads):
    print("[SHEET] Writing to Google Sheet...")

    creds = Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE,
        scopes=[
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive"
        ]
    )
    client = gspread.authorize(creds)

    sheet = client.open_by_url(sheet_url).sheet1

    # Read headers
    headers = sheet.row_values(1)

    # Ensure Lead-temp column exists
    if "Lead-temp" not in headers:
        print("[SHEET] Adding 'Lead-temp' column...")
        headers.append("Lead-temp")
        sheet.update("1:1", [headers])     # update header row

    # Build index mapping after update
    headers = sheet.row_values(1)
    lead_temp_col = headers.index("Lead-temp") + 1

    # Get existing names to prevent duplicates
    existing_rows = sheet.get_all_values()[1:]
    existing_names = {row[0] for row in existing_rows if row}

    print("[SHEET] Existing names:", existing_names)

    added = 0

    for l in leads:
        if l["name"] in existing_names:
            print(f"[SHEET] Duplicate skipped: {l['name']}")
            continue

        row_data = [
            l["name"],
            l["phone"],
            l["email"],
            l["website"],
            l["address"],
            l["enrichment"],
        ]

        # Append row first
        sheet.append_row(row_data)
        new_row_idx = len(sheet.get_all_values())

        # Set Lead-temp = "cold"
        sheet.update_cell(new_row_idx, lead_temp_col, "cold")

        print(f"[SHEET] Added lead '{l['name']}' with Lead-temp=cold")

        added += 1
        existing_names.add(l["name"])

    print(f"[SHEET] Added {added} new leads.")
    return added
