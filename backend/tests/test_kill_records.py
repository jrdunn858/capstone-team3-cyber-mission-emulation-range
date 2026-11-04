"""Kill claims (5.4.1): only one request tears a killed run down, and nothing else can finish the run
while it does.

Needs a running PostgreSQL (see README). Skipped if it can't connect.
"""

import threading

import psycopg
import pytest

from ocmer.api.schemas.scenarios import Scenario
from ocmer.db.runs import (
    STALE_KILL_SECONDS,
    InvalidRunTransition,
    RunNotFound,
    claim_kill,
    create_run,
    finish_kill,
    finish_run,
    mark_run_started,
    release_kill,
)
from ocmer.db.scenarios import save_scenario
from ocmer.db.setup import prepare_database


@pytest.fixture
def run_key(conn, example_data):
    """A running run of the example scenario."""
    plan_id = save_scenario(conn, Scenario.model_validate(example_data))
    run_key = create_run(conn, plan_id, run_key="run-0001").run_key
    mark_run_started(conn, run_key)
    return run_key


def kill_fields(conn, run_key):
    return conn.execute(
        "SELECT status, killed_by, killed_at, kill_reason FROM ocmer.scenario_executions WHERE run_key = %s",
        (run_key,),
    ).fetchone()


def age_claim(conn, run_key, seconds):
    conn.execute(
        "UPDATE ocmer.scenario_executions SET killed_at = killed_at - make_interval(secs => %s)"
        " WHERE run_key = %s",
        (seconds, run_key),
    )


def test_a_claim_records_the_kill_while_the_run_is_still_active(conn, run_key):
    claim = claim_kill(conn, run_key, "operator", "taking too long")

    assert claim.claimed
    assert (claim.status, claim.killed_by, claim.kill_reason) == ("running", "operator", "taking too long")
    assert kill_fields(conn, run_key) == ("running", "operator", claim.killed_at, "taking too long")


def test_a_second_claim_gets_the_first_ones_record(conn, run_key):
    first = claim_kill(conn, run_key, "operator", "taking too long")

    second = claim_kill(conn, run_key, "someone else", "another reason")

    assert not second.claimed
    assert (second.killed_by, second.killed_at, second.kill_reason) == (
        "operator", first.killed_at, "taking too long"
    )


def test_a_stale_claim_is_taken_over(conn, run_key):
    claim_kill(conn, run_key, "operator", "taking too long")
    age_claim(conn, run_key, STALE_KILL_SECONDS + 1)

    retry = claim_kill(conn, run_key, "someone else", "the first kill never finished")

    assert retry.claimed
    assert (retry.killed_by, retry.kill_reason) == ("someone else", "the first kill never finished")


def test_a_recent_claim_is_not_taken_over(conn, run_key):
    claim_kill(conn, run_key, "operator", "taking too long")
    age_claim(conn, run_key, STALE_KILL_SECONDS - 5)

    assert not claim_kill(conn, run_key, "someone else", "another reason").claimed


def test_only_an_active_run_can_be_claimed(conn, run_key):
    finish_run(conn, run_key, "passed")

    finished = "^Run run-0001 is passed; only pending or running runs can be killed$"
    with pytest.raises(InvalidRunTransition, match=finished):
        claim_kill(conn, run_key, "operator", "too late")
    with pytest.raises(RunNotFound):
        claim_kill(conn, "run-unknown", "operator", "no such run")


@pytest.mark.parametrize("killed_by, kill_reason", [("", "a reason"), ("operator", ""), (None, "a reason")])
def test_a_claim_needs_who_and_why(conn, run_key, killed_by, kill_reason):
    with pytest.raises(ValueError):
        claim_kill(conn, run_key, killed_by, kill_reason)


def test_releasing_a_claim_leaves_the_run_as_it_was(conn, run_key):
    claim = claim_kill(conn, run_key, "operator", "taking too long")

    release_kill(conn, run_key, claim)

    assert kill_fields(conn, run_key) == ("running", None, None, None)
    assert claim_kill(conn, run_key, "operator", "trying again").claimed


def test_releasing_a_claim_that_was_taken_over_changes_nothing(conn, run_key):
    old = claim_kill(conn, run_key, "operator", "taking too long")
    age_claim(conn, run_key, STALE_KILL_SECONDS + 1)
    new = claim_kill(conn, run_key, "someone else", "the first kill never finished")

    release_kill(conn, run_key, old)

    assert new.killed_at != old.killed_at
    assert kill_fields(conn, run_key) == (
        "running", "someone else", new.killed_at, "the first kill never finished"
    )


class ClaimReleasedBetweenStatements:
    """A connection where another request's claim is released just before claim_kill looks it up."""

    def __init__(self, connection, run_key, claim):
        self.connection = connection
        self.run_key = run_key
        self.claim = claim

    def transaction(self):
        return self.connection.transaction()

    def execute(self, query, params=None):
        if self.claim is not None and query.startswith("SELECT status"):
            claim, self.claim = self.claim, None
            release_kill(self.connection, self.run_key, claim)
        return self.connection.execute(query, params)


