"""
ECourts Cause List & Case Listing Fetcher
========================================

This script helps fetch court listings from https://services.ecourts.gov.in/ecourtindia_v6/
Features:
 1. Input case details (CNR OR Case Type, Number, Year).
 2. Check if the case is listed today or tomorrow.
 3. If listed, show its serial number and court name.
 4. Optionally, download the case PDF (if available).
 5. Download entire cause list for today on request.

Notes & limitations:
 - eCourts web pages often show a CAPTCHA for automated queries. This script uses Selenium to open a real browser
   and will prompt you to manually solve the CAPTCHA if one appears. After you (human) solve it the script continues.
 - Some district / high-court cause lists are hosted on district-specific sites or as PDF links; this script attempts to
   find PDF links and download them when available.
 - This is a best-effort, general-purpose script. eCourts site structure varies by state/court; further tailoring may be
   required for specific courts.

Requirements
------------
 - Python 3.8+
 - pip install -r requirements.txt

requirements.txt contents (suggested):
requests
beautifulsoup4
selenium
python-dateutil

Chromedriver / geckodriver required and must match the installed browser version.

Usage examples
--------------
# Check a CNR for today (interactive browser for captcha if any):
python ecourts_causelist_fetcher.py --cnr MHAU019999992015 --today

# Check a case by type/number/year for tomorrow and download case PDF if present:
python ecourts_causelist_fetcher.py --case_type "OS" --case_number 50 --case_year 2017 --tomorrow --download-pdf

# Download the entire cause list for a court for today (you will be asked to select court complex in browser):
python ecourts_causelist_fetcher.py --causelist --court "Any" --today --download-causelist

Outputs
-------
 - Console output with listing/serial and court name.
 - JSON files saved to ./output/ with timestamps.

Deadline: 20th October (your request). Please adapt court identifiers and selectors as needed for particular courts.

"""

import argparse
import json
import os
import time
from datetime import datetime, timedelta
from dateutil import parser as dateparser

import requests
from bs4 import BeautifulSoup

# Selenium imports
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.chrome.options import Options as ChromeOptions

OUTPUT_DIR = "output"
BASE_URL = "https://services.ecourts.gov.in/ecourtindia_v6/"
CAUSELIST_PAGE = BASE_URL + "?p=cause_list%2Findex"
CASestatus_PAGE = BASE_URL + "?p=casestatus%2Findex"

os.makedirs(OUTPUT_DIR, exist_ok=True)


def setup_driver(headless=False):
    opts = ChromeOptions()
    if headless:
        opts.add_argument("--headless=new")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--no-sandbox")
    # set user agent to mimic normal browser
    opts.add_argument("--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
                      " (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
    # You can customize the path to chromedriver if needed
    driver = webdriver.Chrome(options=opts)
    driver.set_window_size(1200, 900)
    return driver


def human_solve_captcha(driver):
    """If a captcha appears, this waits until user closes/solves it.
    We look for typical page elements that indicate the search results are ready.
    """
    print("If a CAPTCHA is shown in the browser, please solve it there. Waiting for completion...")
    # Wait until either a results element appears or user presses Enter in console
    try:
        WebDriverWait(driver, 300).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "#search-result, .case-list, .cause-list, table"))
        )
        print("Detected results on page — proceeding.")
    except Exception:
        input("Timed wait ended. Press Enter to continue anyway (or check browser and solve captcha).\n")


