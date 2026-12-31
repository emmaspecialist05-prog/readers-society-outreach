import re
import json
import time
import streamlit as st
import requests
import pandas as pd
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

# GMAIL ACCOUNT CONNECTIONS
GMAIL_OAUTH_URL = "https://ofhcacjgoxpxydgznosm.supabase.co/functions/v1/gmail-oauth"
st.divider()
st.header("Gmail accounts")
st.write("Connect a Gmail account to Readers Society. You will approve access on Google's website.")

if st.button("Connect a Gmail account", type="primary", key="connect_gmail_account"):
    try:
        oauth_response = requests.post(
            GMAIL_OAUTH_URL,
            headers={
                "Authorization": f"Bearer {st.session_state.access_token}",
                "apikey": st.secrets["SUPABASE_KEY"],
                "Content-Type": "application/json",
            },
            json={},
            timeout=30,
        )
        if not oauth_response.ok:
            st.error("Could not start Google connection. Check the Gmail OAuth function configuration.")
        else:
            authorization_url = oauth_response.json().get("authorization_url")
            if authorization_url:
                st.link_button("Continue to Google to connect Gmail", authorization_url, type="primary")
                st.info("Open the Google link, choose the Gmail account, and approve access. Then return here and refresh the list.")
            else:
                st.error("The connection service did not return Google's authorization link.")
    except Exception as e:
        st.error(f"Could not contact the Gmail connection service: {e}")

col_refresh, col_note = st.columns([1, 3])
with col_refresh:
    refresh_accounts = st.button("Refresh account list", key="refresh_gmail_accounts")
try:
    account_rows = (
        supabase.table("email_accounts")
        .select("id,email_address,status,daily_limit,sent_today,last_sent_at,last_error,connected_at")
        .eq("owner_id", user_id)
        .order("connected_at", desc=True)
        .execute()
    ).data or []
    if account_rows:
        safe_accounts = [{
            "Gmail address": row.get("email_address", ""),
            "Status": row.get("status", "unknown"),
            "Daily limit": row.get("daily_limit", 0),
            "Sent today": row.get("sent_today", 0),
            "Connected": row.get("connected_at", ""),
            "Last error": row.get("last_error") or "—",
        } for row in account_rows]
        st.dataframe(pd.DataFrame(safe_accounts), use_container_width=True, hide_index=True)
        st.caption(f"{len(account_rows)} Gmail account(s) connected. Sending is not enabled by this dashboard update.")
    else:
        st.info("No Gmail accounts connected yet. Tap Connect a Gmail account to begin.")
except Exception as e:
    st.error(f"Could not load Gmail accounts: {e}")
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

# TEMPORARY BULK RESEARCH QUEUE
st.divider()
st.header("Bulk Author Research Queue")
st.write("Upload a CSV or Excel file containing author names and book titles. Research records are temporary and will be deleted after processing is completed.")

with st.expander("Required file format", expanded=True):
    st.write("Use two columns with these headings: `Author Name` and `Book Title`. Each row should contain one author and one book.")
    st.caption("You can upload thousands of rows. The system will queue them rather than trying to process everything at once.")

uploaded_file = st.file_uploader("Upload author list", type=["csv", "xlsx"], key="bulk_author_upload")
if uploaded_file is not None:
    try:
        if uploaded_file.name.lower().endswith(".csv"):
            try:
                input_df = pd.read_csv(uploaded_file, dtype=str, encoding="utf-8-sig").fillna("")
            except UnicodeDecodeError:
                uploaded_file.seek(0)
                input_df = pd.read_csv(uploaded_file, dtype=str, encoding="latin-1").fillna("")
        else:
            input_df = pd.read_excel(uploaded_file, dtype=str).fillna("")

        # Accept a few common heading variations without asking the user to rename columns.
        normalised_columns = {str(c).strip().lower().replace("_", " "): c for c in input_df.columns}
        author_column = next((normalised_columns[k] for k in ("author name", "author", "name") if k in normalised_columns), None)
        book_column = next((normalised_columns[k] for k in ("book title", "book", "title") if k in normalised_columns), None)

        if not author_column or not book_column:
            st.error("I couldn't identify both columns. Please use the headings Author Name and Book Title.")
        else:
            clean_df = input_df[[author_column, book_column]].copy()
            clean_df.columns = ["author_name", "book_title"]
            clean_df["author_name"] = clean_df["author_name"].astype(str).str.strip()
            clean_df["book_title"] = clean_df["book_title"].astype(str).str.strip()
            clean_df = clean_df[(clean_df.author_name != "") & (clean_df.book_title != "")]
            clean_df = clean_df.drop_duplicates(subset=["author_name", "book_title"])
            st.write(f"**{len(clean_df):,} valid, unique author/book entries found.**")
            st.dataframe(clean_df.head(10), use_container_width=True, hide_index=True)

            if len(clean_df) > 10000:
                st.error("This upload exceeds the 10,000-row limit. Split it into smaller files.")
            elif len(clean_df) == 0:
                st.warning("No complete author and book-title pairs were found.")
            elif st.button("Add this list to the research queue", type="primary", key="enqueue_author_file"):
                job_id = None
                try:
                    job_result = supabase.table("research_jobs").insert({
                        "owner_id": user_id,
                        "status": "queued",
                        "total_items": int(len(clean_df)),
                        "processed_items": 0,
                        "emails_found": 0,
                        "emails_sent": 0,
                        "errors": 0
                    }).execute()
                    if not job_result.data:
                        raise RuntimeError("The research job could not be created.")
                    job_id = job_result.data[0]["id"]

                    rows = [{
                        "job_id": job_id,
                        "author_name": row.author_name,
                        "book_title": row.book_title,
                        "status": "queued"
                    } for row in clean_df.itertuples(index=False)]

                    progress = st.progress(0)
                    for start in range(0, len(rows), 200):
                        chunk = rows[start:start + 200]
                        supabase.table("research_job_items").insert(chunk).execute()
                        progress.progress(min(1.0, (start + len(chunk)) / len(rows)))

                    st.success(f"Successfully queued {len(rows):,} author/book entries.")
                    st.info("The research worker is the next component. No emails have been researched or sent yet.")
                    st.rerun()
                except Exception:
                    if job_id:
                        try:
                            supabase.table("research_jobs").delete().eq("id", job_id).eq("owner_id", user_id).execute()
                        except Exception:
                            pass
                    raise
    except Exception as e:
        st.error(f"Could not read or queue this file: {e}")

st.divider()
st.header("Research Job History")
try:
    jobs = (supabase.table("research_jobs").select("*").eq("owner_id", user_id)
            .order("created_at", desc=True).limit(20).execute()).data or []
    if not jobs:
        st.info("No research jobs have been uploaded yet.")
    else:
        for job in jobs:
            with st.expander(f"Job {str(job['id'])[:8]} · {job.get('status', 'unknown').upper()}"):
                total = int(job.get("total_items") or 0)
                processed = int(job.get("processed_items") or 0)
                st.write(f"Progress: {processed:,} / {total:,}")
                st.progress(min(1.0, processed / total) if total else 0.0)
                a, b, c = st.columns(3)
                a.metric("Emails found", int(job.get("emails_found") or 0))
                b.metric("Emails sent", int(job.get("emails_sent") or 0))
                c.metric("Errors", int(job.get("errors") or 0))
                st.caption("Detailed author research is temporary. Completed jobs will retain only summary statistics.")
except Exception as e:
    st.error(f"Could not load research jobs: {e}")

st.divider()
st.caption("Current stage: bulk file upload and temporary queue. Research, email generation and sending workers are separate components and are not active yet.")
