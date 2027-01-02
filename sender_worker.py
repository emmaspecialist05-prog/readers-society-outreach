
import os
import base64
import hashlib
import json
import requests

from email.message import EmailMessage
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from supabase import create_client

URL = os.environ["SUPABASE_URL"]
KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
ENC_KEY = os.environ["TOKEN_ENCRYPTION_KEY"]
OWNER_ID = os.environ["OWNER_USER_ID"]
CLIENT_ID = os.environ["GOOGLE_CLIENT_ID"]
CLIENT_SECRET = os.environ["GOOGLE_CLIENT_SECRET"]
RECIPIENT = os.environ["TEST_RECIPIENT"]

SENDER = "emmaspecialist1@gmail.com"
SENDER_NAME = "Emmanuel A. Richard"

db = create_client(URL, KEY)


def main():
    result = db.table("email_accounts").select(
        "email_address,encrypted_token_bundle"
    ).eq(
        "owner_id", OWNER_ID
    ).eq(
        "email_address", SENDER
    ).eq(
        "status", "connected"
    ).limit(1).execute()

    accounts = result.data

    if not accounts:
        print("ERROR: Test Gmail account not found.")
        return

    encrypted = base64.b64decode(
        accounts[0]["encrypted_token_bundle"]
    )

    key = hashlib.sha256(ENC_KEY.encode()).digest()

    try:
        decrypted = AESGCM(key).decrypt(
            encrypted[:12],
            encrypted[12:],
            None
        )
        tokens = json.loads(decrypted.decode())
    except Exception:
        print("ERROR: Token decryption failed.")
        return

    refresh_token = tokens.get("refresh_token")

    if not refresh_token:
        print("ERROR: Refresh token missing.")
        return

    response = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )

    if not response.ok:
        print("ERROR: Google token refresh failed:", response.status_code)
        return

    access_token = response.json().get("access_token")

    if not access_token:
        print("ERROR: Google returned no access token.")
        return

    message = EmailMessage()
    message["To"] = RECIPIENT
    message["From"] = f"{SENDER_NAME} <{SENDER}>"
    message["Subject"] = "Readers Society - Email Delivery Test"

    message.set_content(
        "Hello,\n\n"
        "This is a controlled email delivery test for the "
        "Readers Society author outreach system.\n\n"
        "The Gmail connection and sending process are being tested.\n\n"
        "Best,\n"
        "Emmanuel A. Richard\n"
        "Readers Society"
    )

    raw = base64.urlsafe_b64encode(
        message.as_bytes()
    ).decode().rstrip("=")

    send_response = requests.post(
        "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        json={"raw": raw},
        timeout=30,
    )

    if send_response.ok:
        print("TEST EMAIL SENT SUCCESSFULLY")
        print("Display name:", SENDER_NAME)
        print("From:", SENDER)
        print("To:", RECIPIENT)
        print("Gmail message ID:", send_response.json().get("id"))
    else:
        print("EMAIL SEND FAILED:", send_response.status_code)
        print("Google response:", send_response.text[:500])


if __name__ == "__main__":
    main()
