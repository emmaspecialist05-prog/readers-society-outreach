
import streamlit as st
from supabase import create_client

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
    for key in ["access_token", "refresh_token"]:
        if key in st.session_state:
            del st.session_state[key]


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
        current_user = None


# AUTHENTICATION
if current_user is None:

    st.subheader("Account")

    tab1, tab2 = st.tabs(["Sign in", "Create account"])

    with tab1:
        with st.form("login_form"):
            email = st.text_input("Email")
            password = st.text_input(
                "Password",
                type="password"
            )

            login = st.form_submit_button("Sign in")

        if login:
            try:
                result = supabase.auth.sign_in_with_password({
                    "email": email,
                    "password": password
                })

                if result.session:
                    save_session(result.session)
                    st.rerun()
                else:
                    st.error("Sign-in failed. Please try again.")

            except Exception:
                st.error("Sign-in failed. Check your email and password.")

    with tab2:
        with st.form("signup_form"):
            new_email = st.text_input("Email")
            new_password = st.text_input(
                "Password",
                type="password"
            )

            signup = st.form_submit_button("Create account")

        if signup:
            if len(new_password) < 6:
                st.error("Password must contain at least 6 characters.")
            else:
                try:
                    result = supabase.auth.sign_up({
                        "email": new_email,
                        "password": new_password
                    })

                    if result.session:
                        save_session(result.session)
                        st.success("Account created successfully!")
                        st.rerun()
                    else:
                        st.success(
                            "Account created. Verify your email, "
                            "then sign in."
                        )

                except Exception as e:
                    st.error(f"Account creation failed: {e}")

    st.stop()


# LOGGED-IN DASHBOARD
user_id = current_user.id

st.success("Database connected. You are signed in.")

if st.button("Sign out"):
    try:
        supabase.auth.sign_out()
    except Exception:
        pass

    clear_session()
    st.rerun()


st.divider()


# CREATE CAMPAIGN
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


# DISPLAY CAMPAIGNS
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
                campaign.get("platform_name")
                or campaign["platform_url"]
            ):

                st.write("Website:", campaign["platform_url"])
                st.write("Daily target:", campaign["daily_target"])
                st.write("Status:", campaign["status"])

    else:
        st.info("No campaigns saved yet.")

except Exception as e:
    st.error(f"Could not load campaigns: {e}")


st.divider()


# AUTHOR STATISTICS
st.subheader("Author statistics")

try:
    authors = (
        supabase.table("authors")
        .select("id, qualification_status, contact_status")
        .eq("owner_id", user_id)
        .execute()
    )

    records = authors.data or []

    col1, col2, col3 = st.columns(3)

    col1.metric("Authors discovered", len(records))

    col2.metric(
        "Qualified",
        sum(
            1 for author in records
            if author["qualification_status"] == "qualified"
        )
    )

    col3.metric(
        "Emails sent",
        sum(
            1 for author in records
            if author["contact_status"] == "sent"
        )
    )

except Exception as e:
    st.error(f"Could not load statistics: {e}")


st.divider()

st.caption(
    "Author discovery, research and email sending "
    "will be connected in the next development stages."
)
