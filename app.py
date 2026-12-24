import streamlit as st

st.set_page_config(
    page_title="Readers Society Outreach",
    page_icon="📚",
    layout="wide"
)

st.title("📚 Readers Society")
st.subheader("Author Outreach Dashboard")

st.info("Your outreach system is being prepared.")

platform_url = st.text_input(
    "Platform or website URL",
    placeholder="https://example.com"
)

daily_target = st.number_input(
    "Daily author target",
    min_value=1,
    max_value=500,
    value=5
)

col1, col2 = st.columns(2)

with col1:
    if st.button("Start Campaign"):
        if platform_url.startswith(("https://", "http://")):
            st.success("Campaign settings saved.")
        else:
            st.error("Enter a valid website URL.")

with col2:
    if st.button("Pause Campaign"):
        st.warning("Campaign paused.")

st.divider()
st.subheader("Campaign Statistics")

a, b, c = st.columns(3)
a.metric("Authors discovered", 0)
b.metric("Authors qualified", 0)
c.metric("Emails sent", 0)
