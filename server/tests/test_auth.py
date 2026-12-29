import json
import stat

import pytest
from fake_clock import Clock

from puffgpt.auth import Accounts, Refused, TooSoon

GOOD = "river stones 2027"


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def accounts(tmp_path, clock):
    return Accounts(tmp_path / "accounts.json", "s" * 43, clock)


def join(accounts, name="Ann", password=GOOD):
    return accounts.sign_up(name, password, accounts.new_code())


def refused(status, words=""):
    return pytest.raises(Refused, match=words or None, check=lambda e: e.status == status)


def test_sign_up_and_log_in(accounts):
    ann = join(accounts)
    assert accounts.log_in("ann", GOOD).id == accounts.log_in(" ANN ", GOOD).id == ann.id
    with refused(401, "That name and password do not match."):
        accounts.log_in("ann", GOOD + "x")
    with refused(401, "That name and password do not match."):
        accounts.log_in("nobody", GOOD)


def test_codes(accounts, clock):
    code = accounts.new_code()
    for wrong in ("", "AAAAA-AAAAA", code[:-1]):
        with refused(403, "That sign-up code is wrong, used or expired."):
            accounts.sign_up("Ann", GOOD, wrong)
    accounts.sign_up("Ann", GOOD, f" {code.lower().replace('-', '')} ")
    with refused(403):
        accounts.sign_up("Ben", GOOD, code)
    late = accounts.new_code()
    clock.now += 24 * 3600 + 1
    with refused(403):
        accounts.sign_up("Ben", GOOD, late)


def test_a_refused_sign_up_does_not_use_the_code(accounts):
    join(accounts)
    code = accounts.new_code()
    with refused(422, "Use at least 12 characters."):
        accounts.sign_up("Ben", "a" * 11, code)
    with refused(409, "That name is taken."):
        accounts.sign_up("aNN", GOOD, code)
    with refused(422):
        accounts.sign_up("  ", GOOD, code)
    assert accounts.sign_up("Ben", "a" * 12, code).name == "Ben"


def test_a_wrong_code_does_not_reveal_who_has_an_account(accounts):
    join(accounts)
    with refused(403):
        accounts.sign_up("Ann", GOOD, "AAAAA-AAAAA")


def test_two_accounts_at_most(accounts):
    spare = accounts.new_code()
    join(accounts)
    join(accounts, "Ben")
    with refused(403, "Sign-up is closed."):
        accounts.sign_up("Cy", GOOD, spare)
    assert accounts.new_code() is None


def test_file_holds_no_secrets_and_is_private(accounts):
    code = accounts.new_code()
    accounts.sign_up("Ann", GOOD, code)
    code = accounts.new_code()
    text = accounts.path.read_text()
    assert GOOD not in text and code not in text and code.replace("-", "") not in text and "$argon2id$" in text
    assert stat.S_IMODE(accounts.path.stat().st_mode) == 0o600


def test_sessions(accounts, clock):
    ann, ben = join(accounts), join(accounts, "Ben")
    a, b = accounts.session(ann), accounts.session(ben)
    assert (accounts.read(a).id, accounts.read(b).id) == (ann.id, ben.id)
    parts = a.split(".")
    for bad in (None, "", "x", "a.b.c.d", a[:-1], a + "0", ".".join([ben.id, *parts[1:]]), ".".join([parts[0], "9", *parts[2:]]),
                ".".join([parts[0], parts[1], str(int(parts[2]) + 999), parts[3]]), "é" * 40):
        assert accounts.read(bad) is None
    accounts.log_out_everywhere(ann.id)
    assert accounts.read(a) is None and accounts.read(b).id == ben.id
    clock.now += 30 * 86400 + 1
    assert accounts.read(b) is None


def test_another_secret_does_not_open_sessions(accounts, tmp_path, clock):
    token = accounts.session(join(accounts))
    assert Accounts(tmp_path / "accounts.json", "t" * 43, clock).read(token) is None


def test_reset_password_from_another_process(accounts, tmp_path, clock):
    ann = join(accounts)
    token = accounts.session(ann)
    other = Accounts(tmp_path / "accounts.json", "s" * 43, clock)
    with refused(422):
        other.reset_password("Ann", "a" * 11)
    with refused(404):
        other.reset_password("Cy", GOOD)
    other.reset_password("ann", "new river stones")
    assert accounts.read(token) is None and accounts.log_in("Ann", "new river stones").id == ann.id
    with refused(401):
        accounts.log_in("Ann", GOOD)


