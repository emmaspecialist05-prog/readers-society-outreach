import json
import os
import re
import time
from datetime import datetime, timezone

import requests
from supabase import create_client

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_SERVICE_ROLE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "5"))
PAUSE_SECONDS = float(os.getenv("PAUSE_SECONDS", "8"))
MIN_QUALITY_SCORE = int(os.getenv("MIN_QUALITY_SCORE", "90"))

supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)

GENERATOR_PROMPT = """You write concise, warm, credible first-contact invitations for Prime Pantheon, an independent reading community. Always use the exact name Prime Pantheon. Never use placeholders for the community name.
Use ONLY the supplied research record. Do not add facts, claims, awards, sales, popularity, reader numbers, locations, publication facts, or promises that are not in the record.
Choose ONE specific detail about the book only if it is explicitly supported by a non-empty research field. Return the exact supporting field name and exact supporting value. Prefer a theme, premise, genre, or distinctive hook. Do not use cover visual details or inferred information.
If no dependable detail exists, return an empty detail_sentence, evidence_field, and evidence_value. Never guess.
The detail_sentence must be one natural sentence, not a quotation from a copyrighted blurb.
Return a JSON object with exactly these keys: detail_sentence, evidence_field, evidence_value.
"""

REVIEW_PROMPT = """You are a strict quality-control editor for a first-contact author invitation.
Evaluate the supplied email against the supplied research record and the rules below.
Rules:
1. Personalised book detail must be directly supported by the named research field and exact evidence value.
2. No invented facts, false familiarity, exaggerated praise, guarantees, fake history, membership numbers, or claims of confirmed selection.
3. Editorial showcase is only a possible consideration/opportunity, not guaranteed or automatically included.
4. A live virtual conversation is conditional on the required community-interest threshold.
5. Reader discussions and perspectives must be described as opportunities, not guaranteed outcomes.
6. The message must be warm, natural, professional, concise, and have one clear yes/no call to action.
7. No price, payment request, or claim that financial support affects selection.
8. Do not state or imply the book has already been selected.
Return a JSON object with exactly these keys: score (integer 0-100), pass (boolean), issues (array of short strings).
Be conservative. Pass only if every factual and policy rule is satisfied and the writing is genuinely good.
"""

DETAIL_SCHEMA = {
    "type": "object",
    "properties": {
        "detail_sentence": {"type": "string"},
        "evidence_field": {"type": "string"},
        "evidence_value": {"type": "string"},
    },
    "required": ["detail_sentence", "evidence_field", "evidence_value"],
    "additionalProperties": False,
}

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "integer"},
        "pass": {"type": "boolean"},
        "issues": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["score", "pass", "issues"],
    "additionalProperties": False,
}

REVISION_SCHEMA = {
    "type": "object",
    "properties": {
        "subject": {"type": "string"},
        "body": {"type": "string"},
    },
    "required": ["subject", "body"],
    "additionalProperties": False,
}


def extract_json_object(content):
    """Parse a JSON object, including if a provider adds harmless surrounding text."""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Groq returned an empty response.")

    text = content.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)

    decoder = json.JSONDecoder()
    for position, character in enumerate(text):
        if character != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[position:])
            if isinstance(value, dict):
                return value
        except json.JSONDecodeError:
            continue

    raise ValueError("Groq response did not contain a valid JSON object.")


