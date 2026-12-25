"""Smart label assignment for mail-sherlock.

Strategy: rule-based first (fast, no API call).
Claude fallback for emails where no rule matches and a body is available.
"""

from __future__ import annotations

import logging

from pydantic import BaseModel

from claude import SETTINGS, parsed
from claude import sync_client as _client

logger = logging.getLogger(__name__)


# ── Rule-based matching ───────────────────────────────────────────────────────

LABEL_RULES: dict[str, list[str]] = {
    "housing": [
        "lease", "rent", "landlord", "tenant", "utilities", "apartment",
        "mortgage", "eviction", "deposit", "sublease", "maintenance request",
        "property", "roommate",
    ],
    "finance": [
        "invoice", "payment", "receipt", "bank", "paypal", "venmo", "zelle",
        "subscription", "charge", "refund", "credit card", "statement",
        "transaction", "billing", "tax", "irs", "w-2", "1099",
    ],
    "work": [
        "offer letter", "interview", "onboarding", "salary", "recruiter",
        "linkedin", "job offer", "performance review", "hr@", "your application",
        "start date", "background check", "direct deposit", "payroll",
    ],
    "school": [
        "deadline", "assignment", "grade", "canvas", "professor", "course",
        "enrollment", "semester", "tuition", "financial aid", "transcript",
        "gpa", "class schedule", "syllabus", "final exam",
    ],
}

_AI_LABELS = list(LABEL_RULES.keys())

_CLASSIFY_SYSTEM = f"""You are an email classifier. Assign one or more labels from this list: {_AI_LABELS}.
If none apply, use an empty list."""


class _Labels(BaseModel):
    labels: list[list[str]]


def _rule_match(email: dict) -> list[str]:
    """Return all labels whose keywords appear in the email's subject + snippet + sender."""
    text = " ".join([
        (email.get("subject") or ""),
        (email.get("snippet") or ""),
        (email.get("sender") or ""),
        (email.get("body") or "")[:500],
    ]).lower()

    matched = []
    for label, keywords in LABEL_RULES.items():
        if any(kw in text for kw in keywords):
            matched.append(label)
    return matched


def _classify_batch(emails: list[dict]) -> list[list[str]]:
    """Classify a batch of emails in a single Claude call. Returns one label list per email."""
    if not _client or not emails:
        return [[] for _ in emails]

    lines = []
    for i, e in enumerate(emails):
        lines.append(
            f"[{i}] Sender: {e.get('sender','')} | Subject: {e.get('subject','')} | "
            f"Preview: {(e.get('snippet') or e.get('body') or '')[:200]}"
        )

    prompt = "\n".join(lines) + (
        f"\n\nFor each item [0]–[{len(emails)-1}], assign labels from {_AI_LABELS}. "
        "Give one list per item, in order. Example: [[\"finance\"],[],[\"work\",\"finance\"]]"
    )

    try:
        response = _client.messages.parse(
            **SETTINGS,
            max_tokens=4096,
            system=_CLASSIFY_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            output_format=_Labels,
        )
        result = parsed(response).labels
        if len(result) == len(emails):
            return [[lb for lb in item if lb in _AI_LABELS] for item in result]
    except Exception as exc:
        logger.debug("Claude batch classify failed (%s)", exc)
    return [[] for _ in emails]


def assign_labels_bulk(emails: list[dict], custom_rules: dict[str, list[str]] | None = None) -> None:
    """Assign smart labels in-place. Rule-based first; one batched Claude call for the rest."""
    unmatched_indices = []
    for i, email in enumerate(emails):
        labels = _rule_match(email)
        email["smartLabels"] = labels
        if not labels and (email.get("body") or email.get("snippet")):
            unmatched_indices.append(i)

    if unmatched_indices:
        batch = [emails[i] for i in unmatched_indices]
        batch_labels = _classify_batch(batch)
        for idx, labels in zip(unmatched_indices, batch_labels):
            emails[idx]["smartLabels"] = labels