def test_a_claim_released_while_another_request_checks_it_can_be_claimed(conn, run_key):
    first = claim_kill(conn, run_key, "operator", "taking too long")

    second = claim_kill(
        ClaimReleasedBetweenStatements(conn, run_key, first), run_key, "someone else", "another reason"
    )

    assert second.claimed
    assert (second.killed_by, second.kill_reason) == ("someone else", "another reason")
    assert kill_fields(conn, run_key) == ("running", "someone else", second.killed_at, "another reason")


def cleanup_fields(conn, run_key):
    return conn.execute(
        "SELECT cleanup_status, cleanup_error FROM ocmer.scenario_executions WHERE run_key = %s", (run_key,)
    ).fetchone()


def test_finishing_a_kill_saves_it_with_its_cleanup_result(conn, run_key):
    claim = claim_kill(conn, run_key, "operator", "taking too long")

    record = finish_kill(conn, run_key, claim, "failed", "Still present after teardown: network x.")

    assert (record.status, record.killed_by, record.killed_at, record.kill_reason) == (
        "killed", "operator", claim.killed_at, "taking too long"
    )
    assert kill_fields(conn, run_key) == ("killed", "operator", claim.killed_at, "taking too long")
    assert cleanup_fields(conn, run_key) == ("failed", "Still present after teardown: network x.")


@pytest.mark.parametrize("first_to_finish", ["the first request", "the request that took over"])
def test_after_a_takeover_both_requests_can_finish_in_either_order(conn, run_key, first_to_finish):
    first = claim_kill(conn, run_key, "operator", "taking too long")
    age_claim(conn, run_key, STALE_KILL_SECONDS + 1)
    takeover = claim_kill(conn, run_key, "someone else", "another reason")
    earlier, later = (first, takeover) if first_to_finish == "the first request" else (takeover, first)

    earlier_record = finish_kill(conn, run_key, earlier, "failed", "Still present after teardown: network x.")
    later_record = finish_kill(conn, run_key, later, "verified")

    assert earlier_record == later_record
    assert (later_record.status, later_record.killed_by, later_record.killed_at, later_record.kill_reason) == (
        "killed", "someone else", takeover.killed_at, "another reason"
    )
    assert cleanup_fields(conn, run_key) == ("verified", None)


def test_a_run_that_finished_another_way_can_not_finish_as_killed(conn, run_key):
    claim = claim_kill(conn, run_key, "operator", "taking too long")
    release_kill(conn, run_key, claim)
    finish_run(conn, run_key, "passed")

    with pytest.raises(InvalidRunTransition, match="is passed"):
        finish_kill(conn, run_key, claim, "verified")

    assert kill_fields(conn, run_key) == ("passed", None, None, None)
    assert cleanup_fields(conn, run_key) == ("verified", None)


def test_finishing_a_claimed_kill_keeps_the_claims_record(conn, run_key):
    claim = claim_kill(conn, run_key, "operator", "taking too long")

    finish_run(conn, run_key, "killed", killed_by="someone else", kill_reason="another reason")

    assert kill_fields(conn, run_key) == ("killed", "operator", claim.killed_at, "taking too long")


@pytest.mark.parametrize("status", ["passed", "failed", "error"])
def test_a_run_being_killed_can_only_finish_as_killed(conn, run_key, status):
    claim_kill(conn, run_key, "operator", "taking too long")

    with pytest.raises(InvalidRunTransition, match="an operator may be killing it"):
        finish_run(conn, run_key, status)
    assert kill_fields(conn, run_key)[0] == "running"


def test_a_pending_run_being_killed_can_not_start(conn, example_data):
    plan_id = save_scenario(conn, Scenario.model_validate(example_data))
    run_key = create_run(conn, plan_id, run_key="run-0002").run_key
    claim_kill(conn, run_key, "operator", "not needed")

    with pytest.raises(InvalidRunTransition, match="an operator may be killing it"):
        mark_run_started(conn, run_key)


@pytest.mark.parametrize("killed_by, kill_reason", [(None, "a reason"), ("operator", None)])
def test_killing_a_run_without_who_and_why_is_refused(conn, run_key, killed_by, kill_reason):
    with pytest.raises(ValueError, match="killed_by and kill_reason"):
        finish_run(conn, run_key, "killed", killed_by=killed_by, kill_reason=kill_reason)


def test_two_requests_claiming_at_once_get_one_claim(empty_database_url, example_data):
    """Each request has its own connection, so this uses a real database with committed rows."""
    prepare_database(empty_database_url)
    with psycopg.connect(empty_database_url) as setup:
        plan_id = save_scenario(setup, Scenario.model_validate(example_data))
        create_run(setup, plan_id, run_key="run-0001")

    with psycopg.connect(empty_database_url) as first, psycopg.connect(empty_database_url) as second:
        results = {}
        with first.transaction():
            results["first"] = claim_kill(first, "run-0001", "first", "first reason")
            # The second request waits for the first one's claim to be saved, then sees it.
            waiting = threading.Thread(
                target=lambda: results.update(second=claim_kill(second, "run-0001", "second", "second reason"))
            )
            waiting.start()
            waiting.join(timeout=1)
            assert waiting.is_alive()
        waiting.join(timeout=10)

    assert results["first"].claimed
    assert not results["second"].claimed
    assert results["second"].killed_by == "first"
