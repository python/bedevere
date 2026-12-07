import pytest
from gidgethub import sansio

from bedevere import backport


class FakeGH:
    def __init__(self, *, getitem=None, delete=None, post=None):
        self._getitem_return = getitem
        self._delete_return = delete
        self._post_return = post
        self.getitem_url = None
        self.delete_url = None
        self.delete_urls = []
        self.post_ = []

    async def getitem(self, url, url_vars={}):
        self.getitem_url = sansio.format_url(url, url_vars)
        return self._getitem_return[self.getitem_url]

    async def delete(self, url, url_vars):
        self.delete_url = sansio.format_url(url, url_vars)
        self.delete_urls.append(self.delete_url)

    async def post(self, url, url_vars={}, *, data):
        post_url = sansio.format_url(url, url_vars)
        self.post_.append((post_url, data))


class FakeResponse:
    def __init__(self, data):
        self._data = data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def raise_for_status(self):
        pass

    async def json(self):
        return self._data


class FakeSession:
    def __init__(self, data=None, *, exc=None):
        self.data = data
        self.exc = exc
        self.get_urls = []

    def get(self, url, **kwargs):
        self.get_urls.append(url)
        if self.exc is not None:
            raise self.exc
        return FakeResponse(self.data)


RELEASE_CYCLE = {
    "3.17": {"branch": "main", "status": "feature"},
    "3.16": {"branch": "3.16", "status": "prerelease"},
    "3.15": {"branch": "3.15", "status": "bugfix"},
    "3.14": {"branch": "3.14", "status": "bugfix"},
    "3.13": {"branch": "3.13", "status": "security"},
    "3.12": {"branch": "3.12", "status": "security"},
    "3.11": {"branch": "3.11", "status": "security"},
    "3.10": {"branch": "3.10", "status": "end-of-life"},
}
BUGFIX_LABEL = "needs backport to bugfix branches"
ALL_LABEL = "needs backport to all branches"
ISSUE_URL = "https://api.github.com/repos/python/cpython/issues/1234"
LABELS_URL = f"{ISSUE_URL}/labels"
COMMENTS_URL = f"{ISSUE_URL}/comments"
BUGFIX_LABEL_URL = f"{LABELS_URL}/needs%20backport%20to%20bugfix%20branches"
ALL_LABEL_URL = f"{LABELS_URL}/needs%20backport%20to%20all%20branches"


def meta_label_event(action, labels, *, merged=True, base="main", label=None):
    data = {
        "action": action,
        "number": 1234,
        "pull_request": {
            "title": "gh-1: Fix it",
            "body": "",
            "merged": merged,
            "base": {"ref": base},
            "issue_url": ISSUE_URL,
            "labels": [{"name": name} for name in labels],
        },
    }
    if label is not None:
        data["label"] = {"name": label}
    return sansio.Event(data, event="pull_request", delivery_id="1")


def meta_label_gh(labels):
    issue = {
        "labels": [{"name": name} for name in labels],
        "labels_url": f"{LABELS_URL}{{/name}}",
        "comments_url": COMMENTS_URL,
    }
    return FakeGH(getitem={ISSUE_URL: issue})


@pytest.fixture(autouse=True)
def clear_release_cycle_cache():
    backport._release_cycle_cache.clear()
    backport._last_good_release_cycle.clear()


@pytest.fixture(params=["gh", "GH"])
def pr_prefix(request):
    return request.param


async def test_edit_not_title():
    data = {
        "action": "edited",
        "pull_request": {"title": "Backport this (GH-1234)", "body": ""},
        "changes": {},
    }
    event = sansio.Event(data, event="pull_request", delivery_id="1")
    gh = FakeGH()
    await backport.router.dispatch(event, gh)
    assert gh.getitem_url is None


async def test_missing_branch_in_title():
    data = {
        "action": "opened",
        "pull_request": {
            "title": "Backport this (GH-1234)",
            "body": "",
            "base": {
                "ref": "3.6",
            },
            "statuses_url": "https://api.github.com/repos/python/cpython/statuses/somehash",
        },
    }
    event = sansio.Event(data, event="pull_request", delivery_id="1")
    gh = FakeGH()
    await backport.router.dispatch(event, gh)
    assert gh.getitem_url is None


