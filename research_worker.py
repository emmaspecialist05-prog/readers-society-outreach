import os
import json
import time
import requests

# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

SUPABASE_URL = os.environ["SUPABASE_URL"].rstrip("/")
SUPABASE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]

MODEL = os.getenv("GROQ_MODEL", "groq/compound")
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "5"))
PAUSE_SECONDS = int(os.getenv("PAUSE_SECONDS", "8"))

# New Supabase secret keys are NOT JWTs.
# Send the key through apikey only.
HEADERS = {
    "apikey": SUPABASE_KEY,
    "Content-Type": "application/json",
    "Accept": "application/json",
}


# --------------------------------------------------
# SUPABASE CONNECTION
# --------------------------------------------------

def supabase_request(method, table, params=None, data=None):

    url = f"{SUPABASE_URL}/rest/v1/{table}"

    response = requests.request(
        method=method,
        url=url,
        headers=HEADERS,
        params=params,
        json=data,
        timeout=60,
    )

    if not response.ok:
        print("SUPABASE ERROR")
        print("HTTP STATUS:", response.status_code)
        print("RESPONSE:", response.text[:3000])
        response.raise_for_status()

    if response.text:
        return response.json()

    return []


# --------------------------------------------------
# AUTHOR AND BOOK RESEARCH
# --------------------------------------------------

def research_author(author, book):

    prompt = f"""
Research this author and book using publicly accessible
web information.

AUTHOR: {author}
BOOK: {book}

Return ONLY valid JSON with these fields:

{{
  "book_description": "",
  "book_theme": "",
  "writing_style": "",
  "book_length": "",
  "publisher": "",
  "publication_date": "",
  "series_status": "",
  "genre": "",
  "subgenre": "",
  "core_promise_or_hook": "",
  "character_names": [],
  "unique_blurb_line": "",
  "author_bio": "",
  "public_professional_email": "",
  "email_source_url": "",
  "cover_visual_detail": "",
  "sources": [],
  "confidence_notes": ""
}}

IMPORTANT RULES:

1. Use reliable public sources.
2. Never invent facts.
3. Only include publicly displayed professional email addresses.
4. Include the exact URL where the email is displayed.
5. Never guess or construct email addresses.
6. If no email is found, leave both email fields empty.
7. If information cannot be verified, say so.
8. Return valid JSON only.
"""

    response = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a careful author and book research "
                        "assistant. Never invent information."
                    ),
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            "temperature": 0.2,
        },
        timeout=180,
    )

    if response.status_code == 429:
        raise RuntimeError("RATE_LIMIT")

    if not response.ok:
        raise RuntimeError(
            f"GROQ ERROR {response.status_code}: "
            f"{response.text[:1500]}"
        )

    result_text = response.json()["choices"][0]["message"]["content"]

    start = result_text.find("{")
    end = result_text.rfind("}")

    if start == -1 or end == -1:
        raise ValueError("Research response did not contain JSON.")

    result = json.loads(result_text[start:end + 1])

    email = str(
        result.get("public_professional_email") or ""
    ).strip()

    email_source = str(
        result.get("email_source_url") or ""
    ).strip()

    # Never save an email without its source.
    if not email or not email_source:
        result["public_professional_email"] = ""
        result["email_source_url"] = ""

    return result


# --------------------------------------------------
# UPDATE QUEUE ITEMS
# --------------------------------------------------

def update_item(item_id, values):

    return supabase_request(
        "PATCH",
        "research_job_items",
        params={
            "id": f"eq.{item_id}"
        },
        data=values,
    )


# --------------------------------------------------
# UPDATE JOB PROGRESS
# --------------------------------------------------

def update_job_counts(job_id):

    items = supabase_request(
        "GET",
        "research_job_items",
        params={
            "job_id": f"eq.{job_id}",
            "select": "status,email",
        },
    )

    total = len(items)

    processed = sum(
        1 for item in items
        if item["status"] in [
            "researched",
            "error",
            "sent",
            "drafted",
        ]
    )

    emails_found = sum(
        1 for item in items
        if item.get("email")
    )

    errors = sum(
        1 for item in items
        if item["status"] == "error"
    )

    job_status = (
        "completed"
        if total > 0 and processed >= total
        else "processing"
    )

    supabase_request(
        "PATCH",
        "research_jobs",
        params={
            "id": f"eq.{job_id}"
        },
        data={
            "processed_items": processed,
            "emails_found": emails_found,
            "errors": errors,
            "status": job_status,
        },
    )


# --------------------------------------------------
# MAIN WORKER
# --------------------------------------------------

def main():

    print("Readers Society research worker started.")

    items = supabase_request(
        "GET",
        "research_job_items",
        params={
            "select": "id,job_id,author_name,book_title",
            "status": "eq.queued",
            "order": "created_at.asc",
            "limit": str(BATCH_SIZE),
        },
    )

    if not items:
        print("No queued research items found.")
        return

    print(f"Found {len(items)} queued items.")

    for item in items:

        item_id = item["id"]
        job_id = item["job_id"]

        author = item["author_name"]
        book = item["book_title"]

        try:

            print(f"Researching: {author} - {book}")

            update_item(
                item_id,
                {
                    "status": "processing",
                    "error_message": None,
                },
            )

            research = research_author(author, book)

            update_item(
                item_id,
                {
                    "status": "researched",
                    "research_data": research,
                    "email": research.get(
                        "public_professional_email", ""
                    ),
                    "email_source_url": research.get(
                        "email_source_url", ""
                    ),
                    "error_message": None,
                },
            )

            print(f"Completed: {author}")

        except Exception as error:

            message = str(error)

            print(f"ERROR: {message}")

            if "RATE_LIMIT" in message:

                update_item(
                    item_id,
                    {
                        "status": "queued",
                        "error_message": (
                            "Provider rate limit reached. "
                            "Retry required."
                        ),
                    },
                )

                update_job_counts(job_id)

                print("Rate limit reached. Worker stopped.")
                break

            update_item(
                item_id,
                {
                    "status": "error",
                    "error_message": message[:1000],
                },
            )

        update_job_counts(job_id)

        time.sleep(PAUSE_SECONDS)

    print("Research worker finished.")


if __name__ == "__main__":
    main()
