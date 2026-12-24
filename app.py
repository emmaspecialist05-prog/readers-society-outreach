
import streamlit as st
from supabase import create_client
from urllib.parse import urlparse

st.set_page_config(
    page_title="Readers Society Outreach",
    page_icon="📚",
    layout="wide"
)

st.title("📚 Readers Society")
st.caption("Author Outreach Management Dashboard")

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
    with st.expander(
        campaign.get("platform_name") or campaign["platform_url"]
    ):
        st.write("Website:", campaign["platform_url"])
        st.write("Daily target:", campaign["daily_target"])
        st.write("Status:", campaign["status"])


# AUTHOR MANAGEMENT
st.divider()
st.header("Author Management")
st.subheader("Add an author manually")

campaign_options = {
    c.get("platform_name") or c["platform_url"]: c["id"]
    for c in campaigns
}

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
        ["None"] + list(campaign_options.keys())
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
                        x.strip() for x in book_titles.splitlines()
                        if x.strip()
                    ],
                    "book_descriptions": [
                        x.strip() for x in book_descriptions.splitlines()
                        if x.strip()
                    ],
                    "genres": [
                        x.strip() for x in author_genres.split(",")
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

                supabase.table("authors").insert(
                    author_data
                ).execute()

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
            a for a in authors
            if term in (a.get("name") or "").lower()
            or term in (a.get("email") or "").lower()
        ]

    if filter_status != "All":
        authors = [
            a for a in authors
            if a.get("qualification_status") == filter_status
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

    a, b, c = st.columns(3)

    a.metric("Authors discovered", len(all_authors))

    b.metric(
        "Qualified",
        sum(1 for x in all_authors
            if x.get("qualification_status") == "qualified")
    )

    c.metric(
        "Emails sent",
        sum(1 for x in all_authors
            if x.get("contact_status") == "sent")
    )

except Exception as e:
    st.error(f"Statistics error: {e}")


st.divider()
st.caption(
    "Automated author discovery, research and email sending "
    "are not connected yet."
)
