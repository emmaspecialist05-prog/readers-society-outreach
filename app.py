import re
import streamlit as st
import requests
import time
from datetime import datetime, timezone
from urllib.parse import urlparse
from supabase import create_client

st.set_page_config(
    page_title="Readers Society Outreach",
    page_icon="📚",
    layout="wide"
)

st.title("📚 Readers Society")
st.caption("Author Outreach Management Dashboard")

USER_AGENT = "ReadersSocietyResearch/1.0"
OPEN_LIBRARY_API = "https://openlibrary.org/search.json"
REQUEST_TIMEOUT = 30
RESULTS_PER_PAGE = 50
PAGES_PER_RUN = 3


# DATABASE CONNECTION
try:
    supabase = create_client(
        st.secrets["SUPABASE_URL"],
        st.secrets["SUPABASE_KEY"]
    )
except Exception as e:
    st.error(f"Database connection failed: {e}")
    st.stop()


# SESSION MANAGEMENT
def save_session(session):
    st.session_state.access_token = session.access_token
    st.session_state.refresh_token = session.refresh_token


def clear_session():
    st.session_state.pop("access_token", None)
    st.session_state.pop("refresh_token", None)


current_user = None

if (
    st.session_state.get("access_token")
    and st.session_state.get("refresh_token")
):
    try:
        supabase.auth.set_session(
            st.session_state.access_token,
            st.session_state.refresh_token
        )
        current_user = supabase.auth.get_user().user
        updated_session = supabase.auth.get_session()

        if updated_session:
            save_session(updated_session)

    except Exception:
        clear_session()


# AUTHENTICATION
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
                result = supabase.auth.sign_in_with_password({
                    "email": email.strip(),
                    "password": password
                })
                if result.session:
                    save_session(result.session)
                    st.rerun()
                else:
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
                result = supabase.auth.sign_up({
                    "email": new_email.strip(),
                    "password": new_password
                })
                if result.session:
                    save_session(result.session)
                    st.rerun()
                else:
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


# LOAD CAMPAIGNS
try:
    campaigns = (
        supabase.table("campaigns")
        .select("*")
        .eq("owner_id", user_id)
        .order("created_at", desc=True)
        .execute()
    ).data or []
except Exception as e:
    st.error(f"Campaign loading failed: {e}")
    campaigns = []

campaign_options = {
    c.get("platform_name") or c["platform_url"]: c["id"]
    for c in campaigns
}


# CAMPAIGNS
st.divider()
st.header("Campaigns")

