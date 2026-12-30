"""A disposable receiving repository. Only the local Git file transport is enabled."""

from ai_buddy.branch import Branch
from ai_buddy.catalog import snapshot_pack
from ai_buddy.github import Pull, _push


class FakeGitHub:
    def __init__(self, directory, catalog, gap, *, number=17):
        self.number = number
        self.receiver = Branch(directory / "receiver.git", gap)
        self.receiver.git("init", "--bare", "--template=", "--initial-branch=main",
                          str(self.receiver.git_dir))
        self.receiver.git("index-pack", "--stdin", data=snapshot_pack(catalog))
        (self.receiver.git_dir / "shallow").write_text(gap.revision + "\n", encoding="ascii")
        self.receiver.git("update-ref", "refs/heads/main", gap.revision, "0" * 40)
        self.pushes = []
        self.drafts = []
        self.requests = []
        self.open = True
        self.ready = False
        self.marked = 0
        self.reviewed = False
        self.fail_push = False
        self.fail_after_creation = False
        self.main = None

    def head(self, name):
        if name == "main" and self.main is not None:
            return self.main
        return self.receiver.git("for-each-ref", "--format=%(objectname)",
                                 "refs/heads/" + name).strip() or None

    def push(self, git_dir, name, revision, *, expected):
        if self.fail_push:
            raise OSError("receiver unavailable")
        _push(git_dir, name, revision, expected, local=self.receiver.git_dir)
        self.pushes.append((name, revision, expected))

    def find(self, name):
        if self.drafts and self.drafts[0][0] == name:
            return Pull(self.number, self.head(name), self.open, not self.ready)

    def open_draft(self, name, title, body):
        self.drafts.append((name, title, body))
        if self.fail_after_creation:
            raise TimeoutError("response lost")
        return self.find(name)

    def check(self, pub):
        pr = self.find(pub.branch)
        return bool(pr and pr.open and pr.number == pub.number and pr.revision == pub.revision
                    and self.head("main") == pub.base)

    confirm = check

    def is_ready(self, number):
        return self.ready

    def mark_ready(self, number):
        self.marked += 1
        self.ready = True

    def review_state(self, number, login, revision):
        if self.reviewed:
            return "reviewed"
        return "requested" if (number, login) in self.requests else "absent"

    def request_review(self, number, login):
        self.requests.append((number, login))
