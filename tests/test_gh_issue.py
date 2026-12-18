import http
from unittest import mock

import aiohttp
import gidgethub
import pytest
from gidgethub import sansio

from bedevere import gh_issue


class FakeGH:
    def __init__(self, *, getitem=None, getitem_by_url=None, post=None, patch=None):
        self._getitem_return = getitem
        self._getitem_by_url = getitem_by_url or {}
        self._post_return = post
        self._patch_return = patch
        self.post_url = []
        self.post_data = []
        self.patch_url = []
        self.patch_data = []
        self.delete_urls = []

    async def getitem(self, url):
        if url in self._getitem_by_url:
            return self._getitem_by_url[url]
        if isinstance(self._getitem_return, Exception):
            raise self._getitem_return
        return self._getitem_return

    async def post(self, url, *, data):
        self.post_url.append(url)
        self.post_data.append(data)
        return self._post_return

    async def patch(self, url, *, data):
        self.patch_url.append(url)
        self.patch_data.append(data)
        return self._patch_return

    async def delete(self, url, url_vars):
        self.delete_urls.append(sansio.format_url(url, url_vars))


@pytest.fixture
async def issue_number():
    return 1234


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
async def test_set_status_failure(action, monkeypatch):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    data = {
        "action": action,
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": "No issue in title",
            "issue_url": "issue URL",
            "url": "url",
            "number": 1234,
        },
    }
    issue_data = {
        "url": "url",
        "labels": [
            {"name": "non-trivial"},
        ],
    }
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh, session=None)
    status = gh.post_data[0]
    assert status["state"] == "failure"
    assert status["target_url"].startswith("https://devguide.python.org")
    assert status["context"] == "bedevere/issue-number"
    gh_issue._validate_issue_number.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
async def test_set_status_failure_via_issue_not_found_on_github(action, monkeypatch):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=False)
    )

    data = {
        "action": action,
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": "gh-123: Invalid issue number",
            "issue_url": "issue URL",
            "url": "url",
            "number": 1234,
        },
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    async with aiohttp.ClientSession() as session:
        await gh_issue.router.dispatch(event, gh, session=session)
    status = gh.post_data[0]
    assert status["state"] == "failure"
    assert status["target_url"] == "https://github.com/python/cpython/issues/123"
    assert status["context"] == "bedevere/issue-number"
    assert status["description"] == "GH Issue #123 is not valid."


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
async def test_set_status_success_issue_found_on_bpo(action):
    data = {
        "action": action,
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": "bpo-12345: An issue on b.p.o",
            "issue_url": "issue URL",
            "url": "url",
            "number": 1234,
        },
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    async with aiohttp.ClientSession() as session:
        await gh_issue.router.dispatch(event, gh, session=session)
    status = gh.post_data[0]
    assert status["state"] == "success"
    assert status["target_url"].endswith("bpo=12345")
    assert "12345" in status["description"]
    assert status["context"] == "bedevere/issue-number"
    assert "git-sha" in gh.post_url[0]

    assert len(gh.patch_data) == 0
    assert len(gh.patch_url) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
