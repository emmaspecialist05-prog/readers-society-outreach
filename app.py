import re
import time
import streamlit as st
import requests
from datetime import datetime, timezone
from urllib.parse import urlparse, urljoin
from urllib.robotparser import RobotFileParser
from bs4 import BeautifulSoup
from supabase import create_client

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
                return emails[0], source, checked, errors
            time.sleep(1)
        except requests.RequestException as e:
            errors.append(f"{website}: {e}")
    return None, None, checked, errors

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
                        "genres": subjects, "author_bio": "", "email": None, "public_email": None,
                        "email_status": "unknown", "qualification_status": "pending",
                        "qualification_reason": "Discovered through Open Library; further qualification required.",
                        "contact_status": "discovered", "campaign_id": campaign_id,
                        "research_data": {"platform": "Open Library", "author_key": key,
                                          "work_urls": author["work_urls"][:20], "subjects": subjects}
                    }
                    supabase.table("authors").insert(payload).execute()
                    saved += 1
            except Exception:
                skipped += 1
            if total:
                progress.progress((i + 1) / total)
        st.success("Discovery run completed!")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Pages checked", pages)
        c2.metric("Books found", books_found)
        c3.metric("Authors saved", saved)
        c4.metric("Duplicates", duplicates)
        if skipped:
            st.warning(f"{skipped} records could not be saved.")
        if errors:
            with st.expander("Discovery errors"):
                st.write(errors)

# AUTHOR RESEARCH
st.divider()
st.header("Author Research")
st.write("Retrieve available Open Library biographies, book descriptions, and author links.")
if st.button("Research up to 5 authors"):
    try:
        records = (supabase.table("authors").select("*").eq("owner_id", user_id)
                   .order("created_at", desc=False).execute()).data or []
        pending = []
        for record in records:
            data = record.get("research_data") or {}
            if not isinstance(data, dict):
                data = {}
            is_ol = "openlibrary.org/authors/" in (record.get("profile_url") or "") or data.get("platform") == "Open Library"
            if is_ol and data.get("research_status") != "completed":
                pending.append(record)
        if not pending:
            st.info("There are no pending Open Library authors to research.")
        else:
            batch = pending[:5]
            progress = st.progress(0)
            researched = bios = descriptions = 0
            research_errors = []
            with st.spinner("Researching author records..."):
                for i, record in enumerate(batch):
                    try:
                        update, has_bio, desc_count = research_open_library_author(record)
                        (supabase.table("authors").update(update).eq("id", record["id"])
                         .eq("owner_id", user_id).execute())
                        researched += 1
                        bios += int(has_bio)
                        descriptions += desc_count
                    except Exception as e:
                        research_errors.append(f"{record.get('name')}: {e}")
                    progress.progress((i + 1) / len(batch))
            st.success(f"Research completed for {researched} authors.")
            c1, c2, c3 = st.columns(3)
            c1.metric("Authors researched", researched)
            c2.metric("Biographies found", bios)
            c3.metric("Book descriptions found", descriptions)
            if research_errors:
                with st.expander("Research errors"):
                    st.write(research_errors)
    except Exception as e:
        st.error(f"Author research failed: {e}")

# PUBLIC EMAIL DISCOVERY UI
st.divider()
st.header("Public Professional Email Discovery")
st.write("Checks author-linked websites and their same-site contact/about pages. It saves only an email visibly published on the page and records the source URL. It does not guess addresses or send messages.")
if st.button("Find public emails for up to 5 authors"):
    try:
        records = (supabase.table("authors").select("*").eq("owner_id", user_id)
                   .order("created_at", desc=False).execute()).data or []
        candidates = [
            r for r in records
            if not (r.get("public_email") or r.get("email"))
            and author_website_urls(r)
        ][:5]
        if not candidates:
            st.info("No pending authors with linked external websites were found. Research author links first.")
        else:
            progress = st.progress(0)
            found_count = no_email = errors_count = 0
            detail_errors = []
            with st.spinner("Checking permitted public author pages..."):
                for i, record in enumerate(candidates):
                    try:
                        address, source, checked, errs = discover_author_public_email(record)
                        if address and source:
                            (supabase.table("authors").update({
                                "email": address, "public_email": address,
                                "email_source": source, "email_source_url": source,
                                "email_status": "unverified",
                                "contact_status": "researched"
                            }).eq("id", record["id"]).eq("owner_id", user_id).execute())
                            found_count += 1
                        else:
                            no_email += 1
                        detail_errors.extend(errs)
                    except Exception as e:
                        errors_count += 1
                        detail_errors.append(f"{record.get('name')}: {e}")
                    progress.progress((i + 1) / len(candidates))
                    time.sleep(1)
            c1, c2, c3 = st.columns(3)
            c1.metric("Public emails found", found_count)
            c2.metric("No email found", no_email)
            c3.metric("Errors", errors_count)
            st.info("Newly found addresses are marked UNVERIFIED. This feature checks whether an address is publicly displayed; it does not verify deliverability.")
            if detail_errors:
                with st.expander("Pages skipped or errors"):
                    for item in detail_errors[:50]:
                        st.write(item)
    except Exception as e:
        st.error(f"Email discovery failed: {e}")