async def test_missing_pr_in_title():
    data = {
        "action": "opened",
        "pull_request": {
            "title": "[3.6] Backport this",
            "body": "",
            "base": {
                "ref": "3.6",
            },
            "statuses_url": "https://api.github.com/repos/python/cpython/statuses/somehash",
        },
    }
    event = sansio.Event(data, event="pull_request", delivery_id="1")
    gh = FakeGH()
    await backport.router.dispatch(event, gh)
    assert gh.getitem_url is None


async def test_missing_backport_label():
    title = "[3.6] Backport this (GH-1234)"
    data = {
        "action": "opened",
        "number": 2248,
        "pull_request": {
            "title": title,
            "body": "",
            "issue_url": "https://api.github.com/issue/2248",
            "base": {
                "ref": "3.6",
            },
            "statuses_url": "https://api.github.com/repos/python/cpython/statuses/somehash",
        },
        "repository": {"issues_url": "https://api.github.com/issue{/number}"},
    }
    event = sansio.Event(data, event="pull_request", delivery_id="1")
    getitem = {
        "https://api.github.com/issue/1234": {
            "labels": [{"name": "CLA signed"}],
            "comments_url": "https://api.github.com/issue/1234/comments",
        },
        "https://api.github.com/issue/2248": {},
    }
    gh = FakeGH(getitem=getitem)
    await backport.router.dispatch(event, gh)
    assert gh.delete_url is None


async def test_backport_label_removal_success(pr_prefix):
    event_data = {
        "action": "opened",
        "number": 2248,
        "pull_request": {
            "title": "[3.6] Backport this …",
            "body": f"…({pr_prefix}-1234)",
            "issue_url": "https://api.github.com/issue/2248",
            "base": {
                "ref": "3.6",
            },
            "statuses_url": "https://api.github.com/repos/python/cpython/statuses/somehash",
        },
        "repository": {
            "issues_url": "https://api.github.com/issue{/number}",
        },
    }
    event = sansio.Event(event_data, event="pull_request", delivery_id="1")
    getitem_data = {
        "https://api.github.com/issue/1234": {
            "labels": [{"name": "needs backport to 3.6"}],
            "labels_url": "https://api.github.com/issue/1234/labels{/name}",
            "comments_url": "https://api.github.com/issue/1234/comments",
        },
        "https://api.github.com/issue/2248": {},
    }
    gh = FakeGH(getitem=getitem_data)
    await backport.router.dispatch(event, gh)
    issue_data = getitem_data["https://api.github.com/issue/1234"]
    assert gh.delete_url == sansio.format_url(
        issue_data["labels_url"], {"name": "needs backport to 3.6"}
    )
    assert len(gh.post_) > 0
    expected_post = None
    for post in gh.post_:
        if post[0] == issue_data["comments_url"]:
            expected_post = post
            message = post[1]["body"]
            assert message == backport.MESSAGE_TEMPLATE.format(branch="3.6", pr="2248")

    assert expected_post is not None


async def test_backport_link_comment_without_label(pr_prefix):
    event_data = {
        "action": "opened",
        "number": 2248,
        "pull_request": {
            "title": f"[3.6] Backport this ({pr_prefix}-1234)",
            "body": "",
            "issue_url": "https://api.github.com/issue/2248",
            "base": {
                "ref": "3.6",
            },
            "statuses_url": "https://api.github.com/repos/python/cpython/statuses/somehash",
        },
        "repository": {
            "issues_url": "https://api.github.com/issue{/number}",
        },
    }
    event = sansio.Event(event_data, event="pull_request", delivery_id="1")
    getitem_data = {
        "https://api.github.com/issue/1234": {
            "labels": [],
            "comments_url": "https://api.github.com/issue/1234/comments",
        },
        "https://api.github.com/issue/2248": {},
    }
    gh = FakeGH(getitem=getitem_data)
    await backport.router.dispatch(event, gh)
    issue_data = getitem_data["https://api.github.com/issue/1234"]
    assert gh.delete_url is None
    assert len(gh.post_) > 0
    expected_post = None
    for post in gh.post_:
        if post[0] == issue_data["comments_url"]:
            expected_post = post
            message = post[1]["body"]
            assert message == backport.MESSAGE_TEMPLATE.format(branch="3.6", pr="2248")

    assert expected_post is not None