async def test_set_status_success(action, monkeypatch):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    data = {
        "action": action,
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "url": "",
            "title": "[3.6] gh-1234: an issue!",
            "issue_url": "issue URL",
            "number": 1234,
        },
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh, session=None)
    status = gh.post_data[0]
    assert status["state"] == "success"
    assert status["target_url"] == "https://github.com/python/cpython/issues/1234"
    assert "1234" in status["description"]
    assert status["context"] == "bedevere/issue-number"
    assert "git-sha" in gh.post_url[0]
    gh_issue._validate_issue_number.assert_awaited_with(
        gh, 1234, session=None, kind="gh"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
async def test_set_status_success_issue_found_on_gh(action, monkeypatch, issue_number):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    data = {
        "action": action,
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": f"gh-{issue_number}: an issue!",
            "url": "url",
            "issue_url": "issue URL",
            "number": 1234,
        },
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    async with aiohttp.ClientSession() as session:
        await gh_issue.router.dispatch(event, gh, session=session)
    status = gh.post_data[0]
    assert status["state"] == "success"
    assert (
        status["target_url"]
        == f"https://github.com/python/cpython/issues/{issue_number}"
    )
    assert str(issue_number) in status["description"]
    assert status["context"] == "bedevere/issue-number"
    assert "git-sha" in gh.post_url[0]

    assert len(gh.patch_data) > 0
    assert f"<!-- gh-issue-number: gh-{issue_number} -->" in gh.patch_data[0]["body"]
    assert (
        "\n\n<!-- gh-linked-prs -->\n"
        f"### Linked PRs\n* gh-{issue_number}\n"
        "<!-- /gh-linked-prs -->\n"
    ) in gh.patch_data[1]["body"]
    assert len(gh.patch_url) == 2
    assert gh.patch_url[0] == data["pull_request"]["url"]
    assert gh.patch_url[1] == issue_data["url"]


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
async def test_set_status_success_issue_found_on_gh_ignore_case(
    action, monkeypatch, issue_number
):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    data = {
        "action": action,
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": f"GH-{issue_number}: an issue!",
            "url": "url",
            "issue_url": "issue URL",
            "number": 1234,
        },
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    async with aiohttp.ClientSession() as session:
        await gh_issue.router.dispatch(event, gh, session=session)
    status = gh.post_data[0]
    assert status["state"] == "success"
    assert (
        status["target_url"]
        == f"https://github.com/python/cpython/issues/{issue_number}"
    )
    assert str(issue_number) in status["description"]
    assert status["context"] == "bedevere/issue-number"
    assert "git-sha" in gh.post_url[0]

    assert len(gh.patch_data) > 0
    assert f"<!-- gh-issue-number: gh-{issue_number} -->" in gh.patch_data[0]["body"]
    assert (
        "\n\n<!-- gh-linked-prs -->\n"
        f"### Linked PRs\n* gh-{issue_number}\n"
        "<!-- /gh-linked-prs -->\n"
    ) in gh.patch_data[1]["body"]
    assert len(gh.patch_url) == 2
    assert gh.patch_url[0] == data["pull_request"]["url"]
    assert gh.patch_url[1] == issue_data["url"]


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["opened"])
@pytest.mark.parametrize(
    "pr_labels, issue_labels, expected_pr_labels_posted, expected_removed",
    [
        pytest.param([], ["type-feature", "3.15"], ["type-feature"], [], id="copied"),
        pytest.param(["type-feature"], ["type-feature"], None, [], id="already-on-pr"),
        pytest.param([], [], None, [], id="issue-unlabeled"),
        pytest.param(
            ["type-bug", "type-security", "docs"],
            [],
            None,
            [],
            id="issue-without-type-keeps-pr-type",
        ),
        pytest.param(
            ["type-refactor", "skip news"],
            ["type-feature"],
            ["type-feature"],
            [],
            id="pr-type-kept",
        ),
        pytest.param(
            ["type-bug", "type-security"],
            ["type-bug", "type-security"],
            None,
            [],
            id="same-types",
        ),
        pytest.param(
            ["docs"],
            [
                "type-crash",
                "topic-asyncio",
                "OS-windows",
                "docs",
                "interpreter-core",
                "stdlib",
                "easy",
                "3.15",
                "triaged",
                "release-blocker",
            ],
            [
                "OS-windows",
                "easy",
                "interpreter-core",
                "stdlib",
                "topic-asyncio",
                "type-crash",
            ],
            [],
            id="missing-synced-labels",
        ),
        pytest.param([], ["3.15", "triaged"], None, [], id="no-synced-labels"),
    ],
)
async def test_labels_copied_from_issue(
    action,
    pr_labels,
    issue_labels,
    expected_pr_labels_posted,
    expected_removed,
    monkeypatch,
    issue_number,
):
    # Arrange
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    data = {
        "action": action,
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": f"gh-{issue_number}: a change",
            "url": "url",
            "issue_url": "issue URL",
            "number": 1234,
        },
    }
    pr_issue_data = {
        "url": "url",
        "labels_url": "labels URL{/name}",
        "labels": [{"name": name} for name in pr_labels],
    }
    linked_issue_data = {
        "url": f"https://api.github.com/repos/python/cpython/issues/{issue_number}",
        "labels": [{"name": name} for name in issue_labels],
    }
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(
        getitem=pr_issue_data,
        getitem_by_url={linked_issue_data["url"]: linked_issue_data},
    )

    # Act
    await gh_issue.router.dispatch(event, gh, session=None)

    # Assert
    if expected_pr_labels_posted:
        assert gh.post_url[0] == "labels URL{/name}"
        assert gh.post_data[0] == expected_pr_labels_posted
        assert len(gh.post_data) == 2
    else:
        assert len(gh.post_data) == 1
    assert gh.post_data[-1]["state"] == "success"
    assert gh.delete_urls == [
        f"https://api.github.com/labels URL/{name}" for name in expected_removed
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
async def test_set_status_success_via_skip_issue_label(action, monkeypatch):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    data = {
        "action": action,
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": "No issue in title",
            "issue_url": "issue URL",
            "url": "url",
            "number": 1234,
        },
    }
    issue_data = {
        "url": "url",
        "labels": [
            {"name": "skip issue"},
        ],
    }
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh, session=None)
    status = gh.post_data[0]
    assert status["state"] == "success"
    assert status["context"] == "bedevere/issue-number"
    assert "git-sha" in gh.post_url[0]
    gh_issue._validate_issue_number.assert_not_awaited()

    assert len(gh.patch_data) == 0
    assert len(gh.patch_url) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
