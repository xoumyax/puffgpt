import sqlite3
from datetime import UTC, datetime

import pytest
from fake_clock import Clock

from puffgpt.config import ApiKey
from puffgpt.gateway import Failure as F
from puffgpt.gateway import ModelInfo
from puffgpt.keypool import KeyPool, NoKeyReady

K10, K9, K8 = KEYS = [ApiKey(n, f"sk-fake-{n}") for n in (10, 9, 8)]
OPUS = ModelInfo(4.0, 20.0, 1_000_000, 32_000, "cloud")
CENTS = ModelInfo(0.0, 10_000.0, 1_000_000, 32_000, "cloud")  # one cent per output token
HOSTED = ModelInfo(0.0, 10_000.0, 262_144, 32_768, "tamus_hosted")


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def pool(store, clock):
    return KeyPool(store, KEYS, clock)


RESET = datetime(2027, 1, 11, 0, 5, tzinfo=UTC).timestamp()


def spend(pool, key, dollars, user="ann", info=CENTS):
    pool.charge(key, user, "m", info, 0, round(dollars * 100))


def picked(pool, allowance="cloud", tokens=100, **more):
    return pool.pick(allowance, tokens, **more)[0].number


def test_stays_on_one_key(pool):
    assert {picked(pool) for _ in range(5)} == {10}


def test_moves_on_at_9_75(pool):
    spend(pool, K10, 9.74)
    assert picked(pool) == 10
    spend(pool, K10, 0.01)
    assert picked(pool) == 9


def test_avoid(pool):
    assert picked(pool, avoid=[10, 9]) == 8


def test_minute_window_counts_what_was_sent(pool):
    assert picked(pool, tokens=60_000) == 10
    assert picked(pool, tokens=40_000) == 9
    assert picked(pool, tokens=30_000) == 10


def test_minute_window_counts_what_came_back(pool):
    pool.pick("cloud", 10_000)
    pool.charge(K10, "ann", "m", OPUS, 10_000, 60_000)
    assert picked(pool, tokens=30_000) == 9


def test_waits_when_all_full(pool, clock):
    for _ in KEYS:
        pool.pick("cloud", 90_000)
    clock += 20
    key, wait = pool.pick("cloud", 1_000)
    assert (key.number, wait) == (10, pytest.approx(40, abs=1))
    clock += wait
    assert pool.pick("cloud", 1_000) == (K10, 0)


def test_a_very_large_request_still_gets_a_key(pool):
    assert pool.pick("cloud", 200_000) == (K10, 0)


def test_allowances_are_separate(pool):
    for key in KEYS:
        pool.report(key, "cloud", F.ALLOWANCE)
    with pytest.raises(NoKeyReady):
        pool.pick("cloud", 100)
    assert picked(pool, "tamus_hosted") == 10


def test_hosted_use_has_no_dollar_limit(pool):
    spend(pool, K10, 50, info=HOSTED)
    assert picked(pool, "tamus_hosted") == 10 and picked(pool, "cloud") == 10
    assert pool.status().left == pytest.approx(29.25)


def test_told_spent_is_retried_after_an_hour(pool, clock):
    pool.report(K10, "cloud", F.ALLOWANCE)
    clock += 3599
    assert picked(pool) == 9
    clock += 2
    assert picked(pool) == 10


def test_told_spent_ends_at_the_reset_even_within_the_hour(pool, clock):
    clock.set("2027-01-10 23:50")
    pool.report(K10, "cloud", F.ALLOWANCE)
    clock.set("2027-01-11 00:05")
    assert picked(pool) == 10


def test_resets_at_0005_utc(pool, clock):
    spend(pool, K10, 9.75)
    clock.set("2027-01-11 00:04")
    assert picked(pool) == 9
    clock.set("2027-01-11 00:05")
    assert picked(pool) == 10


@pytest.mark.parametrize("failure", [F.REQUEST, F.TRANSIENT])
def test_errors_about_the_request_change_nothing(pool, failure):
    pool.report(K10, "cloud", failure)
    assert picked(pool) == 10


@pytest.mark.parametrize("failure", [F.RATE, F.UNKNOWN])
def test_cooling(pool, clock, failure):
    pool.report(K10, "cloud", failure)
    clock += 299
    assert picked(pool) == 9
    clock += 1
    assert picked(pool) == 10


@pytest.mark.parametrize("asked,cools", [(30, 30), (0, 5), (999_999, 3600)])
def test_retry_after_is_followed_within_reason(pool, clock, asked, cools):
    pool.report(K10, "cloud", F.RATE, retry_after=asked)
    clock += cools - 1
    assert picked(pool) == 9
    clock += 1
    assert picked(pool) == 10