def test_wrong_passwords_slow_down(accounts, clock):
    join(accounts)
    join(accounts, "Ben")
    for _ in range(5):
        with refused(401):
            accounts.log_in("Ann", "wrong password")
    with pytest.raises(TooSoon) as caught:
        accounts.log_in("Ann", GOOD)
    assert caught.value.seconds == 10
    assert accounts.log_in("Ben", GOOD)
    clock.now += 9
    with pytest.raises(TooSoon) as caught:
        accounts.log_in("ann", GOOD)
    assert caught.value.seconds == 1
    clock.now += 1
    assert accounts.log_in("Ann", GOOD)
    with refused(401):  # success clears the count
        accounts.log_in("Ann", "wrong password")
    assert accounts.log_in("Ann", GOOD)


def outcome(act):
    try:
        act()
    except TooSoon:
        return "wait"
    except Refused as refused:
        return refused.status
    return "in"


def test_a_known_device_gets_in_while_a_stranger_guesses(accounts, clock):
    device = accounts.device(join(accounts))
    for _ in range(60):
        clock.now += 1
        outcome(lambda: accounts.log_in("Ann", "wrong password"))
        assert outcome(lambda: accounts.log_in("Ann", GOOD, device)) == "in"
    assert outcome(lambda: accounts.log_in("Ann", GOOD)) == "wait"


def test_a_known_device_has_a_limit_of_its_own_and_opens_nothing(accounts):
    ann, ben = join(accounts), join(accounts, "Ben")
    mine, his = accounts.device(ann), accounts.device(ben)
    assert mine != his and accounts.read(mine) is None
    assert [outcome(lambda: accounts.log_in("Ann", "wrong password", mine)) for _ in range(6)] == [401] * 5 + ["wait"]
    assert outcome(lambda: accounts.log_in("Ann", GOOD)) == "in"
    for device in (his, "", "é", None):  # these count as no known device
        outcome(lambda: [accounts.log_in("Ann", "wrong password", device)])
    assert outcome(lambda: accounts.log_in("Ann", "wrong password", his)) == 401
    assert outcome(lambda: accounts.log_in("Ann", GOOD, his)) == "wait"


def test_a_new_password_ends_the_waiting(accounts, tmp_path, clock):
    device = accounts.device(join(accounts))
    for known in (None, device):
        for _ in range(5):
            outcome(lambda: accounts.log_in("Ann", "wrong password", known))
    Accounts(tmp_path / "accounts.json", "s" * 43, clock).reset_password("Ann", "new river stones")
    assert outcome(lambda: accounts.log_in("Ann", "new river stones")) == "in"
    assert outcome(lambda: accounts.log_in("Ann", "new river stones", device)) == "in"


def test_the_waiting_does_not_tell_which_names_exist(accounts, clock):
    join(accounts)
    seen = {name: [] for name in ("Nobody", "Ann", "Somebody")}
    for _ in range(14):
        clock.now += 1
        for name, results in seen.items():
            results.append(outcome(lambda: accounts.log_in(name, "wrong password")))
    assert seen["Ann"] == seen["Nobody"] == seen["Somebody"] and "wait" in seen["Ann"]


def test_guessing_many_names_is_slowed_down_too(accounts, clock):
    device = accounts.device(join(accounts))
    tries = [outcome(lambda: accounts.log_in(f"guess{n}", GOOD)) for n in range(40)]
    assert tries == [401] * 30 + ["wait"] * 10
    assert outcome(lambda: accounts.log_in("Ann", GOOD, device)) == "in"
    clock.now += 1
    assert [outcome(lambda: accounts.log_in(f"more{n}", GOOD)) for n in range(2)] == [401, "wait"]


def test_names_that_strangers_make_up_are_not_kept_for_ever(accounts, clock):
    join(accounts)
    for n in range(200):
        clock.now += 60
        outcome(lambda: accounts.log_in(f"guess{n}", "wrong password"))
    assert len(accounts._tries) < 80
    clock.now += 1
    assert outcome(lambda: accounts.log_in("Ann", GOOD)) == "in"


def test_a_right_code_works_while_a_stranger_guesses(accounts):
    join(accounts)
    code = accounts.new_code()
    for n in range(40):
        outcome(lambda: accounts.log_in(f"guess{n}", GOOD))
    assert [outcome(lambda: accounts.sign_up("Cy", GOOD, "AAAAA-AAAAA")) for _ in range(6)] == [403] * 5 + ["wait"]
    assert accounts.sign_up("Ben", GOOD, code).name == "Ben"


def test_very_long_passwords_are_not_hashed(accounts):
    join(accounts)
    with refused(422):
        accounts.sign_up("Ben", "a" * 201, accounts.new_code())
    with refused(401):
        accounts.log_in("Ann", "a" * 1_000_000)


def test_a_damaged_file_is_not_replaced(accounts):
    accounts.path.write_text("{broken")
    with pytest.raises(json.JSONDecodeError):
        accounts.new_code()
    assert accounts.path.read_text() == "{broken"