async def test_set_status_success_via_skip_issue_label_pr_in_title(action, monkeypatch):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=False)
    )
    data = {
        "action": action,
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": "GH-93644: An issue with a PR as issue number",
            "issue_url": "issue URL",
            "url": "url",
            "number": 1234,
        },
    }
    issue_data = {
        "url": "url",
        "labels": [
            {"name": "skip issue"},
        ],
    }
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh, session=None)
    status = gh.post_data[0]
    assert status["state"] == "success"
    assert status["context"] == "bedevere/issue-number"
    assert "git-sha" in gh.post_url[0]
    gh_issue._validate_issue_number.assert_not_awaited()

    assert len(gh.patch_data) == 0
    assert len(gh.patch_url) == 0


@pytest.mark.asyncio
async def test_edit_title(monkeypatch, issue_number):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    data = {
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": f"gh-{issue_number}: an issue!",
            "url": "url",
            "issue_url": "issue URL",
            "number": 1234,
        },
        "action": "edited",
        "changes": {"title": "thingy"},
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh, session=None)
    assert len(gh.post_data) == 1
    gh_issue._validate_issue_number.assert_awaited_with(
        gh, issue_number, session=None, kind="gh"
    )


@pytest.mark.asyncio
async def test_no_body_when_edit_title(monkeypatch, issue_number):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    data = {
        "action": "edited",
        "pull_request": {
            "url": "https://api.github.com/repos/python/cpython/pulls/5291",
            "title": f"gh-{issue_number}: Fix @asyncio.coroutine debug mode bug",
            "body": None,
            "issue_url": "issue URL",
            "statuses_url": "https://api.github.com/repos/python/cpython/statuses/98d60953c85df9f0f28e04322a4c4ebec7b180f4",
            "number": 1234,
        },
        "changes": {
            "title": f"gh-{issue_number}: Fix @asyncio.coroutine debug mode bug exposed by #5250."
        },
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh, session=None)
    gh_issue._validate_issue_number.assert_awaited_with(
        gh, issue_number, session=None, kind="gh"
    )

    assert len(gh.patch_data) > 0
    assert f"<!-- gh-issue-number: gh-{issue_number} -->" in gh.patch_data[0]["body"]
    assert (
        "\n\n<!-- gh-linked-prs -->\n"
        f"### Linked PRs\n* gh-{issue_number}\n"
        "<!-- /gh-linked-prs -->\n"
    ) in gh.patch_data[1]["body"]
    assert len(gh.patch_url) == 2
    assert gh.patch_url[0] == data["pull_request"]["url"]
    assert gh.patch_url[1] == issue_data["url"]


@pytest.mark.asyncio
async def test_edit_other_than_title(monkeypatch):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    data = {
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": "bpo-1234: an issue!",
            "url": "url",
            "issue_url": "issue URL",
            "number": 1234,
        },
        "action": "edited",
        "changes": {"stuff": "thingy"},
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh, session=None)
    assert len(gh.post_data) == 0
    gh_issue._validate_issue_number.assert_not_awaited()

    assert len(gh.patch_data) == 0
    assert len(gh.patch_url) == 0