async def test_backport_label_removal_with_leading_space_in_title(pr_prefix):
    event_data = {
        "action": "opened",
        "number": 2248,
        "pull_request": {
            "title": f"  [3.6] Backport this ({pr_prefix}-1234)",
            "body": "…",
            "issue_url": "https://api.github.com/issue/2248",
            "base": {
                "ref": "3.6",
            },
            "statuses_url": "https://api.github.com/repos/python/cpython/statuses/somehash",
        },
        "repository": {
            "issues_url": "https://api.github.com/issue{/number}",
        },
    }
    event = sansio.Event(event_data, event="pull_request", delivery_id="1")
    getitem_data = {
        "https://api.github.com/issue/1234": {
            "labels": [{"name": "needs backport to 3.6"}],
            "labels_url": "https://api.github.com/issue/1234/labels{/name}",
            "comments_url": "https://api.github.com/issue/1234/comments",
        },
        "https://api.github.com/issue/2248": {},
    }
    gh = FakeGH(getitem=getitem_data)
    await backport.router.dispatch(event, gh)
    issue_data = getitem_data["https://api.github.com/issue/1234"]
    assert gh.delete_url == sansio.format_url(
        issue_data["labels_url"], {"name": "needs backport to 3.6"}
    )


async def test_backport_label_removal_with_parentheses_in_title(pr_prefix):
    event_data = {
        "action": "opened",
        "number": 2248,
        "pull_request": {
            "title": f"[3.6] Backport (0.9.6) this (more bpo-1234) ({pr_prefix}-1234)",
            "body": "…",
            "issue_url": "https://api.github.com/issue/2248",
            "base": {
                "ref": "3.6",
            },
            "statuses_url": "https://api.github.com/repos/python/cpython/statuses/somehash",
        },
        "repository": {
            "issues_url": "https://api.github.com/issue{/number}",
        },
    }
    event = sansio.Event(event_data, event="pull_request", delivery_id="1")
    getitem_data = {
        "https://api.github.com/issue/1234": {
            "labels": [{"name": "needs backport to 3.6"}],
            "labels_url": "https://api.github.com/issue/1234/labels{/name}",
            "comments_url": "https://api.github.com/issue/1234/comments",
        },
        "https://api.github.com/issue/2248": {},
    }
    gh = FakeGH(getitem=getitem_data)
    await backport.router.dispatch(event, gh)
    issue_data = getitem_data["https://api.github.com/issue/1234"]
    assert gh.delete_url == sansio.format_url(
        issue_data["labels_url"], {"name": "needs backport to 3.6"}
    )


async def test_label_copying(pr_prefix):
    event_data = {
        "action": "opened",
        "number": 2248,
        "pull_request": {
            "title": f"[3.6] Backport this ({pr_prefix}-1234)",
            "body": "N/A",
            "issue_url": "https://api.github.com/issue/2248",
            "base": {
                "ref": "3.6",
            },
            "statuses_url": "https://api.github.com/repos/python/cpython/statuses/somehash",
        },
        "repository": {
            "issues_url": "https://api.github.com/issue{/number}",
        },
    }
    event = sansio.Event(event_data, event="pull_request", delivery_id="1")
    labels_to_test = (
        "CLA signed",
        "skip news",
        "type-enhancement",
        "sprint",
        "topic-repl",
    )
    getitem_data = {
        "https://api.github.com/issue/1234": {
            "labels": [{"name": label} for label in labels_to_test],
            "labels_url": "https://api.github.com/issue/1234/labels{/name}",
            "comments_url": "https://api.github.com/issue/1234/comments",
        },
        "https://api.github.com/issue/2248": {
            "labels_url": "https://api.github.com/issue/1234/labels{/name}",
        },
    }
    gh = FakeGH(getitem=getitem_data)
    await backport.router.dispatch(event, gh)
    assert len(gh.post_) > 0
    expected_post = None
    for post in gh.post_:
        if post[0] == "https://api.github.com/issue/1234/labels":
            assert {
                "skip news",
                "type-enhancement",
                "sprint",
                "topic-repl",
            } == frozenset(post[1])
            expected_post = post

    assert expected_post is not None


