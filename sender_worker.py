
import os
import base64
import hashlib
import json
import requests
from datetime import datetime, timezone
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from supabase import create_client

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
TOKEN_ENCRYPTION_KEY = os.environ["TOKEN_ENCRYPTION_KEY"]

TEST_MODE = os.getenv("TEST_MODE", "true").lower() == "true"
TEST_RECIPIENT = os.getenv("TEST_RECIPIENT", "").strip()
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "1"))

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)


def decrypt_tokens(bundle):
    raw = base64.b64decode(bundle)
    iv, ciphertext = raw[:12], raw[12:]
    key = hashlib.sha256(TOKEN_ENCRYPTION_KEY.encode()).digest()
    plaintext = AESGCM(key).decrypt(iv, ciphertext, None)
    return json.loads(plaintext.decode())


def refresh_access_token(refresh_token):
    response = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    response.raise_for_status()
    return response.json()["access_token"]


def send_gmail(access_token, recipient, subject, body):
    message = (
        f"To: {recipient}\r\n"
        f"Subject: {subject}\r\n"
        "MIME-Version: 1.0\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "\r\n"
        f"{body}"
    )
    encoded = base64.urlsafe_b64encode(message.encode()).decode()

    response = requests.post(
        "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        headers={"Authorization": f"Bearer {access_token}"},
        json={"raw": encoded},
        timeout=30,
    )
    response.raise_for_status()
    return response.json().get("id")


def main():
    if TEST_MODE and not TEST_RECIPIENT:
        raise RuntimeError(
            "TEST_MODE is enabled. Add TEST_RECIPIENT before testing."
        )

    jobs = supabase.table("research_jobs").select(
        "id,owner_id"
    ).execute().data

    for job in jobs:
        items = supabase.table("research_job_items").select("*").eq(
            "job_id", job["id"]
        ).eq("status", "drafted").limit(BATCH_SIZE).execute().data

        for item in items:
            owner_id = job["owner_id"]
            item_id = str(item["id"])

            # Do not process an item that already has a send attempt.
            existing = supabase.table("send_attempts").select("id").eq(
                "owner_id", owner_id
            ).eq("item_id", item_id).execute().data

            if existing:
                continue

            recipient = TEST_RECIPIENT if TEST_MODE else item.get("email")
            if not recipient:
                continue

            if not item.get("email_subject") or not item.get("email_body"):
                continue

            account = supabase.table("email_accounts").select(
                "id,email_address,encrypted_token_bundle,status"
            ).eq("owner_id", owner_id).eq(
                "status", "connected"
            ).limit(1).execute().data

            if not account:
                print(f"No connected Gmail account for job {job['id']}")
                continue

            account = account[0]

            attempt = {
                "owner_id": owner_id,
                "item_id": item_id,
                "job_id": str(job["id"]),
                "account_id": str(account["id"]),
                "recipient_email": recipient,
                "subject": item["email_subject"],
                "status": "claimed",
            }

            try:
                supabase.table("send_attempts").insert(attempt).execute()

                tokens = decrypt_tokens(
                    account["encrypted_token_bundle"]
                )
                access_token = refresh_access_token(
                    tokens["refresh_token"]
                )

                message_id = send_gmail(
                    access_token,
                    recipient,
                    item["email_subject"],
                    item["email_body"],
                )

                status = "test_sent" if TEST_MODE else "sent"

                supabase.table("send_attempts").update({
                    "status": status,
                    "provider_message_id": message_id,
                    "sent_at": datetime.now(timezone.utc).isoformat(),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }).eq("owner_id", owner_id).eq(
                    "item_id", item_id
                ).execute()

                if not TEST_MODE:
                    supabase.table("research_job_items").update({
                        "status": "sent",
                        "error_message": None,
                    }).eq("id", item["id"]).execute()

                print(f"{status}: {recipient}")

            except Exception as error:
                message = str(error)[:1000]
                supabase.table("send_attempts").update({
                    "status": "error",
                    "error_message": message,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }).eq("owner_id", owner_id).eq(
                    "item_id", item_id
                ).execute()

                print(f"Send failed: {message}")


if __name__ == "__main__":
    main()
