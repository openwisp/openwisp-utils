from unittest.mock import MagicMock, patch

import pytest
import requests
from openwisp_utils.releaser.github import GitHub


def mock_response(status_code=200, json_data=None, text=""):
    """Helper to create a mock requests.Response object for testing."""
    mock_resp = MagicMock()
    mock_resp.status_code = status_code
    mock_resp.text = text
    mock_resp.json.return_value = json_data if json_data is not None else {}

    def raise_for_status():
        if status_code >= 400:
            http_error = requests.HTTPError(response=mock_resp)
            http_error.response = mock_resp
            raise http_error

    mock_resp.raise_for_status = MagicMock(side_effect=raise_for_status)
    return mock_resp


@pytest.fixture
def github_client():
    return GitHub(token="fake-token", repo="owner/repo")


def test_github_init_failures():
    with pytest.raises(ValueError, match="GitHub token is required"):
        GitHub(token=None, repo="owner/repo")
    with pytest.raises(ValueError, match="repository name .* is required"):
        GitHub(token="fake-token", repo=None)


@patch("openwisp_utils.releaser.github.retryable_request")
def test_create_pr(mock_retryable_request, github_client):
    mock_retryable_request.return_value = mock_response(
        200, {"html_url": "http://example.com"}
    )
    url = github_client.create_pr("feature-branch", "main", "New Feature")
    assert url == "http://example.com"
    mock_retryable_request.assert_called_once()
    call_args = mock_retryable_request.call_args[1]
    assert call_args["url"].endswith("/pulls")
    assert call_args["json"]["title"] == "New Feature"


@patch("openwisp_utils.releaser.github.retryable_request")
def test_is_pr_merged(mock_retryable_request, github_client):
    mock_retryable_request.return_value = mock_response(200, {"merged": True})
    merged = github_client.is_pr_merged("http://example.com/pull/123")
    assert merged is True
    call_args = mock_retryable_request.call_args[1]
    assert call_args["url"].endswith("/pulls/123")


@patch("openwisp_utils.releaser.github.retryable_request")
def test_create_release(mock_retryable_request, github_client):
    mock_retryable_request.return_value = mock_response(
        200, {"html_url": "http://example.com"}
    )
    url = github_client.create_release("v1.0.0", "Version 1.0.0", "Release notes.")
    assert url == "http://example.com"
    call_args = mock_retryable_request.call_args[1]
    assert call_args["url"].endswith("/releases")
    assert call_args["json"]["tag_name"] == "v1.0.0"


@patch("openwisp_utils.releaser.github.utils_retryable_request")
def test_check_pr_creation_permission_success(mock_utils_request, github_client):
    """Tests the successful permission check flow where the probe fails as expected."""
    mock_utils_request.side_effect = [
        mock_response(200, {"default_branch": "main"}),
        mock_response(200, {"login": "testuser"}),
        mock_response(422, {"message": "Validation Failed"}),
    ]

    has_perm, reason = github_client.check_pr_creation_permission()

    assert has_perm is True
    assert "sufficient write permissions" in reason
    assert mock_utils_request.call_count == 3


@patch("openwisp_utils.releaser.github.utils_retryable_request")
def test_check_pr_creation_permission_failure(mock_utils_request, github_client):
    """Tests the permission check failing due to insufficient permissions (e.g., 401)."""
    mock_utils_request.side_effect = [
        mock_response(200, {"default_branch": "main"}),
        mock_response(401, {"message": "Bad credentials"}),
    ]

    has_perm, reason = github_client.check_pr_creation_permission()

    assert has_perm is False
    assert "Github permission failed with HTTP 401" in reason
    assert "Bad credentials" in reason
    assert mock_utils_request.call_count == 2


@patch(
    "openwisp_utils.releaser.github.utils_retryable_request",
    side_effect=requests.RequestException("Network Error"),
)
def test_check_pr_creation_permission_network_error(mock_utils_request, github_client):
    """Tests the permission check failing due to a network connectivity issue."""
    has_perm, reason = github_client.check_pr_creation_permission()

    assert has_perm is False
    assert "A network error occurred" in reason
    assert "Network Error" in reason


@pytest.mark.parametrize("resource", ["pull", "release"])
def test_retry_finds_github_operation_after_timeout(
    github_client, resource, mocker, capsys
):
    if resource == "pull":
        url = "https://github.com/owner/repo/pull/1"
        existing = [
            {
                "html_url": url,
                "head": {"repo": {"full_name": "Owner/Repo"}, "sha": "commit"},
                "state": "closed",
                "merged_at": "2025-08-11T00:00:00Z",
            }
        ]
    else:
        url = "https://github.com/owner/repo/releases/tag/1.3.0"
        existing = {
            "html_url": url,
            "tag_name": "1.3.0",
            "name": "Release",
            "body": "Reviewed notes.",
            "draft": False,
            "prerelease": False,
        }
    request = mocker.patch(
        "openwisp_utils.releaser.utils.requests.request",
        side_effect=[
            requests.Timeout("Request timed out"),
            mock_response(json_data=existing),
        ],
    )
    mocker.patch("openwisp_utils.releaser.utils.time.sleep")
    select = mocker.patch("openwisp_utils.releaser.utils.questionary.select")
    select.return_value.ask.return_value = "Retry"
    if resource == "pull":
        assert (
            github_client.create_pr("release/1.3.0", "main", "Release", commit="commit")
            == url
        )
        assert request.call_args.kwargs["params"] == {
            "head": "owner:release/1.3.0",
            "base": "main",
            "state": "all",
        }
    else:
        assert (
            github_client.create_release(
                "1.3.0", "Release", "Reviewed notes.", reconcile=True
            )
            == url
        )
        assert request.call_args.kwargs["url"].endswith("/releases/tags/1.3.0")
    assert [call.kwargs["method"] for call in request.call_args_list] == ["post", "get"]
    assert "Request timed out" in capsys.readouterr().err