@pytest.mark.parametrize("action", ["opened", "reopened", "edited", "synchronize"])
async def test_valid_maintenance_branch_pr_title(action):
    title = "[3.6] Fix to a maintenance branch"
    data = {
        "action": action,
        "number": 2248,
        "pull_request": {
            "title": title,
            "body": "",
            "issue_url": "https://api.github.com/issue/2248",
            "base": {
                "ref": "3.6",
            },
            "statuses_url": "https://api.github.com/repos/python/cpython/statuses/somehash",
        },
        "repository": {"issues_url": "https://api.github.com/issue{/number}"},
        "changes": {"title": title},
    }
    event = sansio.Event(data, event="pull_request", delivery_id="1")
    getitem = {
        "https://api.github.com/issue/1234": {"labels": [{"name": "CLA signed"}]},
        "https://api.github.com/issue/2248": {},
    }
    gh = FakeGH(getitem=getitem)
    await backport.router.dispatch(event, gh)
    post = gh.post_[0]
    assert post[0] == "https://api.github.com/repos/python/cpython/statuses/somehash"
    assert post[1]["context"] == "bedevere/maintenance-branch-pr"
    assert post[1]["description"] == "Valid maintenance branch PR title."
    assert post[1]["state"] == "success"


@pytest.mark.parametrize("action", ["opened", "reopened", "edited", "synchronize"])
async def test_not_valid_maintenance_branch_pr_title(action):
    title = "Fix some typo"
    data = {
        "action": action,
        "number": 2248,
        "pull_request": {
            "title": title,
            "body": "",
            "issue_url": "https://api.github.com/issue/2248",
            "base": {
                "ref": "3.6",
            },
            "statuses_url": "https://api.github.com/repos/python/cpython/statuses/somehash",
        },
        "repository": {"issues_url": "https://api.github.com/issue{/number}"},
        "changes": {"title": title},
    }
    event = sansio.Event(data, event="pull_request", delivery_id="1")
    getitem = {
        "https://api.github.com/issue/1234": {"labels": [{"name": "CLA signed"}]},
        "https://api.github.com/issue/2248": {},
    }
    gh = FakeGH(getitem=getitem)
    await backport.router.dispatch(event, gh)
    post = gh.post_[0]
    assert post[0] == "https://api.github.com/repos/python/cpython/statuses/somehash"
    assert post[1]["context"] == "bedevere/maintenance-branch-pr"
    assert post[1]["description"] == "Not a valid maintenance branch PR title."
    assert post[1]["state"] == "failure"
    assert (
        post[1]["target_url"]
        == "https://devguide.python.org/getting-started/git-boot-camp/#backport-pr"
    )


@pytest.mark.parametrize("action", ["opened", "reopened", "edited", "synchronize"])
async def test_maintenance_branch_pr_status_not_posted_on_main(action):
    title = "Fix some typo"
    data = {
        "action": action,
        "number": 2248,
        "pull_request": {
            "title": title,
            "body": "",
            "issue_url": "https://api.github.com/issue/2248",
            "base": {
                "ref": "main",
            },
            "statuses_url": "https://api.github.com/repos/python/cpython/statuses/somehash",
        },
        "repository": {"issues_url": "https://api.github.com/issue{/number}"},
        "changes": {"title": title},
    }
    event = sansio.Event(data, event="pull_request", delivery_id="1")
    getitem = {
        "https://api.github.com/issue/1234": {"labels": [{"name": "CLA signed"}]},
        "https://api.github.com/issue/2248": {},
    }
    gh = FakeGH(getitem=getitem)
    await backport.router.dispatch(event, gh)
    assert len(gh.post_) == 0


