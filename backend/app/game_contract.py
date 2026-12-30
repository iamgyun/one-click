"""Versioned guide-choice DTOs and deterministic grading for one fixed catalog."""

import hashlib
import json
import re
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator

CONTRACT_VERSION = "incident-response.v1"
SCENARIO_ID = "incident-response"
CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_PAIRING_CODE = re.compile(r"[0-9A-HJKMNP-TV-Z]{12}")
_CORRECT_CHOICES = {
    "11": (2,),
    "12": (1,),
    "13": (2,),
    "14": (2,),
    "15": (0,),
    "18": (0,),
    "22": (0, 1, 2),
    "23": (2,),
    "25": (1,),
    "26": (2,),
}
_SECTIONS = {
    "account_protection": ("11", "12", "13", "14", "15"),
    "ransomware_response": ("18", "22", "23", "25", "26"),
}
_ChoiceList = Annotated[list[StrictInt], Field(strict=True)]


class PairingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: UUID
    lease_id: UUID
    contract_version: StrictStr


class ClaimRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pairing_code: StrictStr

    @field_validator("pairing_code", mode="before")
    @classmethod
    def normalize_code(cls, value):
        if not isinstance(value, str):
            return value  # StrictStr rejects non-string values without coercion.
        if not value.isascii():
            raise ValueError("Invalid pairing code.")
        normalized = value.strip().upper().replace("-", "")
        if _PAIRING_CODE.fullmatch(normalized) is None:
            raise ValueError("Invalid pairing code.")
        return normalized


class AnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contract_version: StrictStr
    scenario_id: StrictStr
    session_id: UUID
    lease_id: UUID
    answers: dict[str, _ChoiceList]
    final_choice: dict[str, _ChoiceList]

    @field_validator("answers")
    @classmethod
    def validate_answers(cls, answers: dict[str, list[int]]) -> dict[str, list[int]]:
        if answers.keys() != _CORRECT_CHOICES.keys():
            raise ValueError("Exactly the ten contract questions are required.")
        for question, selected in answers.items():
            if question == "22":
                if (
                    not 1 <= len(selected) <= 4
                    or len(selected) != len(set(selected))
                    or any(choice not in range(4) for choice in selected)
                ):
                    raise ValueError("Invalid multi-choice answer.")
            elif len(selected) != 1 or selected[0] not in range(3):
                raise ValueError("Invalid single-choice answer.")
        return answers

    @field_validator("final_choice")
    @classmethod
    def validate_final_choice(cls, final: dict[str, list[int]]) -> dict[str, list[int]]:
        if final.keys() != {"28"} or len(final["28"]) != 1 or final["28"][0] not in (0, 1):
            raise ValueError("Exactly one valid final decision is required.")
        return final


def canonical_payload(payload: AnswerRequest) -> dict:
    """Return a fresh normalized body; selection order never changes its meaning."""
    values = payload.model_dump(mode="json")
    for field in ("answers", "final_choice"):
        values[field] = {
            question: sorted(selected) for question, selected in sorted(values[field].items())
        }
    return dict(sorted(values.items()))


def payload_digest(payload: AnswerRequest) -> str:
    normalized = json.dumps(canonical_payload(payload), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def grade_answers(payload: AnswerRequest) -> dict:
    """Grade only validated guide choices, never client scores or inferred VM actions."""
    if payload.contract_version != CONTRACT_VERSION or payload.scenario_id != SCENARIO_ID:
        # The API service returns its explicit version/scenario conflict before this call.
        raise ValueError("Unsupported game contract.")
    question_results = {}
    for question, answer_key in _CORRECT_CHOICES.items():
        selected = sorted(payload.answers[question])
        correct = tuple(selected) == answer_key
        question_results[question] = {
            "selected": selected,
            "correct": correct,
            "points": 10 if correct else 0,
            "max_points": 10,
        }
    score = {
        section: sum(question_results[question]["points"] for question in questions)
        for section, questions in _SECTIONS.items()
    }
    score["total"] = sum(score.values())
    score["max"] = 100

    if payload.final_choice["28"] == [1]:
        ending_id, stage = "END_05", "33"
    elif not question_results["26"]["correct"]:
        ending_id, stage = "END_03", "31"
    elif not question_results["14"]["correct"]:
        ending_id, stage = "END_04", "32"
    elif question_results["23"]["correct"]:
        ending_id, stage = "END_01", "29"
    else:
        ending_id, stage = "END_02", "30"
    return {
        "score": score,
        "ending_id": ending_id,
        "ending_stage_id": stage,
        "question_results": question_results,
    }