def groq_json(system_prompt, user_content, schema_name, schema, max_tokens=1200):
    """
    Request structured JSON from Groq.

    GPT-OSS supports strict JSON Schema, but Groq can still return a
    json_validate_failed 400 for an individual generation. In that case,
    retry the same task using JSON Object Mode, then validate the fields
    locally in the calling functions.
    """
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }

    messages = [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": (
                user_content
                + "\n\nReturn exactly one valid JSON object. Do not use "
                  "Markdown fences or add text before or after the JSON."
            ),
        },
    ]

    def send(response_format):
        payload = {
            "model": GROQ_MODEL,
            "messages": messages,
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "response_format": response_format,
        }
        return requests.post(
            url, headers=headers, json=payload, timeout=180
        )

    # First attempt: strict schema-constrained output.
    response = send({
        "type": "json_schema",
        "json_schema": {
            "name": schema_name,
            "strict": True,
            "schema": schema,
        },
    })

    if response.status_code == 429:
        raise RuntimeError(
            f"GROQ_RATE_LIMIT:{response.headers.get('retry-after', '')}"
        )

    # Groq sometimes rejects a generated constrained response even when the
    # request/schema is accepted. Fall back to JSON Object Mode for this call.
    if (
        response.status_code == 400
        and "json_validate_failed" in response.text
    ):
        print(
            f"Groq strict JSON generation failed for {schema_name}; "
            "retrying once with JSON Object Mode."
        )
        response = send({"type": "json_object"})

    if response.status_code == 429:
        raise RuntimeError(
            f"GROQ_RATE_LIMIT:{response.headers.get('retry-after', '')}"
        )

    if not response.ok:
        detail = response.text[:1200]
        raise RuntimeError(
            f"Groq API error {response.status_code} using model "
            f"{GROQ_MODEL}: {detail}"
        )

    try:
        content = response.json()["choices"][0]["message"].get("content") or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("Groq response did not contain a message.") from exc

    try:
        result = extract_json_object(content)
    except ValueError:
        # One clean retry in JSON Object Mode if the model returned malformed
        # content despite a successful HTTP response.
        print(
            f"Groq returned malformed JSON for {schema_name}; "
            "retrying once with JSON Object Mode."
        )
        retry_messages = messages + [
            {"role": "assistant", "content": str(content)[:3000]},
            {
                "role": "user",
                "content": (
                    "Your previous response was not valid JSON. Return only "
                    "one syntactically valid JSON object with these exact "
                    "keys and types:\n"
                    + json.dumps(
                        {
                            key: (
                                "string" if value.get("type") == "string"
                                else 0 if value.get("type") == "integer"
                                else False if value.get("type") == "boolean"
                                else []
                            )
                            for key, value in schema.get(
                                "properties", {}
                            ).items()
                        },
                        ensure_ascii=False,
                    )
                ),
            },
        ]
        retry_payload = {
            "model": GROQ_MODEL,
            "messages": retry_messages,
            "temperature": 0,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }
        retry_response = requests.post(
            url, headers=headers, json=retry_payload, timeout=180
        )
        if retry_response.status_code == 429:
            raise RuntimeError(
                f"GROQ_RATE_LIMIT:{retry_response.headers.get('retry-after', '')}"
            )
        if not retry_response.ok:
            raise RuntimeError(
                f"Groq JSON retry failed ({retry_response.status_code}): "
                f"{retry_response.text[:1000]}"
            )
        try:
            retry_content = (
                retry_response.json()["choices"][0]["message"].get("content")
                or ""
            )
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError(
                "Groq JSON retry did not return a message."
            ) from exc
        result = extract_json_object(retry_content)

    if not isinstance(result, dict):
        raise ValueError("Groq response was not a JSON object.")

    return result


def clean(value):
    return " ".join(str(value or "").split()).strip()


def has_verified_contact(email, source_url):
    email = clean(email)
    source_url = clean(source_url)
    valid_email = bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email))
    valid_source = source_url.startswith(("https://", "http://"))
    return valid_email and valid_source


def get_supported_detail(research):
    """Build a safe, short personalisation from existing sourced research.

    This deliberately avoids an extra Groq call for a tiny extraction task.
    It uses only a short excerpt from a known descriptive research field and
    returns no detail when the source does not contain one.
    """
    preferred_fields = (
        "book_summary", "plot_summary", "synopsis", "book_description",
        "description", "short_description", "premise", "book_premise",
        "themes", "book_themes", "genre", "book_genre", "hook",
    )

    for field in preferred_fields:
        raw = research.get(field)
        if isinstance(raw, list):
            raw = next((item for item in raw if isinstance(item, str) and item.strip()), "")
        if not isinstance(raw, str):
            continue
        source = clean(raw)
        if len(source) < 25:
            continue

        # Use a short source-grounded phrase, never invent a plot detail.
        phrase = re.split(r"(?<=[.!?])\s+", source, maxsplit=1)[0]
        words = phrase.split()
        if len(words) > 14:
            phrase = " ".join(words[:14]).rstrip(" ,;:")
        phrase = phrase.strip(" \"'“”‘’.,;:")
        if len(phrase) < 15:
            continue

        sentence = f"Your book's description caught my attention, especially this detail: {phrase}."
        if len(sentence) > 280:
            continue
        return sentence

    return ""


