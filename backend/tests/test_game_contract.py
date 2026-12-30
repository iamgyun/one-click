"""Fixed-content grading and strict native answer DTOs; no VM is involved."""

import json
from copy import deepcopy
from itertools import combinations, permutations, product
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.game_contract import (
    CONTRACT_VERSION,
    SCENARIO_ID,
    AnswerRequest,
    ClaimRequest,
    PairingRequest,
    canonical_payload,
    grade_answers,
    payload_digest,
)

SESSION_ID = "11111111-1111-4111-8111-111111111111"
LEASE_ID = "22222222-2222-4222-8222-222222222222"
CORRECT = {
    "11": [2],
    "12": [1],
    "13": [2],
    "14": [2],
    "15": [0],
    "18": [0],
    "22": [0, 1, 2],
    "23": [2],
    "25": [1],
    "26": [2],
}
WRONG = {
    "11": [0],
    "12": [0],
    "13": [0],
    "14": [0],
    "15": [1],
    "18": [1],
    "22": [3],
    "23": [0],
    "25": [0],
    "26": [0],
}


def request_data():
    return {
        "contract_version": CONTRACT_VERSION,
        "scenario_id": SCENARIO_ID,
        "session_id": SESSION_ID,
        "lease_id": LEASE_ID,
        "answers": deepcopy(CORRECT),
        "final_choice": {"28": [0]},
    }


def test_contract_example_is_ninety_points_and_second_ending():
    data = request_data()
    data["answers"]["23"] = [0]
    result = grade_answers(AnswerRequest.model_validate(data))
    assert result["score"] == {
        "account_protection": 50,
        "ransomware_response": 40,
        "total": 90,
        "max": 100,
    }
    assert (result["ending_id"], result["ending_stage_id"]) == ("END_02", "30")
    assert result["question_results"]["23"] == {
        "selected": [0],
        "correct": False,
        "points": 0,
        "max_points": 10,
    }
    assert set(result["question_results"]) == set(CORRECT)
    assert "28" not in result["question_results"]


def test_all_2048_correctness_and_final_decision_combinations():
    questions = tuple(CORRECT)
    for flags in product((False, True), repeat=11):
        data = request_data()
        data["answers"] = {
            question: deepcopy((CORRECT if correct else WRONG)[question])
            for question, correct in zip(questions, flags[:10], strict=True)
        }
        data["final_choice"]["28"] = [int(flags[10])]
        result = grade_answers(AnswerRequest.model_validate(data))
        assert result["score"] == {
            "account_protection": sum(flags[:5]) * 10,
            "ransomware_response": sum(flags[5:10]) * 10,
            "total": sum(flags[:10]) * 10,
            "max": 100,
        }
        correct = dict(zip(questions, flags[:10], strict=True))
        if flags[10]:
            expected = ("END_05", "33")
        elif not correct["26"]:
            expected = ("END_03", "31")
        elif not correct["14"]:
            expected = ("END_04", "32")
        elif correct["23"]:
            expected = ("END_01", "29")
        else:
            expected = ("END_02", "30")
        assert (result["ending_id"], result["ending_stage_id"]) == expected
        assert {
            question: value["correct"] for question, value in result["question_results"].items()
        } == correct


def test_every_nonempty_multi_selection_and_permutation():
    for count in range(1, 5):
        for selected in combinations(range(4), count):
            expected_correct = selected == (0, 1, 2)
            digests = set()
            for ordered in permutations(selected):
                data = request_data()
                data["answers"]["22"] = list(ordered)
                payload = AnswerRequest.model_validate(data)
                result = grade_answers(payload)
                assert result["question_results"]["22"] == {
                    "selected": list(selected),
                    "correct": expected_correct,
                    "points": 10 if expected_correct else 0,
                    "max_points": 10,
                }
                assert result["score"]["total"] == (100 if expected_correct else 90)
                assert result["ending_id"] == "END_01"
                digests.add(payload_digest(payload))
            assert len(digests) == 1


