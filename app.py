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

# GROQ INTERNET RESEARCH UI
st.divider()
st.header("Internet-wide Author Research (Groq)")
st.write("Searches public web results across author websites, blogs, publisher and agency pages, interviews, and publicly indexed social profiles. Emails are saved only when Groq returns an exact address, a source URL, and evidence containing that address. Results remain unverified until checked.")
if st.button("Search the internet for up to 5 authors"):
    try:
        if not st.secrets.get("GROQ_API_KEY", ""):
            st.error("Add GROQ_API_KEY to Streamlit Secrets first.")
        else:
            records = (supabase.table("authors").select("*").eq("owner_id", user_id)
                       .order("created_at", desc=False).execute()).data or []
            candidates = []
            today_utc = datetime.now(timezone.utc).date().isoformat()
            searches_today = 0
            for record in records:
                data = record.get("research_data") or {}
                if not isinstance(data, dict):
                    data = {}
                last_search = data.get("groq_web_search_at")
                if isinstance(last_search, str) and last_search.startswith(today_utc):
                    searches_today += 1
                has_email = bool(record.get("public_email") or record.get("email"))
                if not has_email and not last_search:
                    candidates.append(record)
            remaining_daily_budget = max(0, 90 - searches_today)
            batch = candidates[:min(5, remaining_daily_budget)]
            if remaining_daily_budget == 0:
                st.info("Today's safe Groq search allowance is used. The system will be ready again tomorrow (UTC).")
            elif not batch:
                st.info("No authors are waiting for their first internet-wide search. Existing records are not repeatedly searched automatically.")
            else:
                progress = st.progress(0)
                found_count = no_email = error_count = 0
                errors = []
                rate_limited = False
                for i, record in enumerate(batch):
                    try:
                        result = groq_web_search_author(record)
                        data = record.get("research_data") or {}
                        if not isinstance(data, dict):
                            data = {}
                        data["groq_web_search_at"] = datetime.now(timezone.utc).isoformat()
                        data["groq_web_search"] = {
                            "official_website": result.get("official_website"),
                            "social_profiles": result.get("social_profiles", []),
                            "other_sources": result.get("other_sources", []),
                            "notes": result.get("notes", ""),
                            "raw_response": result.get("raw_response", "")
                        }
                        update_payload = {"research_data": data,
                                          "last_researched_at": datetime.now(timezone.utc).isoformat()}
                        emails = result.get("emails", [])
                        if emails:
                            chosen = emails[0]
                            update_payload.update({
                                "email": chosen["email"], "public_email": chosen["email"],
                                "email_source": chosen["source_url"],
                                "email_source_url": chosen["source_url"],
                                "email_status": "unverified", "contact_status": "researched",
                                "research_notes": chosen["evidence"]
                            })
                            found_count += 1
                            data["groq_web_search"]["all_email_candidates"] = emails
                            update_payload["research_data"] = data
                        else:
                            no_email += 1
                        (supabase.table("authors").update(update_payload).eq("id", record["id"])
                         .eq("owner_id", user_id).execute())
                    except Exception as e:
                        error_count += 1
                        if getattr(e, "status_code", None) == 429:
                            rate_limited = True
                            errors.append("Groq rate limit reached. Search paused; try again after the limit resets.")
                            break
                        errors.append(f"{record.get('name')}: {e}")
                    progress.progress((i + 1) / len(batch))
                    time.sleep(1.5)
                st.success("Internet research batch completed.")
                if rate_limited:
                    st.warning("Groq's free rate limit was reached. The remaining authors were left untouched; retry later.")
                c1, c2, c3 = st.columns(3)
                c1.metric("Authors with email leads", found_count)
                c2.metric("No public email found", no_email)
                c3.metric("Search errors", error_count)
                st.warning("Groq search results are leads, not proof of deliverability. Review the source pages before contacting anyone. The free plan has daily request limits; the app does not upgrade or pay automatically.")
                if errors:
                    with st.expander("Search errors"):
                        st.write(errors)
    except Exception as e:
        st.error(f"Internet-wide research failed: {e}")

