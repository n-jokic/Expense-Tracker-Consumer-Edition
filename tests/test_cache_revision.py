"""
Regression tests for the shared data revision (db.bump_data_revision): a write
must be visible to every other session of the same user and to every household
member.
"""

import pytest

from db import (
    init_db, create_user, delete_user_account, create_household,
    join_household, bump_data_revision, get_data_revision,
    username_exists, get_user_by_username,
)
from auth import hash_password

U1 = "revision_test_user1"
U2 = "revision_test_user2"


@pytest.fixture()
def two_users():
    init_db()
    ids = []
    for name, email in ((U1, "rev1@example.com"), (U2, "rev2@example.com")):
        if username_exists(name):
            delete_user_account(get_user_by_username(name)["id"])
        ids.append(create_user(name, email, hash_password("test1234"), name))
    yield ids
    for uid in ids:
        delete_user_account(uid)


def test_revision_persists_and_increments(two_users):
    uid, _ = two_users
    r0 = get_data_revision(uid)
    assert bump_data_revision(uid, include_household=False) == r0 + 1
    assert get_data_revision(uid) == r0 + 1


def test_recreated_accounts_get_distinct_cache_namespaces():
    name = "revision_recreated_user"
    if username_exists(name):
        delete_user_account(get_user_by_username(name)["id"])
    first = create_user(name, "revision-recreated@example.com",
                        hash_password("test1234"), name)
    first_revision = get_data_revision(first)
    delete_user_account(first)
    second = create_user(name, "revision-recreated@example.com",
                         hash_password("test1234"), name)
    try:
        assert get_data_revision(second) != first_revision
    finally:
        delete_user_account(second)


def test_household_member_bump_invalidates_all(two_users):
    uid_a, uid_b = two_users
    hh_id, code = create_household(uid_a, "Rev Test Home")
    assert join_household(uid_b, code)

    r_a, r_b = get_data_revision(uid_a), get_data_revision(uid_b)
    # A write by member A bumps member B's revision too.
    bump_data_revision(uid_a, include_household=True)
    assert get_data_revision(uid_a) == r_a + 1
    assert get_data_revision(uid_b) == r_b + 1
