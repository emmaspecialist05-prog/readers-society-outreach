
import os
import base64
import hashlib
import json
import requests

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from supabase import create_client

SUPABASE_URL = os.environ["SUPABASE_URL"]
SERVICE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
ENCRYPTION_SECRET = os.environ["TOKEN_ENCRYPTION_KEY"]
TEST_RECIPIENT = os.environ["TEST_RECIPIENT"].strip()

if not TEST_RECIPIENT:
    raise RuntimeError("TEST_RECIPIENT is required.")

supabase = create_client(SUPABASE_URL, SERVICE_KEY)


def decrypt_tokens(bundle):
    combined = base64.b64decode(bundle)
    iv = combined[:12]
    ciphertext = combined[12:]

    key = hashlib.sha256(ENCRYPTION_SECRET.encode()).digest()
    plaintext = AESGCM(key).decrypt(iv, ciphertext, None)

    return json.loads(plaintext.decode())


def main():
    jobs = supabase.table("research_jobs").select(
        "id,owner_id"
    ).execute().data

    for job in jobs:
        items = supabase.table("research_job_items").select(
            "id,email_subject,email_body"
        ).eq("job_id", job["id"]).eq(
            "status", "drafted"
        ).limit(1).execute().data

        if not items:
            continue

        item = items[0]
        owner_id = job["owner_id"]
        item_id = str(item["id"])

        if not item.get("email_subject") or not item.get("email_body"):
            continue

        existing = supabase.table("send_attempts").select(
            "id"
        ).eq("owner_id", owner_id).eq(
            "item_id", item_id
        ).execute().data

        if existing:
            continue

        accounts = supabase.table("email_accounts").select(
            "id,email_address,encrypted_token_bundle"
        ).eq("owner_id", owner_id).eq(
            "status", "connected"
        ).limit(1).execute().data

        if not accounts:
            continue

        account = accounts[0]

        tokens = decrypt_tokens(account["encrypted_token_bundle"])

        response = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": os.environ["GOOGLE_CLIENT_ID"],
                "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
                "refresh_token": tokens["refresh_token"],
                "grant_type": "refresh_token",
            },
            timeout=30,
        )
        response.raise_for_status()
        access_token = response.json()["access_token"]

        message = (
            f"To: {TEST_RECIPIENT}\r\n"
            f"Subject: [TEST] {item['email_subject']}\r\n"
            "MIME-Version: 1.0\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n\r\n"
            f"{item['email_body']}"
        )

        encoded = base64.urlsafe_b64encode(
            message.encode()
        ).decode()

        result = requests.post(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
            headers={
                "Authorization": f"Bearer {access_token}"
            },
            json={"raw": encoded},
            timeout=30,
        )
        result.raise_for_status()

        supabase.table("send_attempts").insert({
            "owner_id": owner_id,
            "item_id": item_id,
            "job_id": str(job["id"]),
            "account_id": str(account["id"]),
            "recipient_email": TEST_RECIPIENT,
            "subject": "[TEST] " + item["email_subject"],
            "status": "test_sent",
            "provider_message_id": result.json().get("id"),
        }).execute()

        print("One test email sent successfully.")
        return

    print("No eligible drafted invitation found.")


if __name__ == "__main__":
    main()
    
