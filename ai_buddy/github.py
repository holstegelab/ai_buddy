"""Optional, explicitly enabled GitHub transport for one repository."""

from base64 import b64encode
from dataclasses import dataclass
from datetime import datetime
from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlencode

from .publication import BODY, Publication, PublicationError, Publisher, REPOSITORY, SHA, TITLES, URL


class Rejected(Exception):
    """The service explicitly refused this operation."""


@dataclass(frozen=True)
class Pull:
    number: int
    revision: str
    open: bool
    draft: bool


def _branch(name: str):
    if not re.fullmatch(r"ai-buddy/[0-9a-f]{20}", name):
        raise ValueError("Only a dedicated ai-buddy branch is allowed.")


def _timestamp(value: str) -> datetime:
    if not isinstance(value, str) or "T" not in value:
        raise ValueError
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError
    return parsed


def _number(number: int):
    if type(number) is not int or number < 1:
        raise ValueError("Invalid pull request number.")


def _parse(data: dict, branch: str) -> Pull:
    _branch(branch)
    try:
        if (data["base"]["ref"] != "main" or data["head"]["ref"] != branch
                or any(data[side]["repo"]["full_name"] != REPOSITORY for side in ("base", "head"))
                or data["state"] not in ("open", "closed") or type(data["draft"]) is not bool
                or not re.fullmatch(SHA, data["head"]["sha"])):
            raise ValueError
        _number(data["number"])
        return Pull(data["number"], data["head"]["sha"], data["state"] == "open", data["draft"])
    except (KeyError, TypeError, ValueError):
        raise OSError("Unverified pull request response.") from None


def _push(git_dir: Path, branch: str, revision: str, expected: str | None,
          *, token: str | None = None, local: Path | None = None):
    """Push one ref with a lease. An offline test can substitute a local bare receiver."""
    _branch(branch)
    if not re.fullmatch(SHA, revision) or expected is not None and not re.fullmatch(SHA, expected):
        raise ValueError("Use exact commits for publication.")
    ref = "refs/heads/" + branch
    env = {"HOME": str(git_dir.parent), "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1"}
    if local is not None:
        if token is not None or not local.is_absolute() or not local.is_dir():
            raise ValueError("Use an existing local receiver without credentials.")
        destination = str(local)
        protocol = "file"
    else:
        if not token:
            raise Rejected("No publishing credential.")
        destination, protocol = URL + ".git", "https"
        auth = b64encode(("x-access-token:" + token).encode("ascii")).decode("ascii")
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.https://github.com/.extraHeader",
                   GIT_CONFIG_VALUE_0="Authorization: Basic " + auth)
    try:
        subprocess.run(["git", "--no-replace-objects", "--git-dir", str(git_dir),
                        "-c", "core.hooksPath=/dev/null", "-c", "protocol.allow=never",
                        "-c", f"protocol.{protocol}.allow=always", "-c", "http.followRedirects=false",
                        "-c", "credential.helper=", "push", "--no-follow-tags", "--no-thin",
                        f"--force-with-lease={ref}:{expected or ''}", "--", destination,
                        revision + ":" + ref],
                       env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=60, check=True)
    except (subprocess.SubprocessError, OSError):
        raise OSError("Push not confirmed. Inspect the remote branch before retrying.") from None


