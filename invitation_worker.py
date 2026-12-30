import os
import re
import time
from datetime import datetime, timezone

from supabase import create_client

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_SERVICE_ROLE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "5"))
PAUSE_SECONDS = float(os.getenv("PAUSE_SECONDS", "8"))
MIN_QUALITY_SCORE = int(os.getenv("MIN_QUALITY_SCORE", "90"))

supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)


def clean(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return ""
    return " ".join(str(value).split()).strip()


def has_verified_contact(email, source_url):
    valid_email = bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", clean(email)))
    valid_source = clean(source_url).startswith(("https://", "http://"))
    return valid_email and valid_source


def get_supported_detail(research):
    """Use only a factual sentence already present in the research record."""
    preferred = (
        "book_summary", "plot_summary", "synopsis", "book_description",
        "description", "short_description", "premise", "book_premise",
        "themes", "book_themes", "genre", "book_genre", "hook",
    )
    for key in preferred:
        value = research.get(key)
        if isinstance(value, list):
            value = next((clean(item) for item in value if clean(item)), "")
        else:
            value = clean(value)
        if not value or len(value) < 25:
            continue
        # Avoid using a whole promotional blurb; quote only a short factual excerpt.
        first = re.split(r"(?<=[.!?])\s+", value, maxsplit=1)[0]
        words = first.split()
        if len(words) > 24:
            first = " ".join(words[:24]).rstrip(" ,;:")
        first = first.strip(" \"'“”‘’")
        if len(first) >= 20 and not re.search(r"https?://|\[[^\]]+\]", first, re.I):
            return first.rstrip(".!? ") + "."
    return ""


def build_email(author, title, detail_sentence):
    subject = f"An Invitation to Share {title} With Our Reading Community"
    if detail_sentence:
        personal_line = (
            f"I was interested to read that {detail_sentence[0].lower() + detail_sentence[1:]}"
        )
    else:
        personal_line = (
            f"I came across {title} and wanted to reach out about the possibility "
            "of including it in our literary conversations."
        )

    body = f"""Hello {author},

I hope you're doing well.

I'm reaching out from Prime Pantheon, an independent literary community connecting authors and readers. We'd like to invite you to have your book, {title}, considered for an upcoming literary gathering.

The initiative creates space for book discovery and thoughtful discussions about published works. If considered, your book may have the opportunity to:
- Be introduced to readers from different backgrounds.
- Be featured in an editorial book showcase with an author profile.
- Become part of reader discussions and the sharing of perspectives.
- Be considered for a live virtual conversation if the required community-interest threshold is reached.

{personal_line}

If you'd like, I can send further details about the initiative and how the consideration process works. Would you be interested?

Kind regards,

Emmanuel A. Richard
Prime Pantheon"""
    return subject, body


def quality_check(author, title, research, subject, body):
    issues = []
    lower = body.lower()
    if not author or author.lower() not in lower:
        issues.append("Author greeting is missing or incorrect.")
    if not title or title.lower() not in lower or title.lower() not in subject.lower():
        issues.append("Book title is missing or incorrect.")
    if "prime pantheon" not in lower or "emmanuel a. richard" not in lower:
        issues.append("Correct sender or community identity is missing.")
    if re.search(r"\[[^\]]+\]", subject + "\n" + body):
        issues.append("Unresolved placeholder detected.")
    if any(term in lower for term in ("guaranteed sales", "guaranteed reviews", "guaranteed ranking", "guaranteed readers")):
        issues.append("Unsupported guarantee detected.")
    if "live virtual conversation" in lower and "if the required community-interest threshold is reached" not in lower:
        issues.append("Live conversation condition is missing.")
    if "editorial book showcase" in lower and "be featured" not in lower:
        issues.append("Showcase wording is not conditional.")
    if re.search(r"\b(pay|payment|fee|price|purchase)\b", lower):
        issues.append("First-contact invitation must not request payment.")
    if len(body) > 3500:
        issues.append("Invitation is too long.")
    if body.count("?") != 1:
        issues.append("Invitation must contain one clear question.")

    score = 96 if not issues else max(0, 96 - 20 * len(issues))
    return score, not issues and score >= MIN_QUALITY_SCORE, issues


def update_item(item_id, values):
    values["updated_at"] = datetime.now(timezone.utc).isoformat()
    supabase.table("research_job_items").update(values).eq("id", item_id).execute()


def refresh_job(job_id):
    rows = (supabase.table("research_job_items")
        .select("status,email,email_source_url")
        .eq("job_id", job_id).execute().data or [])
    total = len(rows)
    completed = {"drafted", "sent", "error", "quality_hold", "no_public_email"}
    processed = sum(1 for row in rows if row.get("status") in completed)
    errors = sum(1 for row in rows if row.get("status") in {"error", "quality_hold"})
    emails_found = sum(1 for row in rows if has_verified_contact(row.get("email"), row.get("email_source_url")))
    current = (supabase.table("research_jobs").select("status").eq("id", job_id).single().execute().data or {})
    status = current.get("status", "queued")
    if status != "paused":
        status = "completed" if total and processed == total else "processing"
    supabase.table("research_jobs").update({
        "status": status,
        "processed_items": processed,
        "errors": errors,
        "emails_found": emails_found,
        "completed_at": datetime.now(timezone.utc).isoformat() if status == "completed" else None,
    }).eq("id", job_id).execute()


def main():
    rows = (supabase.table("research_job_items")
        .select("id,job_id,author_name,book_title,research_data,email,email_source_url,attempts")
        .eq("status", "researched").order("created_at").limit(BATCH_SIZE)
        .execute().data or [])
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
            if not has_verified_contact(email, email_source):
                update_item(item_id, {
                    "status": "no_public_email", "email_subject": None, "email_body": None,
                    "error_message": "Skipped: no valid publicly sourced professional email address was found. No invitation was generated.",
                })
            elif not author or not title or not isinstance(research, dict):
                update_item(item_id, {"status": "error", "error_message": "Missing author, book, or valid research data."})
            else:
                detail = get_supported_detail(research)
                subject, body = build_email(author, title, detail)
                score, passed, issues = quality_check(author, title, research, subject, body)
                if not passed:
                    update_item(item_id, {
                        "status": "quality_hold", "email_subject": None, "email_body": None,
                        "error_message": ("Deterministic quality check failed: " + "; ".join(issues))[:1000],
                    })
                    print(f"Quality hold: {author} — {title}: {issues}")
                else:
                    research_with_qc = dict(research)
                    research_with_qc["invitation_quality_check"] = {
                        "score": score, "threshold": MIN_QUALITY_SCORE, "passed": True,
                        "method": "deterministic_rules", "checked_at": datetime.now(timezone.utc).isoformat(),
                    }
                    update_item(item_id, {
                        "status": "drafted", "research_data": research_with_qc,
                        "email_subject": subject, "email_body": body, "error_message": None,
                    })
                    print(f"Invitation drafted and passed checks: {author} — {title} ({score}/100)")
        except Exception as exc:
            update_item(item_id, {
                "status": "quality_hold", "email_subject": None, "email_body": None,
                "error_message": f"Invitation processing failed: {str(exc)}"[:1000],
            })
            print(f"Invitation processing failed for {author}: {exc}")
        finally:
            if index < len(rows) - 1:
                time.sleep(PAUSE_SECONDS)

    for job_id in affected_jobs:
        refresh_job(job_id)


if __name__ == "__main__":
    main()
