import os
import base64
import hashlib
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from supabase import create_client

URL = os.environ["SUPABASE_URL"]
KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
ENC_KEY = os.environ["TOKEN_ENCRYPTION_KEY"]
OWNER_ID = os.environ["OWNER_USER_ID"]

db = create_client(URL, KEY)

def main():
    key = hashlib.sha256(ENC_KEY.encode()).digest()
    print("Encryption key fingerprint:", hashlib.sha256(key).hexdigest()[:12])

    accounts = db.table("email_accounts").select(
        "email_address,encrypted_token_bundle"
    ).eq("owner_id", OWNER_ID).eq(
        "status", "connected"
    ).execute().data

    print("Connected accounts:", len(accounts))

    for account in accounts:
        email = account["email_address"]
        try:
            data = base64.b64decode(
                account["encrypted_token_bundle"], validate=True
            )
            plaintext = AESGCM(key).decrypt(
                data[:12], data[12:], None
            )
            print(email, "DECRYPTION SUCCESS")
        except Exception as error:
            print(email, "DECRYPTION FAILED:", type(error).__name__)

if __name__ == "__main__":
    main()