def search_by_cnr(cnr, when="today", download_pdf=False, headless=False):
    driver = setup_driver(headless=headless)
    try:
        driver.get(CASestatus_PAGE)
        time.sleep(1)
        # find CNR input box (the site might have many variants across states; adapt selectors as needed)
        try:
            cnr_input = driver.find_element(By.NAME, "cnr_no")
        except Exception:
            # fallback to other selectors
            cnr_input = driver.find_element(By.CSS_SELECTOR, "input[placeholder*='CNR'], input[id*='cnr']")
        cnr_input.clear()
        cnr_input.send_keys(cnr)

        # Many pages have a captcha - user must solve it.
        # Trigger the submit/search button
        try:
            search_btn = driver.find_element(By.CSS_SELECTOR, "button[type='submit'], input[type='submit']")
            search_btn.click()
        except Exception:
            # try JS submit
            driver.execute_script("document.forms[0].submit();")

        # Wait for results or prompt for human captcha solve
        human_solve_captcha(driver)

        # Parse results
        soup = BeautifulSoup(driver.page_source, "html.parser")
        # Best-effort: look for table rows containing case listings
        rows = soup.select(".case-list tr, table tr, .search-result tr")
        matches = []
        for r in rows:
            text = r.get_text(separator=" ", strip=True)
            if cnr in text:
                matches.append(text)

        # Also try dedicated CNR result panel
        cnr_panel = soup.select_one("#cnrsearchresult, .cnr-result")
        if cnr_panel:
            matches.append(cnr_panel.get_text(separator=" ", strip=True))

        # For listing date and court, try to extract 'Next Hearing Date' and 'Court' fields
        result = {
            "cnr": cnr,
            "found_matches": matches,
            "listed": False,
            "listings": [],
        }

        # Try to extract next hearing date(s)
        # This is heuristic parsing — different pages show different labels
        text_all = soup.get_text(separator="\n")
        if "Next Hearing Date" in text_all or "Next Hearing" in text_all:
            # naive parse
            lines = [l.strip() for l in text_all.splitlines() if l.strip()]
            for i, line in enumerate(lines):
                if "Next Hearing" in line or "Next Hearing Date" in line:
                    nh = lines[i+1] if i+1 < len(lines) else ""
                    try:
                        nd = dateparser.parse(nh, fuzzy=True)
                        result["listings"].append({"next_hearing_raw": nh, "next_hearing": nd.isoformat()})
                    except Exception:
                        result["listings"].append({"next_hearing_raw": nh})

        # Now attempt to see if any listing is today or tomorrow
        today = datetime.now().date()
        tomorrow = today + timedelta(days=1)
        for item in result["listings"]:
            if "next_hearing" in item:
                d = dateparser.parse(item["next_hearing"]).date()
                if d == today or d == tomorrow:
                    result["listed"] = True
                    item["is_today_or_tomorrow"] = True

        # Heuristic: search cause list snippets for 'Serial No' or 'Sr. No' or 'Court' near cnr
        for r in soup.select("div, p, td"):
            txt = r.get_text(separator=" ", strip=True)
            if cnr in txt:
                # try to find nearby serial/court
                parent = r.parent
                snippet = parent.get_text(separator=" ", strip=True)
                # naive extraction
                result["listings"].append({"snippet": snippet})

        # Optionally download PDF if a link present
        if download_pdf:
            pdf_links = soup.select("a[href$='.pdf']")
            for a in pdf_links:
                href = a.get('href')
                if href:
                    # absolute url if needed
                    if href.startswith("/"):
                        href = BASE_URL.rstrip("/") + href
                    filename = os.path.join(OUTPUT_DIR, f"{cnr}_casefile_{os.path.basename(href).split('?')[0]}")
                    try:
                        r = requests.get(href, timeout=30)
                        with open(filename, 'wb') as f:
                            f.write(r.content)
                        result.setdefault('downloaded_pdfs', []).append(filename)
                    except Exception as e:
                        result.setdefault('errors', []).append(str(e))

        # Save result
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        outpath = os.path.join(OUTPUT_DIR, f"cnr_search_{cnr}_{ts}.json")
        with open(outpath, 'w', encoding='utf-8') as fh:
            json.dump(result, fh, indent=2, ensure_ascii=False)

        print(json.dumps(result, indent=2, ensure_ascii=False))
        print(f"Saved output to {outpath}")

    finally:
        driver.quit()


def fetch_cause_list(court_complex=None, when='today', download_causelist=False, headless=False):
    """Open the cause list page and allow the user to select a court and date. Will try to parse displayed cause list.
    If download_causelist True, attempt to download found PDF links.
    """
    driver = setup_driver(headless=headless)
    try:
        driver.get(CAUSELIST_PAGE)
        time.sleep(1)
        human_solve_captcha(driver)

        soup = BeautifulSoup(driver.page_source, 'html.parser')
        # Try to find courts select / list
        courts = []
        for opt in soup.select('select#court_complex option'):
            val = opt.get('value')
            courts.append({'value': val, 'text': opt.get_text(strip=True)})

        if not courts:
            # fallback: look for links to courts
            for a in soup.select('a'):
                if 'court' in (a.get_text(' ', strip=True).lower()):
                    courts.append({'value': a.get('href'), 'text': a.get_text(strip=True)})

        chosen = None
        if court_complex:
            for c in courts:
                if court_complex.lower() in c['text'].lower() or (c['value'] and court_complex in str(c['value'])):
                    chosen = c
                    break
        if not chosen:
            print("Available courts (sample):")
            for i, c in enumerate(courts[:20]):
                print(i, c['text'])
            idx = input("Enter court index to fetch (or press Enter to cancel): ")
            if idx.strip() == '':
                print("Cancelled by user.")
                return
            try:
                chosen = courts[int(idx)]
            except Exception:
                print("Invalid selection.")
                return

        print(f"Fetching cause list for: {chosen['text']}")
        # If chosen.value is a link, navigate
        if str(chosen['value']).startswith('http'):
            driver.get(chosen['value'])
            human_solve_captcha(driver)

        # Optionally select date (today/tomorrow) via page controls
        # This is highly variable per court page; user may need to interact manually in browser
        if when in ('today','tomorrow'):
            print(f"Please ensure the page shows the cause list for {when}. You may need to interact with the calendar in the opened browser.")
            input("When the correct date is selected and cause list is visible, press Enter to continue...\n")

        soup = BeautifulSoup(driver.page_source, 'html.parser')
        # Extract cause list rows
        items = []
        # Many cause lists render as table rows
        for tr in soup.select('table tr'):
            cols = [td.get_text(strip=True) for td in tr.find_all(['td','th'])]
            if cols and any(c.strip() for c in cols):
                items.append(cols)

        # Also look for PDF links on page
        pdfs = []
        for a in soup.select('a[href$=".pdf"]'):
            href = a.get('href')
            if href and href.strip():
                if href.startswith('/'):
                    href = BASE_URL.rstrip('/') + href
                pdfs.append({'text': a.get_text(strip=True), 'href': href})

        result = {
            'court': chosen,
            'when': when,
            'num_rows': len(items),
            'rows': items,
            'pdfs': pdfs
        }

        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        outpath = os.path.join(OUTPUT_DIR, f"cause_list_{chosen['text'][:40].replace(' ','_')}_{ts}.json")
        with open(outpath, 'w', encoding='utf-8') as fh:
            json.dump(result, fh, indent=2, ensure_ascii=False)

        print(f"Parsed {len(items)} rows. Saved cause list to {outpath}")

        if download_causelist and pdfs:
            for p in pdfs:
                fname = os.path.join(OUTPUT_DIR, os.path.basename(p['href']).split('?')[0])
                try:
                    r = requests.get(p['href'], timeout=60)
                    with open(fname, 'wb') as fh:
                        fh.write(r.content)
                    print(f"Downloaded {fname}")
                except Exception as e:
                    print("Failed to download", p['href'], e)

    finally:
        driver.quit()


