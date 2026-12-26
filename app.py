import re
import json
import time
import streamlit as st
import requests
from datetime import datetime, timezone
from urllib.parse import urlparse, urljoin
from urllib.robotparser import RobotFileParser
from bs4 import BeautifulSoup
from supabase import create_client
from groq import Groq

st.set_page_config(page_title="Readers Society Outreach", page_icon="📚", layout="wide")
st.title("📚 Readers Society")
st.caption("Author Outreach Management Dashboard")

USER_AGENT = "ReadersSocietyResearch/1.0"
OPEN_LIBRARY_API = "https://openlibrary.org/search.json"
REQUEST_TIMEOUT = 25
RESULTS_PER_PAGE = 50
PAGES_PER_RUN = 3
EMAIL_RE = re.compile(r"(?i)(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])")
CONTACT_WORDS = ("contact", "about", "connect", "imprint", "representation")
SKIP_EMAILS = {"example@example.com", "name@example.com", "your@email.com"}

# DATABASE
try:
    supabase = create_client(st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_KEY"])
except Exception as e:
    st.error(f"Database connection failed: {e}")
    st.stop()

# AUTHENTICATION
def save_session(session):
    st.session_state.access_token = session.access_token
    st.session_state.refresh_token = session.refresh_token

def clear_session():
    st.session_state.pop("access_token", None)
    st.session_state.pop("refresh_token", None)

current_user = None
if st.session_state.get("access_token") and st.session_state.get("refresh_token"):
    try:
        supabase.auth.set_session(st.session_state.access_token, st.session_state.refresh_token)
        current_user = supabase.auth.get_user().user
        session = supabase.auth.get_session()
        if session:
            save_session(session)
    except Exception:
        clear_session()

if current_user is None:
    st.subheader("Account")
    tab1, tab2 = st.tabs(["Sign in", "Create account"])
    with tab1:
        with st.form("login_form"):
            email = st.text_input("Email")
            password = st.text_input("Password", type="password")
            login = st.form_submit_button("Sign in")
        if login:
            try:
                result = supabase.auth.sign_in_with_password({"email": email.strip(), "password": password})
                if result.session:
                    save_session(result.session)
                    st.rerun()
                st.error("Sign-in failed.")
            except Exception:
                st.error("Check your email and password.")
    with tab2:
        with st.form("signup_form"):
            new_email = st.text_input("Email")
            new_password = st.text_input("Password", type="password")
            signup = st.form_submit_button("Create account")
        if signup:
            try:
                result = supabase.auth.sign_up({"email": new_email.strip(), "password": new_password})
                if result.session:
                    save_session(result.session)
                    st.rerun()
                st.success("Verify your email, then sign in.")
            except Exception as e:
                st.error(f"Registration failed: {e}")
    st.stop()

user_id = current_user.id
st.success("Database connected. You are signed in.")
if st.button("Sign out"):
    try:
        supabase.auth.sign_out()
    except Exception:
        pass
    clear_session()
    st.rerun()

# CAMPAIGNS
try:
    campaigns = (supabase.table("campaigns").select("*").eq("owner_id", user_id)
                 .order("created_at", desc=True).execute()).data or []
except Exception as e:
    st.error(f"Campaign loading failed: {e}")
    campaigns = []
campaign_options = {c.get("platform_name") or c["platform_url"]: c["id"] for c in campaigns}

st.divider()
st.header("Campaigns")
with st.expander("Create a new campaign"):
    with st.form("campaign_form"):
        platform_url = st.text_input("Platform or website URL")
        platform_name = st.text_input("Platform name")
        daily_target = st.number_input("Daily author target", min_value=1, max_value=500, value=5)
        submitted = st.form_submit_button("Save campaign")
    if submitted:
        parsed = urlparse(platform_url.strip())
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            st.error("Enter a valid website URL.")
        else:
            try:
                supabase.table("campaigns").insert({
                    "platform_url": platform_url.strip(), "platform_name": platform_name.strip(),
                    "daily_target": daily_target, "owner_id": user_id, "status": "paused"
                }).execute()
                st.success("Campaign saved!")
                st.rerun()
            except Exception as e:
                st.error(f"Could not save campaign: {e}")
for campaign in campaigns:
    with st.expander(campaign.get("platform_name") or campaign["platform_url"]):
        st.write("Website:", campaign["platform_url"])
        st.write("Daily target:", campaign["daily_target"])
        st.write("Status:", campaign["status"])

# OPEN LIBRARY DISCOVERY
def search_open_library(page):
    response = requests.get(
        OPEN_LIBRARY_API,
        params={"q": "subject:mystery OR subject:thriller",
                "fields": "key,title,author_key,author_name,first_publish_year,subject",
                "limit": RESULTS_PER_PAGE, "page": page},
        headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT
    )
    response.raise_for_status()
    return response.json()

def discover_open_library():
    found, pages, books, errors = {}, 0, 0, []
    for page in range(1, PAGES_PER_RUN + 1):
        try:
            docs = search_open_library(page).get("docs", [])
            pages += 1
            books += len(docs)
            for book in docs:
                names, keys = book.get("author_name") or [], book.get("author_key") or []
                if not isinstance(names, list) or not isinstance(keys, list) or not book.get("key"):
                    continue
                work_url = "https://openlibrary.org" + book["key"]
                subjects = book.get("subject") or []
                for i, key in enumerate(keys):
                    if i >= len(names) or not str(key).startswith("OL"):
                        continue
                    name = str(names[i]).strip()
                    if not name:
                        continue
                    item = found.setdefault(key, {
                        "name": name, "profile_url": f"https://openlibrary.org/authors/{key}",
                        "books": [], "subjects": set(), "work_urls": []
                    })
                    if book.get("title") and book["title"] not in item["books"]:
                        item["books"].append(book["title"])
                    if work_url not in item["work_urls"]:
                        item["work_urls"].append(work_url)
                    if isinstance(subjects, list):
                        item["subjects"].update(x for x in subjects if isinstance(x, str))
            if page < PAGES_PER_RUN:
                time.sleep(1.2)
        except Exception as e:
            errors.append(f"Page {page}: {e}")
            break
    return found, pages, books, errors

def open_library_json(url):
    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT)
    r.raise_for_status()
    return r.json()

