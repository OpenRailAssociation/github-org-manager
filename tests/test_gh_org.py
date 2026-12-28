# SPDX-FileCopyrightText: 2026 chenjiasheng
#
# SPDX-License-Identifier: Apache-2.0

"""Unit tests for GHorg user resolution and error handling."""

import logging
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import MagicMock

from github.GithubException import UnknownObjectException

from gh_org_mgr._gh_org import GHorg


@contextmanager
def _assert_system_exit(expected_code: int = 1) -> Iterator[None]:
    """Assert that the wrapped block exits via SystemExit with expected_code."""
    exit_code: int | str | None = None
    exited = False
    try:
        yield
    except SystemExit as exc:
        exited = True
        exit_code = exc.code

    if not exited:
        msg = f"Expected SystemExit({expected_code}), but no SystemExit was raised"
        raise AssertionError(msg)
    if exit_code != expected_code:
        msg = f"Expected SystemExit({expected_code}), got SystemExit({exit_code!r})"
        raise AssertionError(msg)


def _make_user(login: str, *, inherited: bool = False) -> MagicMock:
    """Create a mock GitHub NamedUser object."""
    user = MagicMock()
    user.login = login
    user._rawData = {"inherited": inherited}  # noqa: SLF001
    return user


def _make_team(
    name: str,
    *,
    members: list[MagicMock] | None = None,
    maintainers: list[MagicMock] | None = None,
) -> MagicMock:
    """Create a mock GitHub Team object."""
    team = MagicMock()
    team.name = name
    role_members = {
        "member": members or [],
        "maintainer": maintainers or [],
    }
    team.get_members.side_effect = lambda role: role_members[role]
    team.has_in_members.return_value = True
    return team


def _not_found_error() -> UnknownObjectException:
    """Create a GitHub 404 UnknownObjectException."""
    return UnknownObjectException(
        status=404,
        data={"message": "Not Found"},
        headers={},
    )