def build_email(author, title, detail_sentence):
    subject = f"An Invitation to Share {title} With Our Reading Community"

    if detail_sentence:
        personal_line = detail_sentence
    else:
        personal_line = (
            f"I came across {title} and wanted to reach out about the "
            "possibility of including it in our literary conversations."
        )

    body = f"""Hello {author},

I hope you're doing well.
I'm reaching out from Prime Pantheon to invite you to have your book, {title}, considered for our upcoming literary gathering.

The initiative is designed to bring authors and readers together through book discovery, thoughtful discussions, and opportunities to explore the stories and ideas behind published works.

By having your book considered, you may have the opportunity to:
- Introduce your work to readers from different backgrounds.
- Be considered for an editorial book showcase featuring your work and author profile.
- Receive reader perspectives and take part in meaningful literary discussions.
- Be considered for a live virtual conversation with readers if the required community-interest threshold is reached.

{personal_line}

We would be pleased to share more about the initiative and explain how the consideration process works.
Would you be interested in receiving further details and having your book considered?

Kind regards,

Emmanuel A. Richard
Prime Pantheon"""

    return subject, body


def quality_check(author, title, research, subject, body):
    result = groq_json(
        REVIEW_PROMPT,
        "AUTHOR: " + author + "\nBOOK: " + title
        + "\nRESEARCH RECORD:\n" + json.dumps(research, ensure_ascii=False)
        + "\nEMAIL SUBJECT:\n" + subject + "\nEMAIL BODY:\n" + body,
        schema_name="invitation_quality_review",
        schema=REVIEW_SCHEMA,
        max_tokens=700,
    )

    try:
        score = int(result.get("score", 0))
    except (TypeError, ValueError):
        score = 0

    passed = result.get("pass") is True and score >= MIN_QUALITY_SCORE
    issues = result.get("issues") if isinstance(result.get("issues"), list) else []

    return score, passed, [clean(x)[:240] for x in issues[:8]]


def revise_email(author, title, research, subject, body, issues):
    prompt = """You are revising a first-contact invitation after an independent quality review.
Preserve the actual sender identity exactly as supplied in the current email: the community is named Prime Pantheon and the sender is Emmanuel A. Richard.
Never replace real names with placeholders. Never write [Reading Community Name], [Community Name], or any other bracketed identity placeholder.
Keep the approved structure, benefits, conditions, and single call to action.
Do not add facts or promises. Do not remove the conditional nature of the editorial showcase or live conversation.
Make only the improvements needed to address the review issues. Keep it concise and natural.
Return a JSON object with exactly two keys: subject and body."""

    result = groq_json(
        prompt,
        "AUTHOR: " + author + "\nBOOK: " + title
        + "\nRESEARCH RECORD:\n" + json.dumps(research, ensure_ascii=False)
        + "\nREVIEW ISSUES:\n" + json.dumps(issues, ensure_ascii=False)
        + "\nCURRENT SUBJECT:\n" + subject + "\nCURRENT BODY:\n" + body,
        schema_name="revised_author_invitation",
        schema=REVISION_SCHEMA,
        max_tokens=1400,
    )

    new_subject = clean(result.get("subject"))
    new_body = str(result.get("body") or "").strip()

    if not new_subject or not new_body or len(new_body) > 5000:
        raise ValueError("Automatic revision returned an incomplete invitation.")

    # Enforce the real brand identity even if the model reintroduces placeholders.
    new_body = re.sub(
        r"\[(?:reading\s+)?community\s+name\]",
        "Prime Pantheon",
        new_body,
        flags=re.IGNORECASE,
    )
    new_body = re.sub(
        r"I'm reaching out from\s+.*?\s+to invite you",
        "I'm reaching out from Prime Pantheon to invite you",
        new_body,
        count=1,
        flags=re.IGNORECASE,
    )
    if "Prime Pantheon" not in new_body:
        new_body += "\n\nPrime Pantheon"
    if re.search(r"\[[^\]]{1,80}\]", new_body):
        raise ValueError("Automatic revision returned an unresolved placeholder.")

    return new_subject, new_body


def update_item(item_id, values):
    values["updated_at"] = datetime.now(timezone.utc).isoformat()
    supabase.table("research_job_items").update(values).eq("id", item_id).execute()