with st.expander("Create a new campaign"):
    with st.form("campaign_form"):
        platform_url = st.text_input("Platform or website URL")
        platform_name = st.text_input("Platform name")
        daily_target = st.number_input(
            "Daily author target",
            min_value=1,
            max_value=500,
            value=5
        )
        submitted = st.form_submit_button("Save campaign")

    if submitted:
        clean_url = platform_url.strip()
        parsed = urlparse(clean_url)

        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            st.error("Enter a valid website URL.")
        else:
            try:
                supabase.table("campaigns").insert({
                    "platform_url": clean_url,
                    "platform_name": platform_name.strip(),
                    "daily_target": daily_target,
                    "owner_id": user_id,
                    "status": "paused"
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


# OPEN LIBRARY CONNECTOR
def search_open_library(page):
    params = {
        "q": "subject:mystery OR subject:thriller",
        "fields": "key,title,author_key,author_name,first_publish_year,subject",
        "limit": RESULTS_PER_PAGE,
        "page": page
    }

    response = requests.get(
        OPEN_LIBRARY_API,
        params=params,
        headers={"User-Agent": USER_AGENT},
        timeout=REQUEST_TIMEOUT
    )
    response.raise_for_status()
    return response.json()


def discover_open_library():
    authors_found = {}
    pages_checked = 0
    total_books_found = 0
    errors = []

    for page in range(1, PAGES_PER_RUN + 1):
        try:
            data = search_open_library(page)
            documents = data.get("docs", [])
            pages_checked += 1
            total_books_found += len(documents)

            for book in documents:
                names = book.get("author_name") or []
                keys = book.get("author_key") or []

                if not isinstance(names, list) or not isinstance(keys, list):
                    continue

                if not book.get("title") or not book.get("key"):
                    continue

                work_url = "https://openlibrary.org" + book["key"]
                subjects = book.get("subject") or []

                if not isinstance(subjects, list):
                    subjects = []

                for index, author_key in enumerate(keys):
                    if index >= len(names):
                        continue

                    author_name = str(names[index]).strip()

                    if not author_name or not str(author_key).startswith("OL"):
                        continue

                    author_url = (
                        "https://openlibrary.org/authors/" + str(author_key)
                    )

                    if author_key not in authors_found:
                        authors_found[author_key] = {
                            "name": author_name,
                            "profile_url": author_url,
                            "books": [],
                            "subjects": set(),
                            "work_urls": []
                        }

                    record = authors_found[author_key]

                    if book["title"] not in record["books"]:
                        record["books"].append(book["title"])

                    if work_url not in record["work_urls"]:
                        record["work_urls"].append(work_url)

                    for subject in subjects:
                        if isinstance(subject, str):
                            record["subjects"].add(subject)

            if page < PAGES_PER_RUN:
                time.sleep(1.2)

        except Exception as e:
            errors.append(f"Page {page}: {str(e)}")
            break

    return authors_found, pages_checked, total_books_found, errors


# AUTHOR RESEARCH CONNECTOR
def open_library_json(url):
    response = requests.get(
        url,
        headers={"User-Agent": USER_AGENT},
        timeout=REQUEST_TIMEOUT
    )
    response.raise_for_status()
    return response.json()


def clean_open_library_text(value):
    if isinstance(value, dict):
        value = value.get("value") or value.get("text") or ""
    if isinstance(value, list):
        value = "; ".join(str(item) for item in value if item)
    return str(value).strip() if value else ""


def research_open_library_author(author_record):
    research_data = author_record.get("research_data") or {}
    if not isinstance(research_data, dict):
        research_data = {}

    author_key = research_data.get("author_key")
    if not author_key:
        match = re.search(
            r"/authors/(OL[A-Za-z0-9]+)",
            author_record.get("profile_url") or ""
        )
        author_key = match.group(1) if match else None

    if not author_key:
        raise ValueError("Open Library author ID was not found.")

    author_data = open_library_json(
        f"https://openlibrary.org/authors/{author_key}.json"
    )

    biography = clean_open_library_text(author_data.get("bio"))
    author_links = author_data.get("links") or []
    if not isinstance(author_links, list):
        author_links = []

    descriptions = []
    work_urls = research_data.get("work_urls") or []
    if not isinstance(work_urls, list):
        work_urls = []

    for work_url in work_urls[:3]:
        match = re.search(r"/works/(OL[A-Za-z0-9]+)", str(work_url))
        if not match:
            continue

        work_key = match.group(1)
        try:
            work_data = open_library_json(
                f"https://openlibrary.org/works/{work_key}.json"
            )
            description = clean_open_library_text(
                work_data.get("description")
            )
            if description and description not in descriptions:
                descriptions.append(description)
            time.sleep(0.25)
        except Exception:
            continue

    research_data.update({
        "author_key": author_key,
        "author_links": author_links,
        "research_status": "completed",
        "research_source": f"https://openlibrary.org/authors/{author_key}.json",
        "researched_at": datetime.now(timezone.utc).isoformat()
    })

    update_data = {
        "research_data": research_data,
        "last_researched_at": datetime.now(timezone.utc).isoformat()
    }

    if biography:
        update_data["author_bio"] = biography

    if descriptions:
        update_data["book_descriptions"] = descriptions

    return update_data, bool(biography), len(descriptions)


# PLATFORM DISCOVERY
st.divider()
st.header("Automatic Platform Discovery")
st.write(
    "Enter a platform name or domain. "
    "The system will select its available connector."
)

with st.form("discovery_form"):
    platform_input = st.text_input(
        "Platform",
        placeholder="openlibrary.org"
    )

    discovery_campaign = st.selectbox(
        "Campaign",
        ["None"] + list(campaign_options.keys())
    )

    start_discovery = st.form_submit_button("Start discovery")


if start_discovery:
    platform = platform_input.strip().lower()
    platform = platform.replace("https://", "")
    platform = platform.replace("http://", "")
    platform = platform.split("/")[0].strip()

    if not platform:
        st.error("Enter a platform.")

    elif platform not in ("openlibrary.org", "www.openlibrary.org"):
        st.warning(
            "This platform does not have a connected "
            "discovery connector yet."
        )

    else:
        st.info("Connecting to Open Library...")

        with st.spinner("Searching books and identifying authors..."):
            (
                discovered_authors,
                pages_checked,
                books_found,
                errors
            ) = discover_open_library()

        saved_count = 0
        duplicate_count = 0
        skipped_count = 0

        selected_campaign_id = campaign_options.get(discovery_campaign)

        progress = st.progress(0)
        total = len(discovered_authors)

        for index, (author_key, author) in enumerate(discovered_authors.items()):
            try:
                existing = (
                    supabase.table("authors")
                    .select("id")
                    .eq("owner_id", user_id)
                    .eq("profile_url", author["profile_url"])
                    .limit(1)
                    .execute()
                ).data or []

                if existing:
                    duplicate_count += 1

                else:
                    books = author["books"][:20]
                    subjects = sorted(author["subjects"])[:50]

                    author_data = {
                        "owner_id": user_id,
                        "name": author["name"],
                        "profile_url": author["profile_url"],
                        "source_url": (
                            author["work_urls"][0]
                            if author["work_urls"]
                            else "https://openlibrary.org"
                        ),
                        "book_titles": books,
                        "book_descriptions": [],
                        "genres": subjects,
                        "author_bio": "",
                        "email": None,
                        "public_email": None,
                        "email_status": "unknown",
                        "qualification_status": "pending",
                        "qualification_reason": (
                            "Discovered through Open Library. "
                            "Further author research and qualification are required."
                        ),
                        "contact_status": "discovered",
                        "campaign_id": selected_campaign_id,
                        "research_data": {
                            "platform": "Open Library",
                            "author_key": author_key,
                            "work_urls": author["work_urls"][:20],
                            "subjects": subjects
                        }
                    }

                    supabase.table("authors").insert(author_data).execute()
                    saved_count += 1

            except Exception:
                skipped_count += 1

            if total:
                progress.progress((index + 1) / total)

        st.success("Discovery run completed!")

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Pages checked", pages_checked)
        col2.metric("Books found", books_found)
        col3.metric("Authors saved", saved_count)
        col4.metric("Duplicates", duplicate_count)

        if skipped_count:
            st.warning(f"{skipped_count} records could not be saved.")

        if errors:
            with st.expander("Discovery errors"):
                for error in errors:
                    st.write(error)

        if not discovered_authors:
            st.warning(
                "No authors were discovered. "
                "Check the API response or try again later."
            )


# AUTHOR RESEARCH
st.divider()
st.header("Author Research")
st.write(
    "Research saved Open Library authors for available biographies, "
    "book descriptions, and author links."
)

if st.button("Research up to 5 authors"):
    try:
        research_candidates = (
            supabase.table("authors")
            .select("*")
            .eq("owner_id", user_id)
            .order("created_at", desc=False)
            .execute()
        ).data or []

        pending_research = []
        for record in research_candidates:
            data = record.get("research_data") or {}
            if not isinstance(data, dict):
                data = {}

            profile = record.get("profile_url") or ""
            is_open_library = (
                "openlibrary.org/authors/" in profile
                or data.get("platform") == "Open Library"
            )
            already_researched = data.get("research_status") == "completed"

            if is_open_library and not already_researched:
                pending_research.append(record)

        if not pending_research:
            st.info("There are no pending Open Library authors to research.")
        else:
            batch = pending_research[:5]
            progress = st.progress(0)
            researched_count = 0
            biography_count = 0
            description_count = 0
            research_errors = []

            with st.spinner("Researching author records..."):
                for index, record in enumerate(batch):
                    try:
                        update_data, has_bio, description_total = (
                            research_open_library_author(record)
                        )

                        (
                            supabase.table("authors")
                            .update(update_data)
                            .eq("id", record["id"])
                            .eq("owner_id", user_id)
                            .execute()
                        )

                        researched_count += 1
                        if has_bio:
                            biography_count += 1
                        description_count += description_total

                    except Exception as e:
                        research_errors.append(
                            f"{record.get('name') or 'Unnamed author'}: {e}"
                        )

                    progress.progress((index + 1) / len(batch))

            st.success(f"Research completed for {researched_count} authors.")
            col1, col2, col3 = st.columns(3)
            col1.metric("Authors researched", researched_count)
            col2.metric("Biographies found", biography_count)
            col3.metric("Book descriptions found", description_count)

            if research_errors:
                with st.expander("Research errors"):
                    for error in research_errors:
                        st.write(error)

    except Exception as e:
        st.error(f"Author research failed: {e}")


# AUTHOR MANAGEMENT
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

    email_status = st.selectbox(
        "Email verification status",
        ["unverified", "verified", "invalid", "unknown"]
    )

    qualification_status = st.selectbox(
        "Qualification status",
        ["pending", "qualified", "disqualified"]
    )

    qualification_reason = st.text_area("Qualification reason")

    contact_status = st.selectbox(
        "Contact status",
        ["discovered", "researched", "ready", "sent", "replied", "skipped"]
    )

    selected_campaign = st.selectbox(
        "Campaign",
        ["None"] + list(campaign_options.keys()),
        key="manual_campaign"
    )

    save_author = st.form_submit_button("Save author")


if save_author:
    clean_name = author_name.strip()
    clean_profile = profile_url.strip()
    clean_source = source_url.strip()
    clean_email = public_email.strip().lower()
    clean_email_source = email_source_url.strip()

    if not clean_name:
        st.error("Author name is required.")

    elif clean_profile and (
        urlparse(clean_profile).scheme not in ("http", "https")
        or not urlparse(clean_profile).netloc
    ):
        st.error("Enter a valid author profile URL.")

    else:
        try:
            duplicate = None

            if clean_profile:
                result = (
                    supabase.table("authors")
                    .select("id")
                    .eq("profile_url", clean_profile)
                    .eq("owner_id", user_id)
                    .limit(1)
                    .execute()
                )

                duplicate = result.data[0] if result.data else None

            if duplicate:
                st.warning("This author profile already exists.")

            else:
                author_data = {
                    "owner_id": user_id,
                    "name": clean_name,
                    "profile_url": clean_profile or None,
                    "source_url": clean_source or None,
                    "book_titles": [
                        x.strip()
                        for x in book_titles.splitlines()
                        if x.strip()
                    ],
                    "book_descriptions": [
                        x.strip()
                        for x in book_descriptions.splitlines()
                        if x.strip()
                    ],
                    "genres": [
                        x.strip()
                        for x in author_genres.split(",")
                        if x.strip()
                    ],
                    "author_bio": author_bio.strip(),
                    "email": clean_email or None,
                    "public_email": clean_email or None,
                    "email_source": clean_email_source or None,
                    "email_source_url": clean_email_source or None,
                    "email_status": email_status,
                    "qualification_status": qualification_status,
                    "qualification_reason": qualification_reason.strip(),
                    "contact_status": contact_status,
                    "campaign_id": campaign_options.get(selected_campaign)
                }

                supabase.table("authors").insert(author_data).execute()
                st.success("Author saved successfully!")
                st.rerun()

        except Exception as e:
            st.error(f"Could not save author: {e}")


# AUTHOR DATABASE
st.divider()
st.subheader("Your author database")

search_term = st.text_input("Search authors")

filter_status = st.selectbox(
    "Filter by qualification",
    ["All", "pending", "qualified", "disqualified"]
)

try:
    authors = (
        supabase.table("authors")
        .select("*")
        .eq("owner_id", user_id)
        .order("created_at", desc=True)
        .execute()
    ).data or []

    if search_term.strip():
        term = search_term.strip().lower()

        authors = [
            author for author in authors
            if term in (author.get("name") or "").lower()
            or term in (author.get("email") or "").lower()
        ]

    if filter_status != "All":
        authors = [
            author for author in authors
            if author.get("qualification_status") == filter_status
        ]

    st.write(f"**{len(authors)} author records found**")

    for author in authors:
        with st.expander(author.get("name") or "Unnamed author"):
            st.write("Profile:", author.get("profile_url"))
            st.write("Email:", author.get("public_email"))
            st.write("Email status:", author.get("email_status"))
            st.write("Qualification:", author.get("qualification_status"))
            st.write("Contact status:", author.get("contact_status"))
            st.write("Biography:", author.get("author_bio"))
            st.write("Books:", author.get("book_titles"))
            st.write("Book descriptions:", author.get("book_descriptions"))
            research_data = author.get("research_data") or {}
            if isinstance(research_data, dict):
                st.write("Author links:", research_data.get("author_links") or [])
            st.write("Genres:", author.get("genres"))
            st.write("Source:", author.get("source_url"))

except Exception as e:
    st.error(f"Could not load authors: {e}")


# STATISTICS
st.divider()
st.subheader("Statistics")

try:
    all_authors = (
        supabase.table("authors")
        .select("id, qualification_status, contact_status")
        .eq("owner_id", user_id)
        .execute()
    ).data or []

    col1, col2, col3 = st.columns(3)

    col1.metric("Authors discovered", len(all_authors))

    col2.metric(
        "Qualified",
        sum(
            1 for author in all_authors
            if author.get("qualification_status") == "qualified"
        )
    )

    col3.metric(
        "Emails sent",
        sum(
            1 for author in all_authors
            if author.get("contact_status") == "sent"
        )
    )

except Exception as e:
    st.error(f"Statistics error: {e}")


st.divider()
st.caption(
    "Open Library discovery connector is active. "
    "Author biography and book-description research is available. "
    "Public professional email research, email verification, "
    "and automated outreach are not connected yet."
)