@pytest.mark.asyncio
async def test_new_label_skip_issue_no_issue():
    data = {
        "action": "labeled",
        "label": {"name": "skip issue"},
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": "An easy fix",
            "url": "url",
            "issue_url": "issue URL",
            "number": 1234,
        },
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh)
    assert gh.post_data[0]["state"] == "success"
    assert "git-sha" in gh.post_url[0]


@pytest.mark.asyncio
async def test_new_label_skip_issue_with_issue_number():
    data = {
        "action": "labeled",
        "label": {"name": "skip issue"},
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": "Revert gh-1234: revert an easy fix",
            "url": "url",
            "issue_url": "issue URL",
            "number": 1234,
        },
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh)
    status = gh.post_data[0]
    assert status["state"] == "success"
    assert status["target_url"] == "https://github.com/python/cpython/issues/1234"
    assert "1234" in status["description"]
    assert status["context"] == "bedevere/issue-number"
    assert "git-sha" in gh.post_url[0]


@pytest.mark.asyncio
async def test_new_label_skip_issue_with_issue_number_ignore_case():
    data = {
        "action": "labeled",
        "label": {"name": "skip issue"},
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": "Revert Gh-1234: revert an easy fix",
            "url": "url",
            "issue_url": "issue URL",
            "number": 1234,
        },
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh)
    status = gh.post_data[0]
    assert status["state"] == "success"
    assert status["target_url"] == "https://github.com/python/cpython/issues/1234"
    assert "1234" in status["description"]
    assert status["context"] == "bedevere/issue-number"
    assert "git-sha" in gh.post_url[0]


@pytest.mark.asyncio
async def test_new_label_not_skip_issue():
    data = {
        "action": "labeled",
        "label": {"name": "non-trivial"},
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "url": "url",
            "issue_url": "issue URL",
            "number": 1234,
        },
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh)
    assert len(gh.post_data) == 0


@pytest.mark.asyncio
async def test_removed_label_from_label_deletion(monkeypatch):
    """When a label is completely deleted from a repo, it triggers an 'unlabeled'
    event, but the payload has no details about the removed label."""
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    data = {
        "action": "unlabeled",
        # No "label" key.
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": "gh-1234: an issue!",
            "url": "url",
            "issue_url": "issue URL",
            "number": 1234,
        },
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh, session=None)
    assert len(gh.post_data) == 0
    gh_issue._validate_issue_number.assert_not_awaited()


@pytest.mark.asyncio
async def test_removed_label_skip_issue(monkeypatch):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    data = {
        "action": "unlabeled",
        "label": {"name": "skip issue"},
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": "gh-1234: an issue!",
            "url": "url",
            "issue_url": "issue URL",
            "number": 1234,
        },
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh, session=None)
    status = gh.post_data[0]
    assert status["state"] == "success"
    assert status["target_url"] == "https://github.com/python/cpython/issues/1234"
    assert "1234" in status["description"]
    assert status["context"] == "bedevere/issue-number"
    assert "git-sha" in gh.post_url[0]
    gh_issue._validate_issue_number.assert_awaited_with(
        gh, 1234, session=None, kind="gh"
    )


@pytest.mark.asyncio
async def test_removed_label_non_skip_issue(monkeypatch):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    data = {
        "action": "unlabeled",
        "label": {"name": "non-trivial"},
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "url": "url",
            "issue_url": "issue URL",
            "number": 1234,
        },
    }
    issue_data = {"url": "url", "labels": []}
    event = sansio.Event(data, event="pull_request", delivery_id="12345")
    gh = FakeGH(getitem=issue_data)
    await gh_issue.router.dispatch(event, gh, session=None)
    assert len(gh.post_data) == 0
    gh_issue._validate_issue_number.assert_not_awaited()


@pytest.mark.asyncio
async def test_validate_issue_number_valid_on_github():
    gh = FakeGH(getitem={"number": 123})
    async with aiohttp.ClientSession() as session:
        response = await gh_issue._validate_issue_number(gh, 123, session=session)
    assert response is True


@pytest.mark.asyncio
async def test_validate_issue_number_valid_on_bpo():
    gh = FakeGH(getitem={"number": 1234})
    async with aiohttp.ClientSession() as session:
        response = await gh_issue._validate_issue_number(
            gh, 1234, kind="bpo", session=session
        )
    assert response is True


