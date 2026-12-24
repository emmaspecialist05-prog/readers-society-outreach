
import streamlit as st
from supabase import create_client

st.set_page_config(
    page_title="Readers Society Outreach",
    page_icon="📚",
    layout="wide"
)

st.title("📚 Readers Society")
st.caption("Author Outreach Management Dashboard")

# Connect to Supabase
try:
    supabase = create_client(
        st.secrets["SUPABASE_URL"],
        st.secrets["SUPABASE_KEY"]
    )
except Exception as e:
    st.error(f"Database connection failed: {e}")
    st.stop()

# Session state
if "user" not in st.session_state:
    st.session_state.user = None

# Authentication
if st.session_state.user is None:
    st.subheader("Account")

    tab1, tab2 = st.tabs(["Sign in", "Create account"])

    with tab1:
        email = st.text_input("Email", key="login_email")
        password = st.text_input(
            "Password", type="password", key="login_password"
        )

        if st.button("Sign in"):
            try:
                result = supabase.auth.sign_in_with_password({
                    "email": email,
                    "password": password
                })
                st.session_state.user = result.user
                st.rerun()
            except Exception:
                st.error("Sign-in failed. Check your details.")

    with tab2:
        new_email = st.text_input("Email", key="signup_email")
        new_password = st.text_input(
            "Password", type="password", key="signup_password"
        )

        if st.button("Create account"):
            try:
                result = supabase.auth.sign_up({
                    "email": new_email,
                    "password": new_password
                })

                if result.user and result.session:
                    st.session_state.user = result.user
                    st.rerun()
                else:
                    st.success(
                        "Account created. Check your email to verify it, "
                        "then sign in."
                    )
            except Exception as e:
                st.error(f"Account creation failed: {e}")

    st.stop()

user_id = st.session_state.user.id

# Dashboard
st.success("Database connected. You are signed in.")

if st.button("Sign out"):
    supabase.auth.sign_out()
    st.session_state.user = None
    st.rerun()

st.divider()

st.subheader("Create campaign")

with st.form("campaign_form"):
    platform_url = st.text_input(
        "Platform or website URL",
        placeholder="https://example.com"
    )

    platform_name = st.text_input("Platform name")

    daily_target = st.number_input(
        "Daily author target",
        min_value=1,
        max_value=500,
        value=5
    )

    submitted = st.form_submit_button("Save campaign")

    if submitted:
        if not platform_url.startswith(("https://", "http://")):
            st.error("Enter a valid website URL.")
        else:
            try:
                supabase.table("campaigns").insert({
                    "platform_url": platform_url,
                    "platform_name": platform_name,
                    "daily_target": daily_target,
                    "owner_id": user_id,
                    "status": "paused"
                }).execute()

                st.success("Campaign saved successfully!")
            except Exception as e:
                st.error(f"Could not save campaign: {e}")

st.divider()

st.subheader("Your campaigns")

try:
    campaigns = (
        supabase.table("campaigns")
        .select("*")
        .eq("owner_id", user_id)
        .order("created_at", desc=True)
        .execute()
    )

    if campaigns.data:
        for campaign in campaigns.data:
            with st.expander(
                campaign.get("platform_name") or campaign["platform_url"]
            ):
                st.write("Website:", campaign["platform_url"])
                st.write("Daily target:", campaign["daily_target"])
                st.write("Status:", campaign["status"])
    else:
        st.info("No campaigns saved yet.")

except Exception as e:
    st.error(f"Could not load campaigns: {e}")

st.divider()

st.subheader("Author statistics")

try:
    authors = (
        supabase.table("authors")
        .select("id, qualification_status, contact_status")
        .eq("owner_id", user_id)
        .execute()
    )

    records = authors.data or []

    a, b, c = st.columns(3)
    a.metric("Authors discovered", len(records))
    b.metric(
        "Qualified",
        sum(1 for x in records if x["qualification_status"] == "qualified")
    )
    c.metric(
        "Emails sent",
        sum(1 for x in records if x["contact_status"] == "sent")
    )

except Exception as e:
    st.error(f"Could not load statistics: {e}")

st.caption("Author discovery and email sending are not connected yet.")
