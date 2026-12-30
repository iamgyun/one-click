"""Finalization competes with rotation and termination in one database order."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_answers_api import CLAIM, PAIRINGS
from test_answers_api import answers_client as answers_client
from test_lifecycle_api import end

from app.lifecycle import LifecycleService
from app.models import AnswerSubmission, Experience, VmSlot


@pytest.mark.parametrize("competitor", ["rotate", "end", "expiry"])
def test_submission_competing_with_rotation_or_finish_has_one_atomic_outcome(
    answers_client, competitor
):
    api = answers_client
    token = api.token()
    barrier = Barrier(2)
    original_expiry = api.snapshot()[1]

    def submit():
        barrier.wait(timeout=3)
        return api.submit(token)

    def compete():
        barrier.wait(timeout=3)
        if competitor == "rotate":
            return api.client.post(PAIRINGS, headers=api.headers, json=api.pairing_body())
        if competitor == "end":
            return end(api.client, api.headers, api.lease_id)
        # A synthetic worker observes the absolute deadline. No host call occurs
        # on the ACTIVE -> EXPIRED -> RESETTING transition.
        worker = LifecycleService(api.engine, api.settings, object(), clock=lambda: original_expiry)
        worker.step()
        return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(submit)
        competing = pool.submit(compete)
        submitted, other = first.result(timeout=10), competing.result(timeout=10)

    assert submitted.status_code in {201, 401, 409}, submitted.text
    with Session(api.engine) as db:
        results = list(db.scalars(select(AnswerSubmission)))
        assert len(results) == (1 if submitted.status_code == 201 else 0)
        assert db.get(Experience, api.session_id).expires_at == original_expiry
        if competitor != "rotate":
            assert db.get(VmSlot, 1).state == "RESETTING"

    if submitted.status_code == 201:
        replay = api.submit(token)
        assert replay.status_code == 200
        assert replay.json() == submitted.json()
        if competitor == "rotate":
            assert other.status_code == 409
    elif competitor == "rotate":
        assert other.status_code == 201
        claimed = api.native.post(CLAIM, json={"pairing_code": other.json()["pairing_code"]})
        assert claimed.status_code == 200
        assert api.submit(claimed.json()["submission_token"]).status_code == 201
    elif competitor == "end":
        assert other.status_code == 202