def test_bad_key_stays_out_of_both(pool, clock):
    pool.report(K10, "cloud", F.BAD_KEY)
    clock += 90_000
    assert picked(pool) == 9 and picked(pool, "tamus_hosted") == 9


def test_bad_key_comes_back_only_when_tamu_accepts_it(pool, store, clock):
    pool.report(K10, "cloud", F.BAD_KEY)
    again = KeyPool(store, KEYS, clock)
    assert picked(again) == 9
    again.accept(K10)
    assert picked(again) == 10


def test_a_new_secret_is_a_new_key(pool, store, clock):
    pool.report(K10, "cloud", F.BAD_KEY)
    assert picked(KeyPool(store, [ApiKey(10, "sk-fresh-10"), K9], clock)) == 10


def test_cost(pool):
    assert pool.charge(K10, "ann", "opus-5.5", OPUS, 70_000, 1_000) == pytest.approx(0.30)


def test_budget_is_shared(pool, store):
    spend(pool, K10, 5.00, "ann")
    spend(pool, K10, 4.75, "ben")
    assert picked(pool) == 9
    assert [tuple(r) for r in store.rows("select user_id, round(cost, 2) from spend")] == [("ann", 5.0), ("ben", 4.75)]


def test_state_survives_restart(pool, store, clock):
    spend(pool, K10, 9.75)
    pool.report(K9, "cloud", F.RATE)
    assert picked(KeyPool(store, KEYS, clock)) == 8


def test_status_total(pool):
    spend(pool, K10, 3.40)
    s = pool.status()
    assert (round(s.left, 2), s.total, s.active, s.ready_at) == (25.85, 29.25, 10, None)
    assert [(k.number, k.state, round(k.spent, 2)) for k in s.keys] == [(10, "ready", 3.4), (9, "ready", 0), (8, "ready", 0)]


def test_status_counts_only_what_can_be_used(pool, clock):
    spend(pool, K10, 3.40)
    pool.report(K10, "cloud", F.ALLOWANCE)  # other jobs used the rest
    pool.report(K9, "cloud", F.BAD_KEY)
    s = pool.status()
    assert (s.left, s.total, s.active) == (9.75, 19.5, 8)
    assert [k.state for k in s.keys] == ["spent", "rejected", "ready"]
    assert s.keys[0].until == RESET


def test_credit_that_tamu_says_is_gone_stays_gone_until_the_reset(pool, clock):
    for key in KEYS:
        pool.report(key, "cloud", F.ALLOWANCE)
    with pytest.raises(NoKeyReady) as caught:
        pool.pick("cloud", 1)
    assert caught.value.ready_at == RESET
    clock += 3601  # now a message may try again, but nothing is promised
    s = pool.status()
    assert (s.left, s.active, s.ready_at) == (0, None, RESET) and picked(pool) == 10
    pool.report(K10, "cloud", F.ALLOWANCE)
    assert picked(pool) == 9
    spend(pool, K9, 0.75)  # it worked, so there is credit after all
    s = pool.status()
    assert (s.left, s.active, s.ready_at) == (9.0, 9, None)
    clock.set("2027-01-11 00:05")
    assert pool.status().left == 29.25


def test_spending_past_the_limit_never_shows_less_than_nothing(pool):
    spend(pool, K10, 9.70)
    spend(pool, K10, 2.00)
    assert pool.status().left == pytest.approx(19.5)


def test_when_credit_returns(pool, clock):
    spend(pool, K10, 9.75)
    spend(pool, K9, 9.75)
    pool.report(K8, "cloud", F.RATE, retry_after=60)
    with pytest.raises(NoKeyReady) as caught:
        pool.pick("cloud", 1)
    assert caught.value.ready_at == clock() + 60 == pool.status().ready_at
    clock += 60
    spend(pool, K8, 9.75)
    with pytest.raises(NoKeyReady) as caught:
        pool.pick("cloud", 1)
    assert caught.value.ready_at == datetime(2027, 1, 11, 0, 5, tzinfo=UTC).timestamp()


def test_no_working_key_at_all(pool):
    for key in KEYS:
        pool.report(key, "cloud", F.BAD_KEY)
    with pytest.raises(NoKeyReady) as caught:
        pool.pick("cloud", 1)
    assert caught.value.ready_at is None


def test_spending_that_cannot_be_saved_is_not_counted_again_and_again(pool, store, monkeypatch):
    def full():
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(store, "write", full)
    for _ in range(30):
        with pytest.raises(sqlite3.OperationalError):
            pool.charge(K10, "ann", "m", OPUS, 0, 10_000)
    monkeypatch.undo()
    assert pool.pick("cloud", 1000) == (K10, 0)