@pytest.mark.parametrize("action", ["opened", "reopened", "edited", "synchronize"])
async def test_not_maintenance_branch_pr_status_not_posted_alt_base(action):
    """
    When a PR is proposed against a non-maintenance branch, such
    as another PR, it pass without status (same as with main). See
    #381 for a detailed justification.
    """
    title = "Fix some typo"
    data = {
        "action": action,
        "number": 2248,
        "pull_request": {
            "title": title,
            "body": "",
            "issue_url": "https://api.github.com/issue/2248",
            "base": {
                "ref": "gh-1234/dependent-change",
            },
            "statuses_url": "https://api.github.com/repos/python/cpython/statuses/somehash",
        },
        "repository": {"issues_url": "https://api.github.com/issue{/number}"},
        "changes": {"title": title},
    }
    event = sansio.Event(data, event="pull_request", delivery_id="1")
    getitem = {
        "https://api.github.com/issue/1234": {"labels": [{"name": "CLA signed"}]},
        "https://api.github.com/issue/2248": {},
    }
    gh = FakeGH(getitem=getitem)
    await backport.router.dispatch(event, gh)
    assert not gh.post_


@pytest.mark.parametrize("ref", ["3.9", "4.0", "3.10"])
async def test_maintenance_branch_created(ref):
    event_data = {
        "ref": ref,
        "ref_type": "branch",
    }
    event = sansio.Event(event_data, event="create", delivery_id="1")
    gh = FakeGH()
    await backport.router.dispatch(event, gh)
    label_creation_post = gh.post_[0]
    assert (
        label_creation_post[0] == "https://api.github.com/repos/python/cpython/labels"
    )
    assert label_creation_post[1] == {
        "name": f"needs backport to {ref}",
        "color": "c2e0c6",
        "description": "bug and security fixes",
    }


@pytest.mark.parametrize("ref", ["backport-3.9", "test", "Mariatta-patch-1"])
async def test_other_branch_created(ref):
    event_data = {
        "ref": ref,
        "ref_type": "branch",
    }
    event = sansio.Event(event_data, event="create", delivery_id="1")
    gh = FakeGH()
    await backport.router.dispatch(event, gh)
    assert gh.post_ == []


@pytest.mark.parametrize(
    "meta_labels, branches, deleted",
    [
        # A prerelease branch counts as a bugfix branch.
        (
            [BUGFIX_LABEL],
            ["3.16", "3.15", "3.14"],
            [BUGFIX_LABEL_URL],
        ),
        (
            [ALL_LABEL],
            ["3.16", "3.15", "3.14", "3.13", "3.12", "3.11"],
            [ALL_LABEL_URL],
        ),
        (
            [BUGFIX_LABEL, ALL_LABEL],
            ["3.16", "3.15", "3.14", "3.13", "3.12", "3.11"],
            [ALL_LABEL_URL, BUGFIX_LABEL_URL],
        ),
    ],
)
async def test_meta_labels_expanded_on_merge(meta_labels, branches, deleted):
    labels = ["type-bug", *meta_labels]
    event = meta_label_event("closed", labels)
    gh = meta_label_gh(labels)
    session = FakeSession(RELEASE_CYCLE)
    await backport.router.dispatch(event, gh, session=session)
    assert session.get_urls == [backport.RELEASE_CYCLE_URL]
    assert gh.post_ == [
        (LABELS_URL, [f"needs backport to {branch}" for branch in branches])
    ]
    assert gh.delete_urls == deleted


async def test_meta_labels_not_expanded_when_closed_unmerged():
    event = meta_label_event("closed", [BUGFIX_LABEL], merged=False)
    gh = FakeGH()
    session = FakeSession(RELEASE_CYCLE)
    await backport.router.dispatch(event, gh, session=session)
    assert gh.getitem_url is None
    assert session.get_urls == []


async def test_merge_without_meta_labels():
    event = meta_label_event("closed", ["needs backport to 3.15"])
    gh = FakeGH()
    session = FakeSession(RELEASE_CYCLE)
    await backport.router.dispatch(event, gh, session=session)
    assert gh.getitem_url is None
    assert session.get_urls == []