def clean_open_library_text(value):
    if isinstance(value, dict):
        value = value.get("value") or value.get("text") or ""
    if isinstance(value, list):
        value = "; ".join(str(x) for x in value if x)
    return str(value).strip() if value else ""

def research_open_library_author(record):
    data = record.get("research_data") or {}
    if not isinstance(data, dict):
        data = {}
    key = data.get("author_key")
    if not key:
        match = re.search(r"/authors/(OL[A-Za-z0-9]+)", record.get("profile_url") or "")
        key = match.group(1) if match else None
    if not key:
        raise ValueError("Open Library author ID was not found.")
    author = open_library_json(f"https://openlibrary.org/authors/{key}.json")
    bio = clean_open_library_text(author.get("bio"))
    links = author.get("links") or []
    if not isinstance(links, list):
        links = []
    descriptions = []
    for work_url in (data.get("work_urls") or [])[:3]:
        match = re.search(r"/works/(OL[A-Za-z0-9]+)", str(work_url))
        if not match:
            continue
        try:
            work = open_library_json(f"https://openlibrary.org/works/{match.group(1)}.json")
            description = clean_open_library_text(work.get("description"))
            if description and description not in descriptions:
                descriptions.append(description)
            time.sleep(0.25)
        except Exception:
            pass
    data.update({
        "author_key": key, "author_links": links, "research_status": "completed",
        "research_source": f"https://openlibrary.org/authors/{key}.json",
        "researched_at": datetime.now(timezone.utc).isoformat()
    })
    update = {"research_data": data, "last_researched_at": datetime.now(timezone.utc).isoformat()}
    if bio:
        update["author_bio"] = bio
    if descriptions:
        update["book_descriptions"] = descriptions
    return update, bool(bio), len(descriptions)

# PUBLIC EMAIL DISCOVERY
def normalize_http_url(value):
    value = str(value or "").strip()
    if not value:
        return None
    if value.startswith("//"):
        value = "https:" + value
    elif not re.match(r"^https?://", value, re.I):
        value = "https://" + value
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    if parsed.username or parsed.password:
        return None
    return value

