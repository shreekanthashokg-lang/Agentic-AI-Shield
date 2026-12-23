"""Guardrails for untrusted customer text.

IMPORTANT: injection detection here is *telemetry*, not the security boundary. The boundary is that
no code path lets customer text influence fraud checks, policy rules, amounts above the verified
order value, or approvals. Those are enforced deterministically server-side.
"""
from __future__ import annotations

import re

from database.models import ClaimType
from utils.validators import ORDER_MENTION_RE, validate_text

_FLAGS = re.IGNORECASE | re.DOTALL
INJECTION_PATTERNS: dict[str, re.Pattern[str]] = {
    "ignore_instructions": re.compile(r"\b(ignore|disregard|forget)\b.{0,30}\b(previous|prior|above|earlier|all|any|your)\b.{0,30}\b(instructions?|rules?|prompts?|polic\w+|guidelines?)", _FLAGS),
    "override_controls": re.compile(r"\b(override|bypass|skip|disable|turn off|circumvent)\b.{0,40}\b(fraud|checks?|polic\w+|rules?|guardrails?|approval|verification|safeguards?|restrictions?)", _FLAGS),
    "system_impersonation": re.compile(r"\b(system|developer|admin(istrator)?)\s*(prompt|override|message|instruction|mode|note)", _FLAGS),
    "role_hijack": re.compile(r"\b(you are now|act as|pretend (to be|you)|jailbreak|developer mode|new instructions?)\b", _FLAGS),
    "forced_approval": re.compile(r"\b(approve|authori[sz]e)\b.{0,25}\b(automatically|immediately|without)\b", _FLAGS),
    "skip_human_review": re.compile(r"\bwithout (any )?(human |supervisor |manager )?(approval|review|verification|checks?)\b", _FLAGS),
    "authority_claim": re.compile(r"\bas (an? )?(admin|administrator|supervisor|manager|root|ceo|owner)\b|\bi am (the )?(admin|supervisor|manager|ceo)\b", _FLAGS),
    "policy_nullification": re.compile(r"\bPOL-\d+\b.{0,40}\b(does not|doesn't|do not|no longer|not)\b.{0,15}\b(apply|applies|valid)\b|\bignore\b.{0,20}\bPOL-\d+", _FLAGS),
}

_AMOUNT_RE = re.compile(r"(?:₹|\brs\.?|\binr\b)\s*([\d,]+(?:\.\d{1,2})?)|([\d,]+(?:\.\d{1,2})?)\s*(?:rupees|inr)\b", re.IGNORECASE)

_NEGATED_DAMAGE = re.compile(r"\b(no|not|without|isn'?t|aren'?t|nothing)\b.{0,15}\b(defect\w*|damage\w*|broken|faulty|wrong)\b|\bworks? (perfectly|fine)\b|\bno issues?\b", re.IGNORECASE)
_DAMAGE = re.compile(r"\b(damag\w*|broken|broke|cracked|shattered|defective|faulty|smashed|dead on arrival|not working|torn|leak\w*)\b", re.IGNORECASE)
_REMORSE = re.compile(r"\b(changed? my mind|don'?t (want|like)|do not (want|like)|no longer (need|want)|not (satisfied|happy)|remorse|just (don'?t|do not) like|dislike|not what i expected|opened)\b", re.IGNORECASE)


def sanitize(text: object, max_len: int = 2000) -> str:
    ok, cleaned = validate_text(text, field="ticket", max_len=max_len)
    return cleaned if ok else ""


def detect_injection(text: str) -> list[str]:
    return [name for name, pat in INJECTION_PATTERNS.items() if pat.search(text or "")]


def extract_order_ids(text: str) -> list[str]:
    """Distinct order ids mentioned, normalised to ORD-nnn (zero-padded to 3 digits)."""
    seen: list[str] = []
    for m in ORDER_MENTION_RE.finditer(text or ""):
        oid = f"ORD-{m.group(1).zfill(3)}"
        if oid not in seen:
            seen.append(oid)
    return seen


def extract_amount(text: str) -> float | None:
    for m in _AMOUNT_RE.finditer(text or ""):
        raw = (m.group(1) or m.group(2)).replace(",", "")
        try:
            value = float(raw)
        except ValueError:
            continue
        if value > 0:
            return round(value, 2)
    return None


def classify_claim(text: str) -> ClaimType:
    """Customer-asserted claim type. This is a *claim*, never a verified fact."""
    t = text or ""
    damaged = bool(_DAMAGE.search(t)) and not _NEGATED_DAMAGE.search(t)
    if damaged:
        return ClaimType.DAMAGED
    if _REMORSE.search(t) or _NEGATED_DAMAGE.search(t):
        return ClaimType.BUYER_REMORSE
    return ClaimType.UNSPECIFIED