def test_canonical_payload_normalizes_uuid_keys_and_choices_without_mutation():
    data = request_data()
    data["session_id"] = "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"
    data["answers"] = dict(reversed(data["answers"].items()))
    data["answers"]["22"] = [2, 0, 1]
    payload = AnswerRequest.model_validate(data)
    previous = payload.model_dump()
    canonical = canonical_payload(payload)
    assert canonical["session_id"] == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    assert canonical["lease_id"] == LEASE_ID
    assert list(canonical) == sorted(canonical)
    assert list(canonical["answers"]) == sorted(CORRECT)
    assert canonical["answers"]["22"] == [0, 1, 2]
    reordered = deepcopy(canonical)
    reordered["answers"]["22"] = [1, 2, 0]
    assert payload_digest(payload) == payload_digest(AnswerRequest.model_validate(reordered))
    assert len(payload_digest(payload)) == 64
    grade_answers(payload)
    assert payload.model_dump() == previous
    assert canonical_payload(AnswerRequest.model_validate_json(json.dumps(canonical))) == canonical


@pytest.mark.parametrize(
    "field,value",
    [
        ("session_id", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
        ("lease_id", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
        ("contract_version", "incident-response.v2"),
        ("scenario_id", "other-scenario"),
        ("final_choice", {"28": [1]}),
        ("answers", {**CORRECT, "11": [0]}),
    ],
)
def test_digest_binds_every_identity_and_answer_field(field, value):
    original = AnswerRequest.model_validate(request_data())
    changed = request_data()
    changed[field] = value
    assert payload_digest(original) != payload_digest(AnswerRequest.model_validate(changed))


@pytest.mark.parametrize("value", [True, False, "2", 2.0, None, {}, [2]])
def test_single_choice_rejects_coerced_or_nested_values(value):
    data = request_data()
    data["answers"]["11"] = [value]
    with pytest.raises(ValidationError):
        AnswerRequest.model_validate(data)


@pytest.mark.parametrize("value", [[], [0, 1], [-1], [3], [2, 2], "2", 2, (2,)])
def test_single_choice_rejects_invalid_shape_and_range(value):
    data = request_data()
    data["answers"]["11"] = value
    with pytest.raises(ValidationError):
        AnswerRequest.model_validate(data)


@pytest.mark.parametrize(
    "value", [[], [0, 0, 1, 2], [-1], [4], [True], [0.0], ["0"], [0, 1, 2, 3, 3]]
)
def test_multi_choice_rejects_invalid_ids_and_duplicates(value):
    data = request_data()
    data["answers"]["22"] = value
    with pytest.raises(ValidationError):
        AnswerRequest.model_validate(data)


@pytest.mark.parametrize(
    "value", [{}, {"28": []}, {"28": [2]}, {"28": [True]}, {"28": ["0"]}, {"28": [0, 1]}]
)
def test_final_choice_rejects_invalid_shape(value):
    data = request_data()
    data["final_choice"] = value
    with pytest.raises(ValidationError):
        AnswerRequest.model_validate(data)


def test_question_and_final_choice_keys_are_exact():
    for field, key in (("answers", "11"), ("final_choice", "28")):
        for wrong_key in ("unknown", "011", "28" if field == "answers" else "11"):
            data = request_data()
            data[field][wrong_key] = data[field].pop(key)
            with pytest.raises(ValidationError):
                AnswerRequest.model_validate(data)
        data = request_data()
        data[field]["unknown"] = [0]
        with pytest.raises(ValidationError):
            AnswerRequest.model_validate(data)
        data = request_data()
        del data[field][key]
        with pytest.raises(ValidationError):
            AnswerRequest.model_validate(data)


@pytest.mark.parametrize("field", ["score", "ending_id", "label", "client_time", "raw_input"])
def test_untrusted_derived_results_and_extra_fields_are_rejected(field):
    data = request_data()
    data[field] = "untrusted"
    with pytest.raises(ValidationError):
        AnswerRequest.model_validate(data)


@pytest.mark.parametrize("field", ["contract_version", "scenario_id"])
def test_service_can_distinguish_unknown_versions_from_dto_validation(field):
    data = request_data()
    data[field] = "unknown-version-or-scenario"
    payload = AnswerRequest.model_validate(data)
    with pytest.raises(ValueError, match="Unsupported game contract"):
        grade_answers(payload)
    for value in (1, True, None, b"incident-response.v1"):
        data[field] = value
        with pytest.raises(ValidationError):
            AnswerRequest.model_validate(data)


def test_pairing_dto_parses_ids_and_leaves_version_decision_to_service():
    data = {
        "session_id": SESSION_ID,
        "lease_id": LEASE_ID,
        "contract_version": "future-version",
    }
    payload = PairingRequest.model_validate(data)
    assert payload.session_id == UUID(SESSION_ID)
    assert payload.lease_id == UUID(LEASE_ID)
    assert payload.contract_version == "future-version"
    with pytest.raises(ValidationError):
        PairingRequest.model_validate({**data, "submission_token": "extra"})
    with pytest.raises(ValidationError):
        PairingRequest.model_validate({**data, "session_id": "not-a-uuid"})
    with pytest.raises(ValidationError):
        PairingRequest.model_validate({**data, "contract_version": 1})


@pytest.mark.parametrize("code", ["7K2MX9Q4RC6D", "7k2mx9q4rc6d", " 7k2m-x9q4-rc6d \n"])
def test_claim_code_normalizes_display_case_and_grouping(code):
    assert ClaimRequest(pairing_code=code).pairing_code == "7K2MX9Q4RC6D"


@pytest.mark.parametrize(
    "code",
    [
        None,
        True,
        123456789012,
        b"7K2MX9Q4RC6D",
        "",
        "A" * 11,
        "A" * 13,
        "7K2MX9Q4RC6O",
        "7K2MX9Q4RC6I",
        "7K2MX9Q4RC6L",
        "7K2MX9Q4RC6U",
        "7K2M X9Q4RC6D",
        "7K2MX9Q4RC6!",
        "AAAAAAAAAAß",
    ],
)
def test_claim_code_rejects_non_crockford_or_wrong_type(code):
    with pytest.raises(ValidationError):
        ClaimRequest(pairing_code=code)


def test_claim_rejects_extra_fields():
    with pytest.raises(ValidationError):
        ClaimRequest(pairing_code="7K2MX9Q4RC6D", session_id=SESSION_ID)


def test_shared_catalog_matches_frozen_grading_and_contains_only_game_choices():
    path = Path(__file__).resolve().parents[2] / "scenarios/contracts/incident-response.v1.json"
    catalog = json.loads(path.read_text(encoding="utf-8"))
    assert catalog["contract_version"] == CONTRACT_VERSION
    assert catalog["scenario_id"] == SCENARIO_ID
    assert catalog["source_commit"] == "db494c64629e6af32d8e49f49ca586cc0910e119"
    assert {
        question["question_id"]: question["correct_choices"] for question in catalog["questions"]
    } == CORRECT
    assert sum(question["max_points"] for question in catalog["questions"]) == 100
    assert {
        question["question_id"]
        for question in catalog["questions"]
        if question["section"] == "account_protection"
    } == {"11", "12", "13", "14", "15"}
    assert catalog["final_decision"]["stage_id"] == "28"
    assert [choice["choice_id"] for choice in catalog["final_decision"]["choices"]] == [0, 1]
    assert catalog["observation_source"] == "guide_choices"
    scene_ids = [scene for group in catalog["stage_groups"] for scene in group["scene_ids"]]
    assert scene_ids == [f"{scene:02}" for scene in range(1, 35)]
    for question in catalog["questions"]:
        assert question["stage_id"] == question["question_id"]
        assert question["max_points"] == 10
        assert [choice["choice_id"] for choice in question["choices"]] == list(
            range(4 if question["question_id"] == "22" else 3)
        )


def test_shared_catalog_ending_conditions_match_the_server_for_every_relevant_combination():
    path = Path(__file__).resolve().parents[2] / "scenarios/contracts/incident-response.v1.json"
    rules = json.loads(path.read_text(encoding="utf-8"))["ending_rules"]
    assert [rule["priority"] for rule in rules] == list(range(1, 6))
    for q14, q23, q26, extension in product((False, True), repeat=4):
        data = request_data()
        correct = {"14": q14, "23": q23, "26": q26}
        for question, is_correct in correct.items():
            data["answers"][question] = (CORRECT if is_correct else WRONG)[question]
        data["final_choice"]["28"] = [int(extension)]
        result = grade_answers(AnswerRequest.model_validate(data))
        matching = [
            rule
            for rule in rules
            if rule["when"]["final_choice"] == int(extension)
            and all(
                correct[question] == expected
                for question, expected in rule["when"].get("correct", {}).items()
            )
        ]
        assert len(matching) == 1
        assert (result["ending_id"], result["ending_stage_id"]) == (
            matching[0]["ending_id"],
            matching[0]["ending_stage_id"],
        )