@pytest.mark.asyncio
async def test_validate_issue_number_is_pr_on_github():
    gh = FakeGH(
        getitem={
            "number": 123,
            "pull_request": {
                "html_url": "https://github.com/python/cpython/pull/123",
                "url": "url",
                "number": 1234,
            },
        }
    )
    async with aiohttp.ClientSession() as session:
        response = await gh_issue._validate_issue_number(gh, 123, session=session)
    assert response is False


@pytest.mark.asyncio
async def test_validate_issue_number_is_not_valid():
    gh = FakeGH(getitem=gidgethub.BadRequest(status_code=http.HTTPStatus(404)))
    async with aiohttp.ClientSession() as session:
        response = await gh_issue._validate_issue_number(gh, 123, session=session)
    assert response is False


@pytest.mark.asyncio
async def test_validate_issue_number_coverage100():
    gh = FakeGH(getitem={"number": 1234})
    async with aiohttp.ClientSession() as session:
        with pytest.raises(ValueError):
            await gh_issue._validate_issue_number(
                gh, 123, session=session, kind="invalid"  # type: ignore
            )


PR_API = "https://api.github.com/repos/python/cpython/issues/{}"
PR_LABELS_URL = PR_API + "/labels{{/name}}"


def _pr_issue(number, *, title, labels=(), state="open", is_pr=True):
    data = {
        "number": number,
        "url": PR_API.format(number),
        "labels_url": PR_LABELS_URL.format(number),
        "title": title,
        "state": state,
        "labels": [{"name": name} for name in labels],
    }
    if is_pr:
        data["pull_request"] = {"url": "pulls url"}
    return data


def _linked_issue(number, *, labels=(), body=None, is_pr=False):
    data = {
        "number": number,
        "url": PR_API.format(number),
        "repository_url": "https://api.github.com/repos/python/cpython",
        "labels": [{"name": name} for name in labels],
        "body": body,
    }
    if is_pr:
        data["pull_request"] = {"url": "pulls url"}
    return data


@pytest.mark.parametrize(
    "name, expected",
    [
        ("topic-asyncio", True),
        ("OS-windows", True),
        ("type-feature", True),
        ("type-bug", True),
        ("type-security", True),
        ("docs", True),
        ("interpreter-core", True),
        ("easy", True),
        ("3.15", False),
        ("triaged", False),
        ("skip news", False),
        ("awaiting review", False),
        ("needs backport to 3.14", False),
    ],
)
def test_is_synced_label(name, expected):
    assert gh_issue.is_synced_label(name) is expected


@pytest.mark.parametrize(
    "body, expected",
    [
        (None, []),
        ("", []),
        ("Mentions gh-1 outside the list", []),
        (
            "Text gh-1\n\n<!-- gh-linked-prs -->\n### Linked PRs\n"
            "* gh-10\n* gh-11\n* gh-10\n<!-- /gh-linked-prs -->\n",
            [10, 11],
        ),
        (
            "<!-- gh-pr-number: gh-5 -->\n* PR: gh-5\n<!-- /gh-pr-number -->\n"
            "<!-- gh-pr-number: gh-6 -->\n* PR: gh-6\n<!-- /gh-pr-number -->\n",
            [5, 6],
        ),
    ],
)
def test_linked_pr_numbers(body, expected):
    assert gh_issue.linked_pr_numbers(body) == expected


LINKED_BODY = (
    "<!-- gh-linked-prs -->\n### Linked PRs\n"
    "* gh-10\n* gh-11\n* gh-12\n* gh-13\n* gh-14\n* gh-15\n* gh-16\n"
    "<!-- /gh-linked-prs -->\n"
)


def _issue_label_event(action, label, *, issue):
    data = {"action": action, "issue": issue, "label": {"name": label}}
    return sansio.Event(data, event="issues", delivery_id="12345")