def refresh_job(job_id):
    rows = (
        supabase.table("research_job_items")
        .select("status,email,email_source_url")
        .eq("job_id", job_id)
        .execute().data or []
    )

    total = len(rows)
    completed_statuses = (
        "drafted", "sent", "error", "quality_hold", "no_public_email"
    )
    processed = sum(
        1 for row in rows if row.get("status") in completed_statuses
    )
    errors = sum(
        1 for row in rows if row.get("status") in ("error", "quality_hold")
    )
    emails_found = sum(
        1 for row in rows
        if has_verified_contact(row.get("email"), row.get("email_source_url"))
    )

    current = (
        supabase.table("research_jobs")
        .select("status")
        .eq("id", job_id)
        .single()
        .execute().data or {}
    )

    status = current.get("status", "queued")
    if status != "paused":
        status = "completed" if total and processed == total else "processing"

    supabase.table("research_jobs").update({
        "status": status,
        "processed_items": processed,
        "errors": errors,
        "emails_found": emails_found,
        "completed_at": (
            datetime.now(timezone.utc).isoformat()
            if status == "completed" else None
        ),
    }).eq("id", job_id).execute()


def main():
    rows = (
        supabase.table("research_job_items")
        .select(
            "id,job_id,author_name,book_title,research_data,email,"
            "email_source_url,attempts"
        )
        .eq("status", "researched")
        .order("created_at")
        .limit(BATCH_SIZE)
        .execute().data or []
    )

    if not rows:
        print("No researched items are waiting for invitation processing.")
        return

    affected_jobs = set()

    for index, row in enumerate(rows):
        item_id, job_id = row["id"], row["job_id"]
        affected_jobs.add(job_id)

        author = clean(row.get("author_name"))
        title = clean(row.get("book_title"))
        research = row.get("research_data") or {}
        email = clean(row.get("email"))
        email_source = clean(row.get("email_source_url"))

        try:
            # Empty strings pass PostgREST's not-null filter, so validate in Python.
            if not has_verified_contact(email, email_source):
                update_item(item_id, {
                    "status": "no_public_email",
                    "email_subject": None,
                    "email_body": None,
                    "error_message": (
                        "Skipped: no valid publicly sourced professional email "
                        "address was found. No invitation was generated."
                    ),
                })
                print(f"Skipped; no sourced public email: {author} — {title}")
                continue

            if not author or not title or not isinstance(research, dict):
                update_item(item_id, {
                    "status": "error",
                    "error_message": "Missing author, book, or valid research data.",
                })
                continue

            detail = get_supported_detail(research)
            subject, body = build_email(author, title, detail)
            body = re.sub(r"\[(?:reading\s+)?community\s+name\]", "Prime Pantheon", body, flags=re.IGNORECASE)
            body = body.replace("[Community Name]", "Prime Pantheon")

            score, passed, issues = quality_check(
                author, title, research, subject, body
            )

            if not passed:
                subject, body = revise_email(
                    author, title, research, subject, body, issues
                )
                score, passed, issues = quality_check(
                    author, title, research, subject, body
                )

            if not passed:
                reason = (
                    "; ".join(issues)
                    if issues else
                    "Independent quality review did not meet the passing "
                    "threshold after one automatic revision."
                )
                update_item(item_id, {
                    "status": "quality_hold",
                    "email_subject": None,
                    "email_body": None,
                    "error_message": (
                        f"Invitation quality hold after one revision "
                        f"(score {score}/100): {reason}"
                    )[:1000],
                })
                print(
                    f"Held after automatic revision: {author} — "
                    f"{title} ({score}/100)"
                )
            else:
                research_with_qc = dict(research)
                research_with_qc["invitation_quality_check"] = {
                    "score": score,
                    "threshold": MIN_QUALITY_SCORE,
                    "passed": True,
                    "checked_at": datetime.now(timezone.utc).isoformat(),
                }

                update_item(item_id, {
                    "status": "drafted",
                    "research_data": research_with_qc,
                    "email_subject": subject,
                    "email_body": body,
                    "error_message": None,
                })

                print(
                    f"Invitation passed quality review: {author} — "
                    f"{title} ({score}/100)"
                )

        except Exception as exc:
            message = str(exc)

            if message.startswith("GROQ_RATE_LIMIT:"):
                print(
                    "Groq rate limit reached. Stopping this run; "
                    "no account rotation will be attempted."
                )
                break

            update_item(item_id, {
                "status": "quality_hold",
                "error_message": (
                    f"Invitation generation/check failed: {message}"
                )[:1000],
            })
            print(f"Invitation processing failed for {author}: {message}")

        finally:
            if index < len(rows) - 1:
                time.sleep(PAUSE_SECONDS)

    for job_id in affected_jobs:
        refresh_job(job_id)


if __name__ == "__main__":
    main()