# AUTHOR QUALIFICATION ENGINE
# This is an evidence-completeness score, not a judgement of literary quality.
# Missing information stays pending; only explicit evidence should disqualify an author.
def qualify_author_record(record):
    data = record.get("research_data") or {}
    if not isinstance(data, dict):
        data = {}

    books = record.get("book_titles") or []
    descriptions = record.get("book_descriptions") or []
    genres = record.get("genres") or []
    bio = (record.get("author_bio") or "").strip()
    profile_url = (record.get("profile_url") or "").strip()
    source_url = (record.get("source_url") or "").strip()
    email = (record.get("public_email") or record.get("email") or "").strip()
    author_links = data.get("author_links") or []
    web_research = data.get("groq_web_search") or {}
    social_profiles = web_research.get("social_profiles") or [] if isinstance(web_research, dict) else []
    official_website = web_research.get("official_website") if isinstance(web_research, dict) else None

    score = 0
    reasons = []
    missing = []

    if books:
        score += 25
        reasons.append("At least one book title is recorded (+25).")
    else:
        missing.append("published book title")

    if descriptions:
        score += 10
        reasons.append("Book description or synopsis is available (+10).")

    if bio:
        score += 15
        reasons.append("Author biography is available (+15).")
    else:
        missing.append("author biography")

    if genres:
        score += 15
        reasons.append("Genre or subject information is available (+15).")
    else:
        missing.append("genre or subject")

    if profile_url:
        score += 10
        reasons.append("Author profile URL is recorded (+10).")
    else:
        missing.append("author profile")

    if source_url:
        score += 10
        reasons.append("Discovery source is recorded (+10).")

    if author_links or social_profiles or official_website:
        score += 10
        reasons.append("An author website or public profile link is available (+10).")

    if email:
        score += 5
        reasons.append("A public contact email lead is recorded (+5; not deliverability-verified).")

    # Do not treat missing data as proof that an author is unsuitable.
    required_evidence_present = bool(books and genres and (profile_url or source_url))
    if required_evidence_present and score >= 50:
        status = "qualified"
        conclusion = "Meets the current evidence-based minimum for a Readers Society author invitation. Human review is still required."
    else:
        status = "pending"
        conclusion = "Not enough public information to qualify confidently. Gather the missing details before deciding."

    reason = " ".join(reasons)
    if missing:
        reason += " Missing: " + ", ".join(missing) + "."
    reason += " " + conclusion
    return {
        "qualification_status": status,
        "qualification_score": score,
        "qualification_reason": reason[:2000],
        "research_notes": (record.get("research_notes") or "")[:2000]
    }

st.divider()
st.header("Author Qualification")
st.write("Scores the evidence available for each author. Missing information remains pending; the system does not label an author unsuitable merely because details are missing.")
recheck_all = st.checkbox("Re-evaluate authors already marked qualified", value=False)
if st.button("Qualify up to 25 authors"):
    try:
        records = (supabase.table("authors").select("*").eq("owner_id", user_id)
                   .order("created_at", desc=False).execute()).data or []
        if recheck_all:
            candidates = [r for r in records if r.get("qualification_status") != "disqualified"]
        else:
            candidates = [r for r in records if r.get("qualification_status") in (None, "", "pending")]
        batch = candidates[:25]
        if not batch:
            st.info("There are no authors waiting for qualification.")
        else:
            progress = st.progress(0)
            qualified_count = pending_count = failed_count = 0
            failures = []
            for i, record in enumerate(batch):
                try:
                    result = qualify_author_record(record)
                    (supabase.table("authors").update(result).eq("id", record["id"])
                     .eq("owner_id", user_id).execute())
                    if result["qualification_status"] == "qualified":
                        qualified_count += 1
                    else:
                        pending_count += 1
                except Exception as e:
                    failed_count += 1
                    failures.append(f"{record.get('name')}: {e}")
                progress.progress((i + 1) / len(batch))
            st.success("Qualification run finished.")
            c1, c2, c3 = st.columns(3)
            c1.metric("Qualified", qualified_count)
            c2.metric("Still pending", pending_count)
            c3.metric("Errors", failed_count)
            if failures:
                with st.expander("Qualification errors"):
                    st.write(failures)
    except Exception as e:
        st.error(f"Qualification failed: {e}")

