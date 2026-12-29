
import os
import json
import time
import requests

SUPABASE_URL = os.environ["SUPABASE_URL"].rstrip("/")
SUPABASE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]

MODEL = "openai/gpt-oss-20b"
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "5"))
PAUSE_SECONDS = int(os.getenv("PAUSE_SECONDS", "8"))

HEADERS = {
    "apikey": SUPABASE_KEY,
    "Content-Type": "application/json",
    "Accept": "application/json",
}

def supabase_request(method, table, params=None, data=None):
    response = requests.request(
        method,
        f"{SUPABASE_URL}/rest/v1/{table}",
        headers=HEADERS,
        params=params,
        json=data,
        timeout=60,
    )

    if not response.ok:
        raise RuntimeError(
            f"SUPABASE {response.status_code}: {response.text[:2000]}"
        )

    return response.json() if response.text else []


def research_author(author, book):
    prompt = f"""
Research this author and book using publicly accessible websites.

AUTHOR: {author}
BOOK: {book}

Find and report:

- Book description
- Main themes
- Writing style
- Book length
- Publisher
- Publication date
- Series or standalone status
- Genre and subgenre
- Main hook or promise
- Character names
- A distinctive short description of the book
- Author biography
- Public professional contact email
- Exact URL displaying that email
- Book cover visual description
- Sources used
- Confidence notes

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

Rules:
Never invent facts.
Only report publicly displayed professional emails.
Never guess email addresses.
An email must have its exact public source URL.
If no email is found, leave both email fields empty.
Clearly identify information you could not verify.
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
                        "You are a thorough author and book researcher. "
                        "Use web research. Never invent information."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "tools": [{"type": "browser_search"}],
            "tool_choice": "required",
            "temperature": 0.2,
            "max_completion_tokens": 4096,
        },
        timeout=300,
    )

    if response.status_code == 429:
        raise RuntimeError("RATE_LIMIT")

    if not response.ok:
        raise RuntimeError(
            f"GROQ {response.status_code}: {response.text[:2000]}"
        )

    content = response.json()["choices"][0]["message"]["content"]

    if not content:
        raise ValueError("Groq returned an empty research response.")

    start = content.find("{")
    end = content.rfind("}")

    if start == -1 or end == -1:
        raise ValueError("Groq response did not contain valid JSON.")

    result = json.loads(content[start:end + 1])

    email = str(
        result.get("public_professional_email") or ""
    ).strip()

    source = str(
        result.get("email_source_url") or ""
    ).strip()

    if not email or not source:
        result["public_professional_email"] = ""
        result["email_source_url"] = ""

    return result


def update_item(item_id, values):
    supabase_request(
        "PATCH",
        "research_job_items",
        params={"id": f"eq.{item_id}"},
        data=values,
    )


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
            "researched", "error", "sent", "drafted"
        ]
    )

    emails_found = sum(
        1 for item in items if item.get("email")
    )

    errors = sum(
        1 for item in items if item["status"] == "error"
    )

    status = (
        "completed"
        if total > 0 and processed >= total
        else "processing"
    )

    supabase_request(
        "PATCH",
        "research_jobs",
        params={"id": f"eq.{job_id}"},
        data={
            "processed_items": processed,
            "emails_found": emails_found,
            "errors": errors,
            "status": status,
        },
    )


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

            update_item(item_id, {
                "status": "processing",
                "error_message": None,
            })

            research = research_author(author, book)

            update_item(item_id, {
                "status": "researched",
                "research_data": research,
                "email": research.get(
                    "public_professional_email", ""
                ),
                "email_source_url": research.get(
                    "email_source_url", ""
                ),
                "error_message": None,
            })

            print(f"Research completed: {author}")

        except Exception as error:
            message = str(error)
            print(f"RESEARCH ERROR: {message}")

            if "RATE_LIMIT" in message:
                update_item(item_id, {
                    "status": "queued",
                    "error_message": "Rate limit reached. Retry later.",
                })
                update_job_counts(job_id)
                break

            update_item(item_id, {
                "status": "error",
                "error_message": message[:1000],
            })

        update_job_counts(job_id)
        time.sleep(PAUSE_SECONDS)

    print("Research worker finished.")


if __name__ == "__main__":
    main()