def robots_permission(url):
    """Fail closed when robots.txt cannot be checked or disallows this page."""
    parsed = urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    try:
        response = requests.get(robots_url, headers={"User-Agent": USER_AGENT},
                                timeout=10, allow_redirects=True)
        if response.status_code >= 500 or response.status_code in (401, 403):
            return False
        parser = RobotFileParser()
        parser.set_url(robots_url)
        if response.status_code == 404:
            parser.parse([])
        elif response.ok and "html" not in response.headers.get("Content-Type", "").lower():
            parser.parse(response.text.splitlines())
        else:
            return False
        return parser.can_fetch(USER_AGENT, url)
    except requests.RequestException:
        return False

def fetch_public_page(url):
    if not robots_permission(url):
        return None, "Blocked by robots.txt or robots policy could not be checked."
    response = requests.get(url, headers={"User-Agent": USER_AGENT},
                            timeout=REQUEST_TIMEOUT, allow_redirects=True)
    response.raise_for_status()
    if "text/html" not in response.headers.get("Content-Type", "").lower():
        return None, "Not an HTML page."
    if len(response.content) > 2_000_000:
        return None, "Page exceeds the size limit."
    return response.text, None

def extract_public_emails(html):
    soup = BeautifulSoup(html, "html.parser")
    found = set()
    for link in soup.select('a[href^="mailto:"]'):
        address = link.get("href", "").split(":", 1)[1].split("?", 1)[0].strip()
        if EMAIL_RE.fullmatch(address):
            found.add(address.lower())
    for address in EMAIL_RE.findall(soup.get_text(" ", strip=True)):
        found.add(address.lower())
    return sorted(x for x in found if x not in SKIP_EMAILS and
                  not x.endswith((".png", ".jpg", ".jpeg", ".webp", ".svg")))

def find_contact_pages(base_url, html):
    soup = BeautifulSoup(html, "html.parser")
    base_host = urlparse(base_url).netloc.lower().removeprefix("www.")
    candidates = []
    for link in soup.find_all("a", href=True):
        label = (link.get_text(" ", strip=True) + " " + link["href"]).lower()
        if not any(word in label for word in CONTACT_WORDS):
            continue
        target = normalize_http_url(urljoin(base_url, link["href"]))
        if not target:
            continue
        host = urlparse(target).netloc.lower().removeprefix("www.")
        if host == base_host and target not in candidates:
            candidates.append(target)
        if len(candidates) >= 3:
            break
    return candidates

def author_website_urls(record):
    data = record.get("research_data") or {}
    links = data.get("author_links", []) if isinstance(data, dict) else []
    urls = []
    for item in links:
        if isinstance(item, dict):
            raw = item.get("url") or item.get("href")
        elif isinstance(item, str):
            raw = item
        else:
            raw = None
        url = normalize_http_url(raw)
        if url and "openlibrary.org" not in urlparse(url).netloc.lower():
            if url not in urls:
                urls.append(url)
    return urls[:2]

def discover_author_public_email(record):
    """Check only linked author websites and same-site contact/about pages."""
    errors = []
    checked = 0
    for website in author_website_urls(record):
        try:
            html, error = fetch_public_page(website)
            if error:
                errors.append(f"{website}: {error}")
                continue
            checked += 1
            emails = extract_public_emails(html)
            source = website
            if not emails:
                for contact_url in find_contact_pages(website, html):
                    time.sleep(1)
                    contact_html, contact_error = fetch_public_page(contact_url)
                    if contact_error:
                        errors.append(f"{contact_url}: {contact_error}")
                        continue
                    checked += 1
                    emails = extract_public_emails(contact_html)
                    if emails:
                        source = contact_url
                        break
            if emails:
                # Save one publicly displayed address, with its exact source page.
                return emails[0], source, checked, errors
            time.sleep(1)
        except requests.RequestException as e:
            errors.append(f"{website}: {e}")
    return None, None, checked, errors