def _linked_prs_gh(issue):
    """PRs linked from LINKED_BODY: only gh-10 and gh-11 should be labeled."""
    by_url = {
        # The handler reads the latest labels of the issue.
        issue["url"]: issue,
        PR_API.format(10): _pr_issue(10, title="gh-1: fix", labels=["type-bug"]),
        PR_API.format(11): _pr_issue(
            11, title="[3.14] gh-1: fix (GH-10)", labels=["topic-asyncio"]
        ),
        # Closed PR.
        PR_API.format(12): _pr_issue(12, title="gh-1: fix", state="closed"),
        # Relinked to another issue.
        PR_API.format(13): _pr_issue(13, title="gh-2: fix"),
        # Not a PR.
        PR_API.format(14): _pr_issue(14, title="gh-1: fix", is_pr=False),
        # Unlinked from any issue.
        PR_API.format(16): _pr_issue(16, title="fix without an issue"),
    }
    # gh-15 is missing.
    return FakeGH(
        getitem=gidgethub.BadRequest(status_code=http.HTTPStatus(404)),
        getitem_by_url=by_url,
    )


@pytest.mark.asyncio
async def test_issue_labeled_copies_labels_to_linked_prs():
    issue = _linked_issue(1, labels=["topic-asyncio", "docs"], body=LINKED_BODY)
    event = _issue_label_event("labeled", "topic-asyncio", issue=issue)
    gh = _linked_prs_gh(issue)
    await gh_issue.router.dispatch(event, gh)
    # Only the added label: docs may have been removed from the PRs on purpose.
    assert gh.post_url == [PR_LABELS_URL.format(10)]
    assert gh.post_data == [["topic-asyncio"]]
    # The label isn't a type: the PR keeps its own.
    assert gh.delete_urls == []


@pytest.mark.asyncio
async def test_issue_labeled_uses_latest_issue_labels():
    issue = _linked_issue(1, labels=[], body=LINKED_BODY)
    stale = _linked_issue(1, labels=["topic-asyncio"], body=LINKED_BODY)
    event = _issue_label_event("labeled", "topic-asyncio", issue=stale)
    gh = _linked_prs_gh(issue)
    await gh_issue.router.dispatch(event, gh)
    assert gh.post_data == []


@pytest.mark.asyncio
async def test_issue_type_labeled_keeps_pr_type():
    issue = _linked_issue(1, labels=["type-feature"], body=LINKED_BODY)
    event = _issue_label_event("labeled", "type-feature", issue=issue)
    gh = _linked_prs_gh(issue)
    await gh_issue.router.dispatch(event, gh)
    assert gh.post_url == [PR_LABELS_URL.format(10), PR_LABELS_URL.format(11)]
    assert gh.post_data == [["type-feature"], ["type-feature"]]
    # type-bug goes when it is removed from the issue.
    assert gh.delete_urls == []


@pytest.mark.asyncio
async def test_issue_type_labeled_keeps_other_issue_types():
    issue = _linked_issue(1, labels=["type-bug", "type-security"], body=LINKED_BODY)
    event = _issue_label_event("labeled", "type-security", issue=issue)
    gh = _linked_prs_gh(issue)
    await gh_issue.router.dispatch(event, gh)
    assert gh.post_data == [["type-security"], ["type-security"]]
    assert gh.delete_urls == []


@pytest.mark.asyncio
async def test_issue_type_changed_removes_old_type_from_prs():
    # type-bug was replaced with type-feature on the issue.
    issue = _linked_issue(1, labels=["type-feature"], body=LINKED_BODY)
    event = _issue_label_event("unlabeled", "type-bug", issue=issue)
    gh = _linked_prs_gh(issue)
    await gh_issue.router.dispatch(event, gh)
    assert gh.post_data == []
    assert gh.delete_urls == [PR_API.format(10) + "/labels/type-bug"]


@pytest.mark.asyncio
async def test_issue_type_readded_keeps_pr_type():
    issue = _linked_issue(1, labels=["type-bug"], body=LINKED_BODY)
    event = _issue_label_event("unlabeled", "type-bug", issue=issue)
    gh = _linked_prs_gh(issue)
    await gh_issue.router.dispatch(event, gh)
    assert gh.post_data == []
    assert gh.delete_urls == []


@pytest.mark.asyncio
async def test_issue_last_type_unlabeled_keeps_pr_type():
    issue = _linked_issue(1, body=LINKED_BODY)
    event = _issue_label_event("unlabeled", "type-bug", issue=issue)
    gh = _linked_prs_gh(issue)
    await gh_issue.router.dispatch(event, gh)
    assert gh.post_data == []
    assert gh.delete_urls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "action, label",
    [
        ("labeled", "triaged"),
        ("unlabeled", "triaged"),
        # Labels other than type-* are never removed from PRs.
        ("unlabeled", "topic-asyncio"),
    ],
)
async def test_issue_label_change_ignored(action, label):
    issue = _linked_issue(1, labels=["type-feature", "docs"], body=LINKED_BODY)
    event = _issue_label_event(action, label, issue=issue)
    gh = _linked_prs_gh(issue)
    await gh_issue.router.dispatch(event, gh)
    assert gh.post_data == []
    assert gh.delete_urls == []


