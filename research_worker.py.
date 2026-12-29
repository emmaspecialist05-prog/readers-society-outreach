import os
import json
import time
import requests

SUPABASE_URL = os.environ["SUPABASE_URL"].rstrip("/")
SUPABASE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]

MODEL = os.getenv("GROQ_MODEL", "groq/compound")
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "5"))
PAUSE_SECONDS = int(os.getenv("PAUSE_SECONDS", "8"))

HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
}

def supabase_request(method, table, params=None, data=None):
    response = requests.request(
        method,
        f"{SUPABASE_URL}/rest/v1/{table}",
        headers={**HEADERS, "Prefer": "return=representation"},
        params=params,
        json=data,
        timeout=60,
    )
    response.raise_for_status()
    if response.text:
        return response.json()
    return []

def research_author(author, book):
    prompt = f"""
Research this author and book using publicly accessible web information.

Author: {author}
Book: {book}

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
- Use reliable public sources.
- Do not invent facts.
- Only include an email if it is publicly displayed as a professional contact.
- Include the exact webpage URL where that email is displayed.
- Never guess email addresses or construct them from a person's name.
- If no public professional email is found, leave both email fields empty.
- If information cannot be verified, say so.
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
                    "content": "You are a careful book and author research assistant. Never invent information."
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
        },
        timeout=180,
    )

    if response.status_code == 429:
        raise RuntimeError("RATE_LIMIT")

    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]

    start = content.find("{")
    end = content.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("The research response did not contain valid JSON.")

    result = json.loads(content[start:end + 1])

    email = str(result.get("public_professional_email", "")).strip()
    source = str(result.get("email_source_url", "")).strip()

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
        params={"job_id": f"eq.{job_id}", "select": "status,email"},
    )

    total = len(items)
    processed = sum(
        1 for item in items
        if item["status"] in ["researched", "error", "sent", "drafted"]
    )
    emails_found = sum(1 for item in items if item.get("email"))

    status = "completed" if total > 0 and processed >= total else "processing"

    supabase_request(
        "PATCH",
        "research_jobs",
        params={"id": f"eq.{job_id}"},
        data={
            "processed_items": processed,
            "emails_found": emails_found,
            "status": status,
        },
    )

def main():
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
        print("No queued research items.")
        return

    for item in items:
        item_id = item["id"]
        job_id = item["job_id"]

        try:
            print(
                f"Researching {item['author_name']} - {item['book_title']}"
            )

            update_item(item_id, {"status": "processing"})

            research = research_author(
                item["author_name"],
                item["book_title"],
            )

            update_item(
                item_id,
                {
                    "status": "researched",
                    "research_data": research,
                    "email": research.get("public_professional_email", ""),
                    "email_source_url": research.get("email_source_url", ""),
                    "error_message": None,
                },
            )

            print(f"Research completed for {item['author_name']}.")

        except Exception as error:
            message = str(error)
            print(f"Research failed: {message}")

            if "RATE_LIMIT" in message or "429" in message:
                update_item(
                    item_id,
                    {
                        "status": "queued",
                        "error_message": "Paused because the provider rate limit was reached.",
                    },
                )
                update_job_counts(job_id)
                print("Rate limit reached. Stopping this run.")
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

if __name__ == "__main__":
    main()