# AUTHOR INVITATION GENERATOR
# Drafts are saved inside authors.research_data to avoid requiring a database migration.
def generate_author_invitation(record):
    api_key = st.secrets.get("GROQ_API_KEY", "")
    if not api_key:
        raise ValueError("GROQ_API_KEY is missing from Streamlit Secrets.")

    books = record.get("book_titles") or []
    descriptions = record.get("book_descriptions") or []
    genres = record.get("genres") or []
    bio = (record.get("author_bio") or "")[:1800]
    data = record.get("research_data") or {}
    web_data = data.get("groq_web_search") or {} if isinstance(data, dict) else {}
    website = web_data.get("official_website") if isinstance(web_data, dict) else None

    prompt = f"""Write a warm, professional, individually personalised invitation from Emmanuel to an author for Readers Society, a proposed virtual author spotlight and reader discussion.

AUTHOR FACTS (use only what is supplied; never invent details):
Name: {record.get('name') or 'Author'}
Books: {', '.join(str(x) for x in books[:5]) or 'Not available'}
Genres: {', '.join(str(x) for x in genres[:5]) or 'Not available'}
Biography: {bio or 'Not available'}
Book descriptions: {' | '.join(str(x)[:500] for x in descriptions[:2]) or 'Not available'}
Official website: {website or 'Not available'}

Requirements:
- Return exactly two sections: SUBJECT: on one line, then MESSAGE: and the email body.
- Keep the email around 120-170 words.
- Mention one specific supplied book, genre, or genuine biographical detail naturally. If no specific detail is available, do not pretend to know their work.
- Explain that Readers Society is developing virtual author spotlight/discussion sessions where an author can introduce their work and speak with readers.
- Ask whether they would be interested in learning more; do not imply they have already been selected or booked.
- Do not invent a date, time, meeting platform, audience size, fee, payment, sales, reviews, or promotional guarantees.
- Do not claim to have read the book unless the supplied description gives enough detail to refer to it accurately.
- Tone: thoughtful, concise, human, non-pushy. No emojis, exaggerated praise, or generic flattery.
- Sign off: Best,\nEmmanuel A. Richard
"""
    client = Groq(api_key=api_key)
    response = client.chat.completions.create(
        model="openai/gpt-oss-20b",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.6,
        max_tokens=700
    )
    content = (response.choices[0].message.content or "").strip()
    if not content:
        raise ValueError("The AI returned an empty response. Please try again.")

    # Accept common heading variations instead of requiring exact uppercase labels.
    cleaned = content.replace("```text", "").replace("```markdown", "").replace("```", "").strip()
    subject_match = re.search(r"(?im)^\s*(?:\*\*)?(?:subject|email subject)\s*:?\s*(?:\*\*)?(.+?)\s*$", cleaned)
    message_match = re.search(r"(?im)^\s*(?:\*\*)?(?:message|email body|body)\s*:?\s*(?:\*\*)?\s*", cleaned)

    subject = subject_match.group(1).strip().strip("*\"'") if subject_match else ""
    if message_match:
        body = cleaned[message_match.end():].strip()
    elif subject_match:
        # If the model gives a subject but omits a MESSAGE heading, use the text after the subject line.
        body = cleaned[subject_match.end():].strip()
    else:
        # Some models ignore formatting instructions. Keep their email text and create a safe subject.
        body = cleaned

    body = re.sub(r"(?im)^\s*(?:subject|email subject)\s*:?\s*.*$", "", body).strip()
    body = re.sub(r"(?im)^\s*(?:message|email body|body)\s*:?\s*", "", body).strip()
    if not subject:
        first_book = str(books[0]).strip() if books else ""
        subject = f"An invitation to discuss {first_book}" if first_book else "Invitation to a Readers Society author discussion"
    if not body:
        raise ValueError("The AI response did not contain an invitation message. Please retry.")
    return {"subject": subject[:180], "body": body[:6000],
            "generated_at": datetime.now(timezone.utc).isoformat(), "status": "draft"}

st.divider()
st.header("Author Invitation Generator")
st.write("Create and save a personalised invitation draft for a qualified author. Review and edit it before contacting anyone; this tool does not send emails.")
try:
    qualified_authors = (supabase.table("authors").select("*").eq("owner_id", user_id)
                         .eq("qualification_status", "qualified").order("created_at", desc=True).execute()).data or []
    if not qualified_authors:
        st.info("No qualified authors yet. Run Author Qualification first.")
    else:
        author_choices = {f"{a.get('name') or 'Unnamed'} — {', '.join((a.get('book_titles') or [])[:1]) or 'No book title'}": a for a in qualified_authors}
        chosen_label = st.selectbox("Choose a qualified author", list(author_choices.keys()), key="invitation_author_choice")
        chosen_author = author_choices[chosen_label]
        st.caption("Contact email: " + str(chosen_author.get("public_email") or chosen_author.get("email") or "Not found"))
        current_data = chosen_author.get("research_data") or {}
        if not isinstance(current_data, dict):
            current_data = {}
        saved_draft = current_data.get("invitation_draft") or {}
        if st.button("Generate invitation draft", key="generate_invitation_draft"):
            try:
                with st.spinner("Writing a personalised invitation..."):
                    draft = generate_author_invitation(chosen_author)
                current_data["invitation_draft"] = draft
                (supabase.table("authors").update({"research_data": current_data})
                 .eq("id", chosen_author["id"]).eq("owner_id", user_id).execute())
                st.success("Invitation draft generated and saved.")
                st.rerun()
            except Exception as e:
                st.error(f"Could not generate the invitation: {e}")
        if saved_draft:
            st.text_input("Email subject", value=saved_draft.get("subject", ""), key=f"invitation_subject_edit_{chosen_author['id']}")
            edited_body = st.text_area("Invitation message", value=saved_draft.get("body", ""), height=260, key=f"invitation_body_edit_{chosen_author['id']}")
            if st.button("Save my edits", key="save_invitation_edits"):
                latest_data = chosen_author.get("research_data") or {}
                if not isinstance(latest_data, dict):
                    latest_data = {}
                latest_draft = latest_data.get("invitation_draft") or {}
                latest_draft.update({
                    "subject": st.session_state.get(f"invitation_subject_edit_{chosen_author['id']}", "").strip(),
                    "body": edited_body.strip(), "status": "draft",
                    "edited_at": datetime.now(timezone.utc).isoformat()
                })
                latest_data["invitation_draft"] = latest_draft
                (supabase.table("authors").update({"research_data": latest_data})
                 .eq("id", chosen_author["id"]).eq("owner_id", user_id).execute())
                st.success("Your edited draft has been saved.")
            st.caption("Saved as a draft only. No email has been sent.")
except Exception as e:
    st.error(f"Invitation generator could not load authors: {e}")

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
st.caption("Open Library discovery, Groq public-web research, evidence-based qualification, and saved invitation drafts are active. Email leads remain unverified. Automated outreach is not connected.")