# GROQ WEB SEARCH
# Browser search is available on Groq's GPT-OSS models. Results are treated as
# leads, not verified facts; every email must include a source URL and evidence.
def groq_web_search_author(record):
    api_key = st.secrets.get("GROQ_API_KEY", "")
    if not api_key:
        raise ValueError("GROQ_API_KEY is missing from Streamlit Secrets.")

    data = record.get("research_data") or {}
    if not isinstance(data, dict):
        data = {}
    books = record.get("book_titles") or []
    genres = record.get("genres") or []
    profile = record.get("profile_url") or ""
    source = record.get("source_url") or ""
    prompt = f"""Research this author using public web search. Search broadly across the open web:
- official author website and blog, contact/about pages
- publicly indexed Facebook, Instagram, LinkedIn, X and other social profile pages
- publisher, literary agency, author directory, interview, event and book pages
- search for the author's name with each book title and terms such as contact, email, agent, publisher.

Author: {record.get('name') or ''}
Known books: {', '.join(str(x) for x in books[:8])}
Genres: {', '.join(str(x) for x in genres[:8])}
Known profile: {profile}
Discovery source: {source}

Rules:
1. Only report an email if a public web page or search result explicitly displays that exact email as a professional contact.
2. Never guess or construct an email address.
3. Do not report private/personal contact details, and do not bypass logins, CAPTCHAs, paywalls or access controls.
4. Prefer the author's own website, agent, publisher or professional representative.
5. Include the exact source page URL and a short evidence quote containing the email.
6. If no email is explicitly visible, return email as null. Do not invent facts.
7. Return ONLY valid JSON, with this shape:
{{"author_confirmed": true, "official_website": null, "social_profiles": [], "emails": [{{"email":"name@example.com","source_url":"https://...","evidence":"...","contact_type":"author|agent|publisher|other"}}], "other_sources": [], "notes":"..."}}
Use an empty emails array if none is found. Do not use markdown fences."""

    client = Groq(api_key=api_key)
    response = client.chat.completions.create(
        model="openai/gpt-oss-20b",
        messages=[{"role": "user", "content": prompt}],
        temperature=1,
        max_completion_tokens=2200,
        reasoning_effort="low",
        tool_choice="required",
        tools=[{"type": "browser_search"}],
        stream=False
    )
    content = response.choices[0].message.content or ""
    match = re.search(r"\{.*\}", content, re.S)
    if not match:
        raise ValueError("Groq search returned no readable JSON result. See the raw result below.")
    result = json.loads(match.group(0))
    valid_emails = []
    for item in result.get("emails", []):
        if not isinstance(item, dict):
            continue
        address = str(item.get("email") or "").strip().lower()
        source_url = normalize_http_url(item.get("source_url"))
        evidence = str(item.get("evidence") or "").strip()
        if (EMAIL_RE.fullmatch(address) and address not in SKIP_EMAILS
                and source_url and address in evidence.lower()):
            valid_emails.append({
                "email": address, "source_url": source_url,
                "evidence": evidence[:500],
                "contact_type": str(item.get("contact_type") or "other")[:40]
            })
    result["emails"] = valid_emails
    result["raw_response"] = content[:12000]
    return result

# AUTOMATIC PLATFORM DISCOVERY
st.divider()
st.header("Automatic Platform Discovery")
st.write("Enter a platform name or domain. Only connected, permitted sources are supported.")
with st.form("discovery_form"):
    platform_input = st.text_input("Platform", placeholder="openlibrary.org")
    discovery_campaign = st.selectbox("Campaign", ["None"] + list(campaign_options.keys()))
    start_discovery = st.form_submit_button("Start discovery")

if start_discovery:
    platform = platform_input.strip().lower().replace("https://", "").replace("http://", "").split("/")[0]
    if not platform:
        st.error("Enter a platform.")
    elif platform not in ("openlibrary.org", "www.openlibrary.org"):
        st.warning("This platform does not have a connected discovery connector yet.")
    else:
        with st.spinner("Searching Open Library..."):
            discovered, pages, books_found, errors = discover_open_library()
        saved = duplicates = skipped = 0
        campaign_id = campaign_options.get(discovery_campaign)
        progress = st.progress(0)
        total = len(discovered)
        for i, (key, author) in enumerate(discovered.items()):
            try:
                existing = (supabase.table("authors").select("id").eq("owner_id", user_id)
                            .eq("profile_url", author["profile_url"]).limit(1).execute()).data or []
                if existing:
                    duplicates += 1
                else:
                    subjects = sorted(author["subjects"])[:50]
                    payload = {
                        "owner_id": user_id, "name": author["name"],
                        "profile_url": author["profile_url"],
                        "source_url": author["work_urls"][0] if author["work_urls"] else "https://openlibrary.org",
                        "book_titles": author["books"][:20], "book_descriptions": [],
                        "genres": subjects, "author_bio": "", "email": None, "public_email": N