@pytest.mark.asyncio
async def test_issue_label_deleted_from_repo():
    issue = _linked_issue(1, labels=["type-feature"], body=LINKED_BODY)
    data = {"action": "unlabeled", "issue": issue}
    event = sansio.Event(data, event="issues", delivery_id="12345")
    gh = _linked_prs_gh(issue)
    await gh_issue.router.dispatch(event, gh)
    assert gh.post_data == []
    assert gh.delete_urls == []


@pytest.mark.asyncio
async def test_issue_label_event_for_pr_is_ignored():
    issue = _linked_issue(1, labels=["docs"], body=LINKED_BODY, is_pr=True)
    event = _issue_label_event("labeled", "docs", issue=issue)
    gh = _linked_prs_gh(issue)
    await gh_issue.router.dispatch(event, gh)
    assert gh.post_data == []


def _relink_event(old_title, new_title):
    data = {
        "action": "edited",
        "pull_request": {
            "statuses_url": "https://api.github.com/blah/blah/git-sha",
            "title": new_title,
            "url": "pr url",
            "issue_url": PR_API.format(100),
            "number": 100,
            "body": "gh-1 gh-2 gh-3",
        },
        "changes": {"title": {"from": old_title}},
    }
    return sansio.Event(data, event="pull_request", delivery_id="12345")


def _relink_gh(pr_labels):
    by_url = {
        PR_API.format(100): _pr_issue(100, title="", labels=pr_labels),
        PR_API.format(1): _linked_issue(
            1, labels=["topic-asyncio", "type-bug", "docs", "triaged"], body="gh-100"
        ),
        PR_API.format(2): _linked_issue(
            2, labels=["type-bug", "OS-windows"], body="gh-100"
        ),
        PR_API.format(3): _linked_issue(3, is_pr=True),
        PR_API.format(4): _linked_issue(4, labels=["type-feature"], body="gh-100"),
        PR_API.format(5): _linked_issue(5, labels=["topic-IO"], body="gh-100"),
    }
    return FakeGH(
        getitem=gidgethub.BadRequest(status_code=http.HTTPStatus(404)),
        getitem_by_url=by_url,
    )


@pytest.mark.asyncio
async def test_relink_adds_new_issue_labels(monkeypatch):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    gh = _relink_gh(["topic-asyncio", "type-bug", "docs", "triaged", "skip news"])
    await gh_issue.router.dispatch(
        _relink_event("gh-1: fix", "gh-2: fix"), gh, session=None
    )
    assert gh.post_url[0] == PR_LABELS_URL.format(100)
    assert gh.post_data[0] == ["OS-windows"]
    assert gh.post_data[-1]["state"] == "success"
    # Labels from the previous issue stay; the type is the same.
    assert gh.delete_urls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "old_title, new_title, expected_posted, expected_removed",
    [
        pytest.param(
            "gh-4: fix",
            "gh-2: fix",
            ["OS-windows", "type-bug"],
            ["type-feature"],
            id="old-type-replaced",
        ),
        pytest.param(
            "gh-4: fix", "gh-5: fix", ["topic-IO"], [], id="new-issue-without-type"
        ),
        pytest.param(
            "gh-3: fix", "gh-2: fix", ["OS-windows", "type-bug"], [], id="old-is-a-pr"
        ),
        pytest.param(
            "gh-404: fix",
            "gh-2: fix",
            ["OS-windows", "type-bug"],
            [],
            id="old-missing",
        ),
    ],
)
async def test_relink_replaces_old_issue_type(
    monkeypatch, old_title, new_title, expected_posted, expected_removed
):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    # type-refactor was set on the PR by a maintainer.
    gh = _relink_gh(["type-feature", "type-refactor"])
    await gh_issue.router.dispatch(
        _relink_event(old_title, new_title), gh, session=None
    )
    assert gh.post_data[0] == expected_posted
    assert gh.delete_urls == [
        PR_API.format(100) + f"/labels/{name}" for name in expected_removed
    ]


