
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


def get_key_variants(secret):
    variants = {
        "exact": secret,
        "trimmed": secret.strip(),
        "remove_CRLF": secret.replace("\r", "").replace("\n", ""),
    }

    unique = {}
    for name, value in variants.items():
        fingerprint = hashlib.sha256(
            hashlib.sha256(value.encode()).digest()
        ).hexdigest()[:12]
        unique.setdefault(fingerprint, (name, value))

    return list(unique.values())


def main():
    accounts = db.table("email_accounts").select(
        "email_address,encrypted_token_bundle"
    ).eq("owner_id", OWNER_ID).eq(
        "status", "connected"
    ).execute().data

    print("Connected accounts:", len(accounts))

    key_variants = get_key_variants(ENC_KEY)

    for account in accounts:
        email = account["email_address"]

        try:
            data = base64.b64decode(
                account["encrypted_token_bundle"],
                validate=True
            )

            matched = None

            for name, secret in key_variants:
                key = hashlib.sha256(secret.encode()).digest()

                try:
                    AESGCM(key).decrypt(
                        data[:12],
                        data[12:],
                        None
                    )
                    matched = name
                    break
                except Exception:
                    pass

            if matched:
                print(email, "DECRYPTION SUCCESS:", matched)
            else:
                print(email, "ALL KEY VARIANTS FAILED")

        except Exception as error:
            print(email, "ERROR:", type(error).__name__)


if __name__ == "__main__":
    main()