async def test_meta_label_already_removed():
    # The event payload can be older than the PR's current labels.
    event = meta_label_event("closed", [BUGFIX_LABEL])
    gh = meta_label_gh([])
    session = FakeSession(RELEASE_CYCLE)
    await backport.router.dispatch(event, gh, session=session)
    assert session.get_urls == []
    assert gh.post_ == []
    assert gh.delete_urls == []


@pytest.mark.parametrize(
    "label, merged",
    [
        # A meta label on an open PR waits for the merge.
        (BUGFIX_LABEL, False),
        # Another label on a merged PR does not expand the meta label.
        ("type-bug", True),
    ],
)
async def test_labeled_without_expanding(label, merged):
    event = meta_label_event(
        "labeled", [BUGFIX_LABEL, "type-bug"], merged=merged, label=label
    )
    gh = FakeGH()
    await backport.router.dispatch(event, gh, session=FakeSession(RELEASE_CYCLE))
    assert gh.getitem_url is None


async def test_meta_label_expanded_when_added_after_merge():
    # Only the label that was just added is expanded.
    labels = [BUGFIX_LABEL, ALL_LABEL]
    event = meta_label_event("labeled", labels, label=ALL_LABEL)
    gh = meta_label_gh(labels)
    await backport.router.dispatch(event, gh, session=FakeSession(RELEASE_CYCLE))
    assert gh.post_ == [
        (
            LABELS_URL,
            [
                "needs backport to 3.16",
                "needs backport to 3.15",
                "needs backport to 3.14",
                "needs backport to 3.13",
                "needs backport to 3.12",
                "needs backport to 3.11",
            ],
        )
    ]
    assert gh.delete_urls == [ALL_LABEL_URL]


async def test_meta_labels_skip_base_branch_and_existing_labels():
    labels = [BUGFIX_LABEL, "needs backport to 3.16", "needs backport to 3.14"]
    event = meta_label_event("closed", labels, base="3.15")
    gh = meta_label_gh(labels)
    await backport.router.dispatch(event, gh, session=FakeSession(RELEASE_CYCLE))
    assert gh.post_ == []
    assert gh.delete_urls == [BUGFIX_LABEL_URL]


async def test_release_cycle_is_cached():
    session = FakeSession(RELEASE_CYCLE)
    for _ in range(2):
        event = meta_label_event("closed", [BUGFIX_LABEL])
        gh = meta_label_gh([BUGFIX_LABEL])
        await backport.router.dispatch(event, gh, session=session)
        assert gh.post_ == [
            (
                LABELS_URL,
                [
                    "needs backport to 3.16",
                    "needs backport to 3.15",
                    "needs backport to 3.14",
                ],
            )
        ]
    assert session.get_urls == [backport.RELEASE_CYCLE_URL]


async def test_release_cycle_fetch_failure_uses_last_good_copy():
    event = meta_label_event("closed", [BUGFIX_LABEL])
    await backport.router.dispatch(
        event, meta_label_gh([BUGFIX_LABEL]), session=FakeSession(RELEASE_CYCLE)
    )
    backport._release_cycle_cache.clear()

    gh = meta_label_gh([BUGFIX_LABEL])
    session = FakeSession(exc=OSError("boom"))
    await backport.router.dispatch(event, gh, session=session)
    assert session.get_urls == [backport.RELEASE_CYCLE_URL]
    assert gh.post_ == [
        (
            LABELS_URL,
            [
                "needs backport to 3.16",
                "needs backport to 3.15",
                "needs backport to 3.14",
            ],
        )
    ]
    assert gh.delete_urls == [BUGFIX_LABEL_URL]


async def test_release_cycle_fetch_failure_leaves_meta_labels():
    labels = [BUGFIX_LABEL, ALL_LABEL]
    event = meta_label_event("closed", labels)
    gh = meta_label_gh(labels)
    session = FakeSession(exc=OSError("boom"))
    await backport.router.dispatch(event, gh, session=session)
    assert gh.delete_urls == []
    assert len(gh.post_) == 1
    url, data = gh.post_[0]
    assert url == COMMENTS_URL
    assert f"`{ALL_LABEL}` and `{BUGFIX_LABEL}`" in data["body"]
    assert "by hand" in data["body"]