# MANUAL AUTHOR MANAGEMENT
st.divider()
st.header("Author Management")
st.subheader("Add an author manually")
with st.form("author_form"):
    author_name = st.text_input("Author name")
    profile_url = st.text_input("Author profile URL")
    source_url = st.text_input("Discovery source URL")
    book_titles = st.text_area("Book titles (one per line)")
    book_descriptions = st.text_area("Book descriptions (one per line)")
    author_genres = st.text_input("Genres")
    author_bio = st.text_area("Author biography")
    public_email = st.text_input("Public professional email")
    email_source_url = st.text_input("Public email source URL")
    email_status = st.selectbox("Email verification status", ["unverified", "verified", "invalid", "unknown"])
    qualification_status = st.selectbox("Qualification status", ["pending", "qualified", "disqualified"])
    qualification_reason = st.text_area("Qualification reason")
    contact_status = st.selectbox("Contact status", ["discovered", "researched", "ready", "sent", "replied", "skipped"])
    selected_campaign = st.selectbox("Campaign", ["None"] + list(campaign_options.keys()), key="manual_campaign")
    save_author = st.form_submit_button("Save author")

if save_author:
    name = author_name.strip()
    profile = profile_url.strip()
    source = source_url.strip()
    email_value = public_email.strip().lower()
    email_source = email_source_url.strip()
    parsed = urlparse(profile) if profile else None
    if not name:
        st.error("Author name is required.")
    elif profile and (parsed.scheme not in ("http", "https") or not parsed.netloc):
        st.error("Enter a valid author profile URL.")
    else:
        try:
            duplicate = None
            if profile:
                result = (supabase.table("authors").select("id").eq("profile_url", profile)
                          .eq("owner_id", user_id).limit(1).execute())
                duplicate = result.data[0] if result.data else None
            if duplicate:
                st.warning("This author profile already exists.")
            else:
                payload = {
                    "owner_id": user_id, "name": name, "profile_url": profile or None,
                    "source_url": source or None,
                    "book_titles": [x.strip() for x in book_titles.splitlines() if x.strip()],
                    "book_descriptions": [x.strip() for x in book_descriptions.splitlines() if x.strip()],
                    "genres": [x.strip() for x in author_genres.split(",") if x.strip()],
                    "author_bio": author_bio.strip(), "email": email_value or None,
                    "public_email": email_value or None, "email_source": email_source or None,
                    "email_source_url": email_source or None, "email_status": email_status,
                    "qualification_status": qualification_status,
                    "qualification_reason": qualification_reason.strip(),
                    "contact_status": contact_status, "campaign_id": campaign_options.get(selected_campaign)
                }
                supabase.table("authors").insert(payload).execute()
                st.success("Author saved successfully!")
                st.rerun()
        except Exception as e:
            st.error(f"Could not save author: {e}")

# AUTHOR DATABASE
st.divider()
st.subheader("Your author database")
search_term = st.text_input("Search authors")
filter_status = st.selectbox("Filter by qualification", ["All", "pending", "qualified", "disqualified"])
try:
    authors = (supabase.table("authors").select("*").eq("owner_id", user_id)
               .order("created_at", desc=True).execute()).data or []
    if search_term.strip():
        term = search_term.strip().lower()
        authors = [a for a in authors if term in (a.get("name") or "").lower()
                   or term in (a.get("email") or "").lower()]
    if filter_status != "All":
        authors = [a for a in authors if a.get("qualification_status") == filter_status]
    st.write(f"**{len(authors)} author records found**")
    for author in authors:
        with st.expander(author.get("name") or "Unnamed author"):
            st.write("Profile:", author.get("profile_url"))
            st.write("Email:", author.get("public_email") or author.get("email"))
            st.write("Email status:", author.get("email_status"))
            st.write("Email source:", author.get("email_source_url") or author.get("email_source"))
            st.write("Qualification:", author.get("qualification_status"))
            st.write("Contact status:", author.get("contact_status"))
            st.write("Biography:", author.get("author_bio"))
            st.write("Books:", author.get("book_titles"))
            st.write("Book descriptions:", author.get("book_descriptions"))
            data = author.get("research_data") or {}
            if isinstance(data, dict):
                st.write("Author links:", data.get("author_links") or [])
            st.write("Genres:", author.get("genres"))
            st.write("Source:", author.get("source_url"))
except Exception as e:
    st.error(f"Could not load authors: {e}")

# STATISTICS
st.divider()
st.subheader("Statistics")
try:
    all_authors = (supabase.table("authors").select("id, qualification_status, contact_status")
                   .eq("owner_id", user_id).execute()).data or []
    c1, c2, c3 = st.columns(3)
    c1.metric("Authors discovered", len(all_authors))
    c2.metric("Qualified", sum(1 for a in all_authors if a.get("qualification_status") == "qualified"))
    c3.metric("Emails sent", sum(1 for a in all_authors if a.get("contact_status") == "sent"))
except Exception as e:
    st.error(f"Statistics error: {e}")

st.divider()
st.caption("Open Library discovery and author research are active. Public email discovery checks linked websites and contact pages where crawling is permitted. Addresses are marked unverified. Email verification and automated outreach are not connected.")