class GitHub:
    """No merge, approval, arbitrary repository or general-purpose request interface."""

    def __init__(self, directory: Path, *, authorized: bool = False):
        token = os.environ.get("AI_BUDDY_GITHUB_TOKEN", "")
        if authorized is not True or not re.fullmatch(r"[a-zA-Z0-9_.-]+", token):
            raise Rejected("Configure and authorize the private GitHub client first.")
        self._token = token
        self.directory = directory
        self._checked = {}
        self._publisher = Publisher(directory, self)

    def _api(self, path: str, body: dict | None = None, *, missing=False):
        connection = HTTPSConnection("api.github.com", timeout=30)
        endpoint = "/graphql" if path == "/graphql" else "/repos/" + REPOSITORY + path
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "ai-buddy",
                   "Content-Type": "application/json", "X-GitHub-Api-Version": "2022-11-28",
                   "Authorization": "Bearer " + self._token}
        try:
            connection.request("POST" if body is not None else "GET", endpoint,
                               json.dumps(body) if body is not None else None, headers)
            response = connection.getresponse()
            if response.status == 404 and missing:
                return None
            if response.status in (400, 401, 403, 404, 409, 422):
                raise Rejected("GitHub refused this operation.")
            if response.status not in (200, 201):
                raise OSError
            content = response.read(4_000_001)
            if len(content) > 4_000_000:
                raise OSError
            result = json.loads(content)
            if not isinstance(result, (dict, list)):
                raise OSError
            return result
        except (OSError, HTTPException, ValueError, RecursionError):
            raise OSError("GitHub operation could not be confirmed.") from None
        finally:
            connection.close()

    def head(self, name: str) -> str | None:
        if name != "main":
            _branch(name)
        data = self._api("/git/ref/heads/" + name, missing=name != "main")
        if data is None and name != "main":
            return None
        try:
            obj = data["object"]
            if (data["ref"] != "refs/heads/" + name or obj["type"] != "commit"
                    or not re.fullmatch(SHA, obj["sha"])):
                raise ValueError
            return obj["sha"]
        except (KeyError, TypeError, ValueError):
            raise OSError("GitHub returned an unexpected ref.") from None

    def push(self, git_dir: Path, branch: str, revision: str, *, expected: str | None):
        _push(git_dir, branch, revision, expected, token=self._token)

    def find(self, branch: str) -> Pull | None:
        _branch(branch)
        query = urlencode({"head": REPOSITORY.split("/")[0] + ":" + branch,
                           "base": "main", "state": "all", "per_page": 2})
        rows = self._api("/pulls?" + query)
        if not isinstance(rows, list) or len(rows) > 1:
            raise OSError("Ambiguous pull request history. Check it manually.")
        return _parse(rows[0], branch) if rows else None

    def open_draft(self, branch: str, title: str, body: str) -> Pull:
        _branch(branch)
        if title not in TITLES.values() or body != BODY:
            raise ValueError("Use the reviewed public text.")
        data = self._api("/pulls", {"head": branch, "base": "main", "draft": True,
                                    "title": title, "body": body})
        return _parse(data, branch)

    def _details(self, number: int) -> dict:
        _number(number)
        data = self._api(f"/pulls/{number}")
        try:
            pr = _parse(data, data["head"]["ref"])
        except (KeyError, TypeError, ValueError):
            raise OSError("Unexpected pull request.") from None
        if pr.number != number:
            raise OSError("Unexpected pull request number.")
        return data

    @staticmethod
    def _matches(data: dict, pub: Publication) -> bool:
        return (data["state"] == "open" and data["head"]["ref"] == pub.branch
                and data["head"]["sha"] == pub.revision and data["base"].get("sha") == pub.base)

    def confirm(self, publication: Publication) -> bool:
        if type(publication) is not Publication:
            return False
        data = self._details(publication.number)
        return (self._matches(data, publication)
                and self.head("main") == publication.base
                and self.head(publication.branch) == publication.revision)

    def check(self, publication: Publication) -> bool:
        """Only a publisher receipt may assert that the final notes were reviewed."""
        if type(publication) is not Publication:
            return False
        self._checked.pop(publication.number, None)
        try:
            if self._publisher._read(publication.request_id) != publication or not self.confirm(publication):
                return False
        except PublicationError:
            return False
        if publication.documented:
            self._checked[publication.number] = publication
        return True

    def _require_notes(self, number: int):
        publication = self._checked.get(number)
        if not publication or not self.check(publication):
            raise Rejected("Recheck this pull request and its final documentation first.")
        return publication

    def is_ready(self, number: int) -> bool:
        data = self._details(number)
        return data["state"] == "open" and not data["draft"]

    def mark_ready(self, number: int):
        pub = self._require_notes(number)
        data = self._details(number)
        if not self._matches(data, pub) or not data["draft"] or not data.get("node_id"):
            raise Rejected("Expected an open draft.")
        mutation = ("mutation($id: ID!) { markPullRequestReadyForReview(input: "
                    "{pullRequestId: $id}) { pullRequest { id isDraft } } }")
        result = self._api("/graphql", {"query": mutation, "variables": {"id": data["node_id"]}})
        try:
            changed = result["data"]["markPullRequestReadyForReview"]["pullRequest"]
            if result.get("errors") or changed["isDraft"] is not False or changed["id"] != data["node_id"]:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise OSError("Review readiness is uncertain.") from None

    def _reviews(self, number: int, endpoint: str):
        _number(number)
        try:
            for page in range(1, 101):
                result = self._api(f"/pulls/{number}/{endpoint}?per_page=100&page={page}")
                rows = result["users"] if endpoint == "requested_reviewers" else result
                if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                    raise ValueError
                yield from rows
                if len(rows) < 100:
                    return
            raise ValueError
        except (KeyError, TypeError, ValueError):
            raise OSError("Cannot establish existing review status.") from None

    def review_state(self, number: int, login: str, revision: str) -> str:
        try:
            for row in self._reviews(number, "requested_reviewers"):
                if row["login"].casefold() == login.casefold():
                    return "requested"
            for row in self._reviews(number, "reviews"):
                if (row["user"]["login"].casefold() == login.casefold()
                        and row["commit_id"] == revision and row["submitted_at"]
                        and row["state"] in ("APPROVED", "CHANGES_REQUESTED", "COMMENTED")):
                    return "reviewed"
        except (AttributeError, KeyError, TypeError):
            raise OSError("Cannot establish existing review status.") from None
        return "absent"

    def human_merge(self, pub: Publication, login: str) -> str:
        """Read evidence for the designated review and a completed protected merge."""
        if (type(pub) is not Publication or not pub.documented
                or self._publisher._read(pub.request_id) != pub):
            raise Rejected("No matching documented publication.")
        data = self._details(pub.number)
        main = self._api("/branches/main")
        try:
            revision = data["merge_commit_sha"]
            if (data["state"] != "closed" or data["merged"] is not True or not data["merged_at"]
                    or data["merged_by"]["type"] != "User" or data["draft"]
                    or data["head"]["sha"] != pub.revision or data["head"]["ref"] != pub.branch
                    or not re.fullmatch(SHA, revision) or main["name"] != "main"
                    or main["protected"] is not True or main["commit"]["sha"] != revision):
                raise ValueError
            # Reviews are chronological. A later dismissal or a request for
            # changes invalidates approval, even with no change to the files.
            merged_at = _timestamp(data["merged_at"])
            approved = False
            for row in self._reviews(pub.number, "reviews"):
                if (row["user"]["login"].casefold() == login.casefold()
                        and row["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")):
                    approved = (row["user"]["type"] == "User" and row["state"] == "APPROVED"
                                and row["commit_id"] == pub.revision
                                and _timestamp(row["submitted_at"]) <= merged_at)
            if not approved or self.head("main") != revision:
                raise ValueError
            return revision
        except (AttributeError, KeyError, TypeError, ValueError):
            raise Rejected("Could not verify protected main and the designated human review.") from None

    def request_review(self, number: int, login: str):
        _number(number)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", login):
            raise ValueError("Invalid reviewer login.")
        pub = self._require_notes(number)
        current = self._details(number)
        if not self._matches(current, pub) or current["draft"]:
            raise Rejected("Expected an open, ready pull request.")
        data = self._api(f"/pulls/{number}/requested_reviewers", {"reviewers": [login]})
        try:
            if data["number"] != number or not any(user["login"].casefold() == login.casefold()
                                                    for user in data["requested_reviewers"]):
                raise ValueError
        except (AttributeError, KeyError, TypeError, ValueError):
            raise OSError("GitHub review request is uncertain.") from None