def test_find_release_allows_missing_release(github_client, mocker):
    request = mocker.patch(
        "openwisp_utils.releaser.utils.requests.request",
        return_value=mock_response(404),
    )
    assert github_client.find_release("1.3.0", "Release", "Reviewed notes.") is None
    request.assert_called_once()


def test_find_pr_ignores_closed_replacement_candidates(github_client, mocker):
    closed = {
        "head": {"repo": {"full_name": "owner/repo"}, "sha": "commit"},
        "state": "closed",
        "merged_at": None,
        "html_url": "https://github.com/owner/repo/pull/1",
    }
    replacement = {
        **closed,
        "state": "open",
        "html_url": "https://github.com/owner/repo/pull/2",
    }
    mocker.patch(
        "openwisp_utils.releaser.github.retryable_request",
        return_value=mock_response(json_data=[closed, replacement]),
    )
    assert (
        github_client.find_pr("release/1.3.0", "main", "commit")
        == replacement["html_url"]
    )


@pytest.mark.parametrize("timeout", [None, 5])
def test_retryable_request_respects_explicit_timeout(mocker, timeout):
    from openwisp_utils.releaser.utils import retryable_request

    request = mocker.patch(
        "openwisp_utils.releaser.utils.requests.request", return_value=mock_response()
    )
    retryable_request(method="get", url="https://example.com", timeout=timeout)
    assert request.call_args.kwargs["timeout"] == timeout


def test_retryable_request_has_default_timeout(mocker):
    from openwisp_utils.releaser.utils import retryable_request

    request = mocker.patch(
        "openwisp_utils.releaser.utils.requests.request", return_value=mock_response()
    )
    retryable_request(method="get", url="https://example.com")
    assert request.call_args.kwargs["timeout"] == 30


def test_tag_object_lookup(github_client, mocker):
    request = mocker.patch(
        "openwisp_utils.releaser.github.retryable_request",
        return_value=mock_response(
            json_data={
                "ref": "refs/tags/1.3.0",
                "object": {"type": "tag", "sha": "abc"},
            }
        ),
    )
    assert github_client.tag_object("1.3.0") == "abc"
    assert request.call_args.kwargs["url"].endswith("/git/ref/tags/1.3.0")


def test_retry_rechecks_release_tag(github_client, mocker, capsys):
    mocker.patch.object(github_client, "tag_object", return_value=None)
    mocker.patch.object(github_client, "_find_release", return_value=None)
    request = mocker.patch(
        "openwisp_utils.releaser.utils.requests.request",
        side_effect=[
            requests.Timeout("Request timed out"),
            mock_response(json_data={"html_url": "example"}),
        ],
    )
    select = mocker.patch("openwisp_utils.releaser.utils.questionary.select")
    mocker.patch("openwisp_utils.releaser.utils.time.sleep")
    select.return_value.ask.return_value = "Retry"
    with pytest.raises(RuntimeError, match="changed"):
        github_client.create_release(
            "1.2.3", "Release", "Notes", reconcile=True, tag_object="expected"
        )
    assert request.call_count == 1
    assert "Request timed out" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"merged": True, "merge_commit_sha": "merged"}, "merged"),
        ({"merged": False, "state": "open"}, None),
        ({"merged": False, "state": "closed"}, "closed"),
        ({"head": {"sha": "other"}}, "changed"),
        ({"base": {"ref": "other"}}, "changed"),
    ],
)
def test_merged_commit_validates_pull_request(github_client, mocker, changes, expected):
    pull = {
        "base": {"ref": "main"},
        "head": {"sha": "commit"},
        "merged": False,
        "state": "open",
        **changes,
    }
    mocker.patch(
        "openwisp_utils.releaser.github.retryable_request",
        return_value=mock_response(json_data=pull),
    )
    if expected in ("closed", "changed"):
        with pytest.raises(RuntimeError, match=expected):
            github_client.merged_commit(
                "https://github.com/owner/repo/pull/1", "main", "commit"
            )
    else:
        assert (
            github_client.merged_commit(
                "https://github.com/owner/repo/pull/1", "main", "commit"
            )
            == expected
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tag_name", "other"),
        ("name", "other"),
        ("body", "other"),
        ("draft", True),
        ("prerelease", True),
    ],
)
def test_find_release_rejects_different_publication(
    github_client, mocker, field, value
):
    release = {
        "tag_name": "1.3.0",
        "name": "Release",
        "body": "Notes",
        "draft": False,
        "prerelease": False,
    }
    release[field] = value
    mocker.patch(
        "openwisp_utils.releaser.github.retryable_request",
        return_value=mock_response(json_data=release),
    )
    with pytest.raises(RuntimeError, match="different release"):
        github_client.find_release("1.3.0", "Release", "Notes")


@pytest.mark.parametrize(
    "response",
    [
        mock_response(404),
        mock_response(json_data={"ref": "refs/tags/other", "object": {"type": "tag"}}),
        mock_response(
            json_data={"ref": "refs/tags/1.3.0", "object": {"type": "commit"}}
        ),
    ],
)
def test_tag_object_rejects_missing_or_unexpected_ref(github_client, mocker, response):
    mocker.patch(
        "openwisp_utils.releaser.github.retryable_request", return_value=response
    )
    if response.status_code == 404:
        assert github_client.tag_object("1.3.0") is None
    else:
        with pytest.raises(RuntimeError, match="expected annotated tag"):
            github_client.tag_object("1.3.0")
