
import os
import base64
import hashlib
import json
import requests

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from supabase import create_client

URL = os.environ["SUPABASE_URL"]
KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
ENC_KEY = os.environ["TOKEN_ENCRYPTION_KEY"]
OWNER_ID = os.environ["OWNER_USER_ID"]
TEST_EMAIL = os.environ["TEST_RECIPIENT"]

if not TEST_EMAIL.strip():
    raise RuntimeError("Test recipient is missing.")

db = create_client(URL, KEY)


def decrypt_tokens(bundle):
    data = base64.b64decode(bundle)
    iv = data[:12]
    ciphertext = data[12:]
    key = hashlib.sha256(ENC_KEY.encode()).digest()
    plaintext = AESGCM(key).decrypt(iv, ciphertext, None)
    return json.loads(plaintext.decode())


def main():
    jobs = db.table("research_jobs").select(
        "id,owner_id"
    ).eq("owner_id", OWNER_ID).execute().data

    for job in jobs:
        items = db.table("research_job_items").select(
            "id,email_subject,email_body"
        ).eq("job_id", job["id"]).eq(
            "status", "drafted"
        ).limit(1).execute().data

        if not items:
            continue

        item = items[0]

        if not item.get("email_subject") or not item.get("email_body"):
            continue

        item_id = str(item["id"])

        accounts = db.table("email_accounts").select(
            "id,email_address,encrypted_token_bundle"
        ).eq("owner_id", OWNER_ID).eq(
            "status", "connected"
        ).limit(1).execute().data

        if not accounts:
            raise RuntimeError("No connected Gmail account.")

        account = accounts[0]

        # Claim the item before sending. The unique database
        # constraint prevents a second attempt for this item.
        try:
            db.table("send_attempts").insert({
                "owner_id": OWNER_ID,
                "item_id": item_id,
                "job_id": str(job["id"]),
                "account_id": str(account["id"]),
                "recipient_email": TEST_EMAIL,
                "subject": "[TEST] " + item["email_subject"],
                "status": "claimed",
            }).execute()
        except Exception:
            print("Item already claimed. Skipping.")
            continue

        try:
            tokens = decrypt_tokens(
                account["encrypted_token_bundle"]
            )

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
                f"To: {TEST_EMAIL}\r\n"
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

            db.table("send_attempts").update({
                "status": "test_sent",
                "provider_message_id": result.json().get("id"),
            }).eq("owner_id", OWNER_ID).eq(
                "item_id", item_id
            ).execute()

            print("One test email sent successfully.")
            return

        except Exception as error:
            db.table("send_attempts").update({
                "status": "error",
                "error_message": str(error)[:1000],
            }).eq("owner_id", OWNER_ID).eq(
                "item_id", item_id
            ).execute()
            raise

    print("No drafted invitation available for testing.")


if __name__ == "__main__":
    main()