def _set_type_gh(issue):
    return FakeGH(
        getitem=gidgethub.BadRequest(status_code=http.HTTPStatus(404)),
        getitem_by_url={issue["url"]: issue},
    )


COMMENTS_URL = PR_API.format(1) + "/comments"
HINT = (
    "If this is not a security issue, please change the type of this issue "
    "back and move the NEWS entry out of the `Security` section."
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "issue_labels, expected_comment, expected_removed",
    [
        pytest.param(
            ["type-bug", "topic-SSL"],
            "Bedevere changed the type of this issue from `type-bug` to "
            "`type-security`",
            ["type-bug"],
            id="from-bug",
        ),
        pytest.param(
            ["type-bug", "type-crash"],
            "Bedevere changed the type of this issue from `type-bug`, "
            "`type-crash` to `type-security`",
            ["type-bug", "type-crash"],
            id="from-two-types",
        ),
        pytest.param(
            [],
            "Bedevere labeled this issue `type-security`",
            [],
            id="no-type",
        ),
        pytest.param(
            ["type-bug", "type-security"], None, ["type-bug"], id="already-security"
        ),
        pytest.param(["type-security"], None, [], id="only-security"),
    ],
)
async def test_escalate_to_security(issue_labels, expected_comment, expected_removed):
    issue = _linked_issue(1, labels=issue_labels)
    issue["labels_url"] = PR_LABELS_URL.format(1)
    issue["comments_url"] = COMMENTS_URL
    gh = _set_type_gh(issue)
    await gh_issue.escalate_to_security(gh, {"title": "gh-1: fix", "number": 7})
    if expected_comment:
        assert gh.post_url == [PR_LABELS_URL.format(1), COMMENTS_URL]
        assert gh.post_data[0] == ["type-security"]
        assert gh.post_data[1] == {
            "body": f"{expected_comment} because the linked PR gh-7 has a NEWS "
            f"entry in `Misc/NEWS.d/next/Security/`.\n\n{HINT}"
        }
    else:
        assert gh.post_data == []
    assert gh.delete_urls == [
        PR_API.format(1) + f"/labels/{name}" for name in expected_removed
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "title",
    [
        "fix without an issue",
        "bpo-1: fix",
        "gh-404: missing issue",
        "gh-3: a PR",
    ],
)
async def test_escalate_to_security_without_issue(title):
    gh = _set_type_gh(_linked_issue(3, labels=["type-bug"], is_pr=True))
    await gh_issue.escalate_to_security(gh, {"title": title, "number": 7})
    assert gh.post_data == []
    assert gh.delete_urls == []


@pytest.mark.asyncio
async def test_closed_pr_title_edit_keeps_labels(monkeypatch):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    event = _relink_event("gh-1: fix", "gh-2: fix")
    event.data["pull_request"]["state"] = "closed"
    gh = _relink_gh(["topic-asyncio", "type-feature"])
    await gh_issue.router.dispatch(event, gh, session=None)
    assert [data for data in gh.post_data if "state" not in data] == []
    assert gh.post_data[-1]["state"] == "success"
    assert gh.delete_urls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["synchronize", "reopened"])
async def test_labels_copied_only_once(action, monkeypatch):
    # A maintainer removed labels from the PR: pushes and reopening keep that.
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    event = _relink_event("gh-1: fix", "gh-1: fix")
    event.data["action"] = action
    del event.data["changes"]
    gh = _relink_gh(["type-feature"])
    await gh_issue.router.dispatch(event, gh, session=None)
    assert len(gh.post_data) == 1
    assert gh.post_data[0]["state"] == "success"
    assert gh.delete_urls == []


@pytest.mark.asyncio
async def test_title_edit_same_issue_keeps_labels(monkeypatch):
    monkeypatch.setattr(
        gh_issue, "_validate_issue_number", mock.AsyncMock(return_value=True)
    )
    gh = _relink_gh(["type-feature"])
    await gh_issue.router.dispatch(
        _relink_event("gh-1: old wording", "gh-1: fix"), gh, session=None
    )
    assert len(gh.post_data) == 1
    assert gh.post_data[0]["state"] == "success"
    assert gh.delete_urls == []