class TestNonExistentUserExit(unittest.TestCase):
    """Tests ensuring non-existent GitHub users abort execution with non-zero exit."""

    def test_resolve_gh_username_returns_user_when_found(self) -> None:
        """An existing GitHub user is resolved and returned."""
        org = GHorg()
        org.gh = MagicMock()
        alice = _make_user("alice")
        org.gh.get_user.return_value = alice

        resolved = org._resolve_gh_username("alice", "NGE")  # noqa: SLF001

        assert resolved is alice
        org.gh.get_user.assert_called_once_with("alice")

    def test_resolve_gh_username_exits_when_user_not_found(self) -> None:
        """A non-existent GitHub user logs a critical error and exits with code 1."""
        org = GHorg()
        org.gh = MagicMock()
        org.gh.get_user.side_effect = _not_found_error()

        with (
            self.assertLogs(level=logging.CRITICAL) as logs,
            _assert_system_exit(1),
        ):
            org._resolve_gh_username("ue72907", "NGE")  # noqa: SLF001

        assert any("ue72907" in msg and "NGE" in msg for msg in logs.output)

    def test_sync_teams_members_aborts_on_nonexistent_user(self) -> None:
        """sync_teams_members aborts immediately instead of continuing to other teams."""
        org = GHorg()
        org.gh = MagicMock()
        org.org = MagicMock()
        org.org.get_members.return_value = []
        org.org.invitations.return_value = []

        team_nge = _make_team("NGE")
        team_other = _make_team("OtherTeam")
        org.current_teams = {
            team_nge: {"members": {}, "repos": {}},
            team_other: {"members": {}, "repos": {}},
        }
        org.configured_teams = {
            "NGE": {"member": ["ue72907"]},
            "OtherTeam": {"member": ["bob"]},
        }

        bob = _make_user("bob")

        def get_user(username: str) -> MagicMock:
            if username == "ue72907":
                raise _not_found_error()
            if username == "bob":
                return bob
            msg = f"Unexpected username lookup: {username}"
            raise AssertionError(msg)

        org.gh.get_user.side_effect = get_user

        with (
            self.assertLogs(level=logging.CRITICAL) as logs,
            _assert_system_exit(1),
        ):
            org.sync_teams_members(dry=False)

        assert any("ue72907" in msg and "NGE" in msg for msg in logs.output)
        team_nge.add_membership.assert_not_called()
        team_other.get_members.assert_not_called()
        team_other.add_membership.assert_not_called()

    def test_sync_teams_members_dry_run_aborts_on_nonexistent_user(self) -> None:
        """sync_teams_members also aborts in dry-run mode when a user does not exist."""
        org = GHorg()
        org.gh = MagicMock()
        org.org = MagicMock()
        org.org.get_members.return_value = []
        org.org.invitations.return_value = []

        team_nge = _make_team("NGE")
        org.current_teams = {team_nge: {"members": {}, "repos": {}}}
        org.configured_teams = {"NGE": {"member": ["ue72907"]}}
        org.gh.get_user.side_effect = _not_found_error()

        with (
            self.assertLogs(level=logging.CRITICAL) as logs,
            _assert_system_exit(1),
        ):
            org.sync_teams_members(dry=True)

        assert any("ue72907" in msg and "NGE" in msg for msg in logs.output)

    def test_sync_org_owners_aborts_on_nonexistent_owner(self) -> None:
        """sync_org_owners aborts with exit code 1 if a configured owner does not exist."""
        org = GHorg()
        org.gh = MagicMock()
        org.org = MagicMock()

        existing_owner = _make_user("existing-owner")
        org.org.get_members.return_value = [existing_owner]
        org.configured_org_owners = ["existing-owner", "ghost-owner"]
        org.gh.get_user.side_effect = _not_found_error()

        with (
            self.assertLogs(level=logging.CRITICAL) as logs,
            _assert_system_exit(1),
        ):
            org.sync_org_owners(dry=False)

        assert any("ghost-owner" in msg and "<org owners>" in msg for msg in logs.output)
        org.org.add_to_members.assert_not_called()

    def test_sync_teams_members_succeeds_for_valid_users(self) -> None:
        """Valid member additions, role updates, and removals still work normally."""
        org = GHorg()
        org.gh = MagicMock()
        org.org = MagicMock()
        org.org.get_members.return_value = []
        org.org.invitations.return_value = []

        alice = _make_user("alice")
        bob = _make_user("bob")
        charlie = _make_user("charlie")
        users_by_login = {
            "alice": alice,
            "bob": bob,
            "charlie": charlie,
        }
        org.gh.get_user.side_effect = lambda username: users_by_login[username]

        team = _make_team("Core", members=[bob, charlie])
        org.current_teams = {team: {"members": {}, "repos": {}}}
        org.configured_teams = {
            "Core": {
                "member": ["alice"],
                "maintainer": ["bob"],
            }
        }

        org.sync_teams_members(dry=False)

        team.add_membership.assert_any_call(member=alice, role="member")
        team.add_membership.assert_any_call(member=bob, role="maintainer")
        team.remove_membership.assert_called_once_with(charlie)
        assert org.stats.teams["Core"].added_members == ["alice"]
        assert org.stats.teams["Core"].changed_members_role == ["bob"]
        assert org.stats.teams["Core"].removed_members == ["charlie"]

    def test_sync_org_owners_succeeds_for_valid_users(self) -> None:
        """Valid org owner additions and degradations still work normally."""
        org = GHorg()
        org.gh = MagicMock()
        org.org = MagicMock()

        old_owner = _make_user("old-owner")
        new_owner = _make_user("new-owner")
        authed_user = _make_user("bot-user")
        users_by_login = {
            "old-owner": old_owner,
            "new-owner": new_owner,
        }

        def get_user(username: str | None = None) -> MagicMock:
            if username is None:
                return authed_user
            return users_by_login[username]

        org.gh.get_user.side_effect = get_user
        org.org.get_members.return_value = [old_owner]
        org.configured_org_owners = ["new-owner"]

        org.sync_org_owners(dry=False)

        org.org.add_to_members.assert_any_call(new_owner, "admin")
        org.org.add_to_members.assert_any_call(old_owner, "member")
        assert org.stats.added_owners == ["new-owner"]
        assert org.stats.degraded_owners == ["old-owner"]