def main():
    parser = argparse.ArgumentParser(description='Fetch eCourts case listings and cause lists')
    group = parser.add_mutually_exclusive_group(required=False)
    group.add_argument('--cnr', help='CNR number to search')
    group.add_argument('--case_type', help='Case type (if not using CNR)')
    parser.add_argument('--case_number', type=str, help='Case number (if not using CNR)')
    parser.add_argument('--case_year', type=int, help='Case year (if not using CNR)')
    parser.add_argument('--today', action='store_true', help='Check for today')
    parser.add_argument('--tomorrow', action='store_true', help='Check for tomorrow')
    parser.add_argument('--download-pdf', action='store_true', help='Attempt to download PDFs found for the case')
    parser.add_argument('--causelist', action='store_true', help='Open cause list page to fetch entire cause list')
    parser.add_argument('--court', type=str, help='Optional court complex name to select')
    parser.add_argument('--download-causelist', action='store_true', help='Download PDF(s) from cause list page')
    parser.add_argument('--headless', action='store_true', help='Run browser in headless mode (captcha may block automation)')

    args = parser.parse_args()

    when = 'today'
    if args.tomorrow:
        when = 'tomorrow'

    if args.cnr:
        search_by_cnr(args.cnr, when=when, download_pdf=args.download_pdf, headless=args.headless)
    elif args.causelist:
        fetch_cause_list(court_complex=args.court, when=when, download_causelist=args.download_causelist, headless=args.headless)
    else:
        # Case by components
        if not (args.case_type and args.case_number and args.case_year):
            parser.print_help()
            return
        # Build a search query for case type/number/year — many pages allow searching by these fields, but selectors vary.
        # As a simple fallback, try searching case number on the case status page (enter fields manually in browser if needed)
        combined = f"{args.case_type} {args.case_number} {args.case_year}"
        print(f"Searching for case: {combined}")
        # Use the same flow as CNR search by loading the case status page and letting user enter the fields if necessary.
        driver = setup_driver(headless=args.headless)
        try:
            driver.get(CASestatus_PAGE)
            time.sleep(1)
            human_solve_captcha(driver)
            print("Page opened. Please enter the case type/number/year in the browser form if fields are different, then submit,\nthen press Enter here to continue parsing results.")
            input("Press Enter after submitting the form in the browser...\n")
            soup = BeautifulSoup(driver.page_source, 'html.parser')
            # Heuristics to find the case row
            rows = soup.select('table tr')
            matches = []
            for tr in rows:
                txt = tr.get_text(' ', strip=True)
                if str(args.case_number) in txt and str(args.case_year) in txt:
                    matches.append(txt)
            result = {
                'query': combined,
                'matches': matches
            }
            ts = datetime.now().strftime('%Y%m%d_%H%M%S')
            outpath = os.path.join(OUTPUT_DIR, f"case_search_{args.case_type}_{args.case_number}_{ts}.json")
            with open(outpath, 'w', encoding='utf-8') as fh:
                json.dump(result, fh, indent=2, ensure_ascii=False)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            print(f"Saved {outpath}")
        finally:
            driver.quit()


if __name__ == '__main__':
    main()
