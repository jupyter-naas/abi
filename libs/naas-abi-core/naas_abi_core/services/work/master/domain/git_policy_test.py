import random
import string
import time

import pytest

from naas_abi_core.services.work.master.domain.git_policy import (
    is_read,
    read_argv,
    redact,
    refusal,
    with_options,
)

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "argv",
    [
        ["status"],
        ["status", "--porcelain=v1", "-b"],
        ["status", "--ignore-submodules=all"],
        ["diff", "--submodule=log"],
        ["log", "--oneline", "-n", "20", "main..HEAD"],
        ["show", "HEAD:SCOPE.md"],
        ["diff", "--stat", "main...HEAD"],
        ["diff", "HEAD~1..HEAD", "--", "src/x.py"],
        ["diff", "a.txt", "docs/b.txt"],
        ["log", "..HEAD", "--", "docs/"],
        ["show", "HEAD:docs/a.md"],
        ["rev-parse", "--abbrev-ref", "HEAD"],
        ["merge-base", "main", "work/44-x"],
        ["reflog"],
        ["reflog", "show", "--date=iso", "HEAD"],
        ["reflog", "-n", "5"],
        ["reflog", "show", "-p", "-1"],
        ["log", "--diff-merges=separate", "-1"],
        ["log", "--diff-merges", "first-parent"],
        ["status", "--ignore-sub"],
        ["status", "--ignore-sub=all"],
        ["diff", "--text"],
        ["log", "--stat", "--short", "--no-color", "--"],
        ["worktree", "list", "--porcelain"],
        ["branch"],
        ["branch", "-a", "-vv"],
        ["branch", "--contains", "abc123"],
        ["branch", "--list", "work/*"],
        ["branch", "--merged=main", "--format=%(refname:short)"],
        ["branch", "--show-current"],
        ["config", "--get", "remote.origin.url"],
        ["config", "--get-regexp", "^branch\\."],
        ["config", "--list"],
        ["config", "-l", "--show-origin"],
    ],
)
def test_the_read_only_set_runs_without_a_request(argv):
    assert is_read(argv)


@pytest.mark.parametrize(
    "argv",
    [
        ["commit", "-m", "x"],
        ["rebase", "main"],
        ["push"],
        ["fetch"],
        ["worktree", "remove", "x"],
        ["worktree", "add", "x"],
        ["reflog", "expire", "--all"],
        ["reflog", "delete", "HEAD@{1}"],
        ["branch", "new-branch"],
        ["branch", "-D", "old"],
        ["branch", "-m", "a", "b"],
        ["branch", "--set-upstream-to=origin/main"],
        ["branch", "-f", "main", "HEAD"],
        ["config", "user.name", "x"],
        ["config", "--unset", "user.name"],
        ["config", "--get", "x", "--add"],
        ["config", "--file", "/etc/gitconfig", "--list"],
        ["config"],
        ["gc"],
        [],
    ],
)
def test_anything_else_is_a_write(argv):
    assert not is_read(argv)


@pytest.mark.parametrize(
    "argv",
    [
        ["log", "-c"],
        ["log", "--output=x.patch"],
        ["diff", "--output", "x.patch"],
        ["diff", "--ext-diff"],
        ["show", "--textconv", "HEAD"],
        ["log", "--exec=x"],
        ["status", "--upload-pack=x"],
        ["log", "--receive-pack", "x"],
        ["diff", "--no-index", "/etc/passwd", "/dev/null"],
        # A path outside the work tree: git diff compares the two files wherever they are (no-index mode, implicit).
        ["diff", "/dev/null", "/etc/passwd"],
        ["diff", "/dev/null", ".env"],
        ["diff", "--", "a", "../../x"],
        ["diff", "/abs/a", "b"],
        ["diff", "~/.netrc", "a"],
        ["diff", "a", "docs/../../x"],
        ["diff", "a", ".."],
        ["log", "-p", "--", "/etc/passwd"],
        ["show", "HEAD", "--", "../x"],
        ["status", "--", "/etc"],
        ["log", "--show-signature"],
        ["log", "--format=%H %G?"],
        ["show", "--pretty=format:%GS", "HEAD"],
        ["status", "--ignore-submodules=none"],
        ["diff", "--submodule=diff"],
        ["log", "--recurse-submodules"],
        ["show", "--remerge-diff", "HEAD"],
        ["log", "--diff-merges=remerge", "-1"],
        ["log", "--diff-merges=r", "-1"],
        ["log", "--diff-merges", "remerge", "-1"],
        ["show", "--diff-merges", "r"],
        # Abbreviated, as parse-options takes them (`status`).
        ["status", "--short", "--ignore-sub=none"],
        ["status", "--ignore-submod=untracked"],
        ["status", "--ignore-s=dirty"],
        ["status", "--outp=/tmp/x"],
        ["log", "--ext-d"],
        ["log", "--remerge"],
        ["log", "--diff-m=r"],
        ["log", "--diff-m", "remerge"],
        ["status", "--ex"],  # --ext-diff or --exec: ambiguous, so a write
        # Negated, as parse-options takes them: it undoes `--ignore-submodules=all`.
        ["status", "--short", "--no-ignore-submodules"],
        ["status", "--no-ignore-sub"],
        ["-p", "log"],
        ["--no-pager", "status"],
    ],
)
def test_an_option_that_writes_a_file_or_runs_a_command_makes_it_a_write(argv):
    assert not is_read(argv)


@pytest.mark.parametrize(
    "argv",
    [
        ["-C", "/etc", "status"],
        ["--git-dir=/elsewhere/.git", "log"],
        ["--work-tree", "/", "status"],
    ],
)
def test_git_never_moves_out_of_its_folder(argv):
    assert "folder" in refusal(argv)


def test_an_empty_command_or_a_nul_is_refused():
    assert refusal([]) is not None
    assert refusal(["log", "a\0b"]) is not None
    assert refusal(["status"]) is None


NO_DIFF_PROGRAM = ("--no-ext-diff", "--no-textconv")
NO_SUBMODULES = "--ignore-submodules=all"
NO_SIGNATURE = "--no-show-signature"
DIFF = (*NO_DIFF_PROGRAM, NO_SUBMODULES)
LOG = (*NO_DIFF_PROGRAM, NO_SIGNATURE, NO_SUBMODULES)


def test_reads_that_show_diffs_never_run_a_diff_program():
    assert read_argv(["diff", "--stat"]) == ("diff", *DIFF, "--stat")
    assert read_argv(["log", "-p"]) == ("log", *LOG, "-p")
    assert read_argv(["status"]) == (
        "status",
        NO_SUBMODULES,
        NO_SUBMODULES,
    )  # first and last: see below


def test_reads_ignore_submodules_and_never_check_a_signature():
    """The policy refuses what would undo these (`--no-ignore-submodules`, `--submodule=diff`, `--show-signature`):
    a read gets them, so that the repository's configuration (`log.showSignature`, a submodule's filters) runs
    nothing."""
    assert read_argv(["show", "HEAD"]) == ("show", *LOG, "HEAD")
    assert read_argv(["status", "--short"]) == (
        "status",
        NO_SUBMODULES,
        "--short",
        NO_SUBMODULES,
    )
    assert read_argv(["rev-parse", "HEAD"]) == ("rev-parse", "HEAD")
    assert read_argv(["merge-base", "a", "b"]) == ("merge-base", "a", "b")


def test_added_options_go_right_after_the_subcommand_where_nothing_takes_them():
    # The revision parser refuses an option after a path: they come first only.
    assert read_argv(["log", "-p", "a.txt"]) == ("log", *LOG, "-p", "a.txt")
    assert read_argv(["diff", "HEAD~1", "HEAD", "--src-prefix"]) == (
        "diff",
        *DIFF,
        "HEAD~1",
        "HEAD",
        "--src-prefix",
    )


def test_status_takes_options_anywhere_so_they_go_last_too():
    ignore = "--ignore-submodules=all"
    assert with_options(("status", "--short", "a.txt"), ignore) == (
        "status",
        ignore,
        "--short",
        "a.txt",
        ignore,
    )
    assert with_options(("status", "--short", "--", "a.txt"), ignore) == (
        "status",
        ignore,
        "--short",
        ignore,
        "--",
        "a.txt",
    )


def test_a_reflog_is_a_log_and_its_options_go_after_show():
    assert read_argv(["reflog", "show", "-p", "-1"]) == (
        "reflog",
        "show",
        *NO_DIFF_PROGRAM,
        NO_SIGNATURE,
        "-p",
        "-1",
    )
    assert read_argv(["reflog", "-p"]) == (
        "reflog",
        *NO_DIFF_PROGRAM,
        NO_SIGNATURE,
        "-p",
    )
    assert read_argv(["reflog"]) == ("reflog", *NO_DIFF_PROGRAM, NO_SIGNATURE)
    assert read_argv(["reflog", "show"]) == (
        "reflog",
        "show",
        *NO_DIFF_PROGRAM,
        NO_SIGNATURE,
    )
    assert read_argv(["reflog", "exists", "HEAD"]) == ("reflog", "exists", "HEAD")
    # As a request keeps it: a tuple.
    ignore = "--ignore-submodules=all"
    assert with_options(("reflog", "show", "-p"), ignore) == (
        "reflog",
        "show",
        ignore,
        "-p",
    )
    assert with_options(("reflog", "list"), "--ignore-submodules=all") == (
        "reflog",
        "list",
    )


# Fake tokens in a forge's token form, put together at run time.
FAKE = "gh" + "p_abc"
FAKE_T = "gh" + "p_TOKEN"


@pytest.mark.parametrize(
    "argv, printed, shown",
    [
        (
            ("config", "--get", "remote.origin.url"),
            "https://x-access-token:" + FAKE + "@github.com/a.git\n",
            "https://***@github.com/a.git\n",
        ),
        # GitHub's own form puts the token in the user part.
        (
            ("config", "--get", "remote.origin.url"),
            "https://" + FAKE + ":x-oauth-basic" + "@github.com/a.git\n",
            "https://***@github.com/a.git\n",
        ),
        # An unencoded @ in a password: all of it goes, up to the last @ before the host.
        (
            ("config", "--get", "remote.origin.url"),
            "https://user:p@ss@host.example/a.git\n",
            "https://***@host.example/a.git\n",
        ),
        (
            ("config", "--get", "remote.origin.url"),
            "ssh://deploy:pw@host/a.git\n",
            "ssh://deploy:***@host/a.git\n",
        ),
        (
            ("config", "--get", "remote.origin.url"),
            "https://" + FAKE + "@github.com/a.git\n",
            "https://***@github.com/a.git\n",
        ),
        (
            ("config", "--get", "remote.origin.url"),
            "ssh://git@github.com/a.git\n",
            "ssh://git@github.com/a.git\n",
        ),
        (
            ("config", "--get", "remote.origin.url"),
            "git@github.com:a.git\n",
            "git@github.com:a.git\n",
        ),
        (
            ("config", "--get", "http.https://github.com/.extraheader"),
            "AUTHORIZATION: basic eHh4\n",
            "***\n",
        ),
        (
            ("config", "--list"),
            "user.name=ada\nhttp.https://github.com/.extraheader=AUTHORIZATION: basic eHh4\nremote.origin.url=https://u:p@h/x\n",
            "user.name=ada\nhttp.https://github.com/.extraheader=***\nremote.origin.url=https://***@h/x\n",
        ),
        (
            ("config", "--get-regexp", "http"),
            "http.extraHeader AUTHORIZATION: bearer t\n",
            "http.extraHeader ***\n",
        ),
        (
            ("config", "-z", "--list"),
            "http.extraheader\nAUTHORIZATION: x\0user.name\nmax\0",
            "http.extraheader\n***\0user.name\nmax\0",
        ),
        (
            ("log", "-1"),
            "Merge https://bot:secret@ci.example/run/1\n",
            "Merge https://***@ci.example/run/1\n",
        ),
        # Lines that start with --show-origin's or --show-scope's column.
        (
            ("config", "--list", "--show-origin"),
            "file:.git/config\thttp.extraheader=AUTHORIZATION: basic eHh4\nfile:.git/config\tuser.name=ada\n",
            "file:.git/config\thttp.extraheader=***\nfile:.git/config\tuser.name=ada\n",
        ),
        (
            ("config", "--get-regexp", "http", "--show-scope"),
            "local\thttp.extraheader AUTHORIZATION: bearer abc\n",
            "local\thttp.extraheader ***\n",
        ),
        # What a failing fetch or a push prints, on stderr.
        (
            ("fetch",),
            "fatal: unable to access 'https://user:TOKEN@host/x/': error\n",
            "fatal: unable to access 'https://***@host/x/': error\n",
        ),
        (
            ("push", "origin", "main"),
            "To https://oauth2:glpat-x@gitlab.example/a.git\n",
            "To https://***@gitlab.example/a.git\n",
        ),
        # A quote never ends the authority: one inside a password can't hide what follows; text quoted after a URL
        # with no path, holding an @, hides the host too (the safe side).
        (("log",), "https://user:pa'ss@host/x\n", "https://***@host/x\n"),
        (("log",), "https://user:pa';TOKEN@host/\n", "https://***@host/\n"),
        (("log",), "see 'https://github.com',x@y\n", "see 'https://***@y\n"),
        # A URL right after another's authority, whose `:` it ends with.
        (
            ("log",),
            "https://host?next=https://TOKEN@x/\n",
            "https://host?next=https://***@x/\n",
        ),
        (
            ("config", "--list"),
            "url.https://mirror.example.com.insteadof=https://TOKEN@github.com/\n",
            "url.https://mirror.example.com.insteadof=https://***@github.com/\n",
        ),
        # Any scheme read backwards that ends in http(s) is http(s): its user goes too.
        (
            ("log",),
            "x-https://" + FAKE_T + "@github.com/a\n",
            "x-https://***@github.com/a\n",
        ),
        (
            ("log",),
            "Seehttps://" + FAKE_T + "@github.com/a\n",
            "Seehttps://***@github.com/a\n",
        ),
        # A query or fragment holding an @ right after the host, with no path: the host goes too, the safe side.
        (("log",), "https://github.com?ref=a@b\n", "https://***@b\n"),
        (("log",), "https://github.com/x#me@b\n", "https://github.com/x#me@b\n"),
        # A scheme read backwards: `git config --list` prints an insteadOf after `url.`, and git+https is https.
        (
            ("config", "--list"),
            "url.https://" + FAKE_T + "@github.com/.insteadof=https://github.com/\n",
            "url.https://***@github.com/.insteadof=https://github.com/\n",
        ),
        (
            ("config", "--list"),
            "url.https://" + FAKE_T + ":x-oauth-basic" + "@github.com/.insteadof=x\n",
            "url.https://***@github.com/.insteadof=x\n",
        ),
        (("log",), "git+https://" + FAKE_T + "@host/a\n", "git+https://***@host/a\n"),
        (("log",), "HTTPS://T@h/\n", "HTTPS://***@h/\n"),
        # A token of any length, and a password holding # or ?.
        (("log",), "https://oauth2:" + "t" * 300 + "@host/x\n", "https://***@host/x\n"),
        (("log",), "https://user:p#ss@host/x\n", "https://***@host/x\n"),
        (("log",), "https://user:p?ss@host/x\n", "https://***@host/x\n"),
    ],
)
def test_what_a_read_prints_hides_the_credentials_git_keeps(argv, printed, shown):
    assert redact(argv, printed) == shown


@pytest.mark.alone
@pytest.mark.parametrize(
    "text",
    [
        "a." * 100_000,
        "http://" * 30_000,
        ("https://" + "a" * 300 + " ") * 600,
        "https://" + "a@" * 100_000,
        "x://" * 50_000,
        ("a." * 40 + "://") * 2_500,
        "https://" + "a" * 200_000,
    ],
    ids=[
        "dotted words",
        "schemes",
        "long userinfo",
        "many at signs",
        "short schemes",
        "dotted schemes",
        "one long authority",
    ],
)
def test_redacting_a_large_output_takes_well_under_a_second(text):
    started = time.monotonic()

    redact(("show",), text)

    assert time.monotonic() - started < 1


def test_output_cut_short_never_shows_the_start_of_a_token():
    assert (
        redact(("log",), "fetching https://" + FAKE_T + "PREFIX", cut=True)
        == "fetching https://***"
    )
    # Not cut: a URL with no userinfo at the very end stays as it is.
    assert redact(("log",), "see https://github.com") == "see https://github.com"


SCHEMES = ("http", "https", "HTTPS", "git+https", "url.https", "x-https", "ssh")
BEFORE = (
    "",
    " ",
    "\t",
    "=",
    "'",
    '"',
    "(",
    ".",
    "+",
    "-",
    "https://h/x",
    "https://host?next=",
    "url.https://m.example.insteadof=",
)
AFTER = ("", "/a/b", "?q=1", "#f", "/p?x@y", "\n", "' ")
SPECIALS = "@#?'\";:"


def test_no_run_of_a_token_ever_comes_out_whatever_the_url_and_wherever_it_is_cut():
    """URLs built at random from the shapes git prints, each cut at every offset as a capped stream would be: no six
    characters in a row of a token ever show."""
    rng = random.Random(142)
    alphabet = string.ascii_letters + string.digits

    def token() -> str:
        return "".join(rng.choice(alphabet) for _ in range(rng.randint(8, 40)))

    for _ in range(2_500):
        scheme = rng.choice(SCHEMES)
        pieces = [token() for _ in range(rng.randint(1, 3))]
        if scheme.lower().endswith(("http", "https")) and rng.random() < 0.4:
            userinfo, secrets = pieces[0], pieces[:1]  # a token as the user
        else:
            password = "".join(piece + rng.choice(SPECIALS) for piece in pieces)[:-1]
            userinfo, secrets = (
                f"git:{password}",
                pieces,
            )  # an ssh URL's user is no secret, its password is
        text = (
            rng.choice(BEFORE)
            + f"{scheme}://{userinfo}@example.com"
            + rng.choice(AFTER)
        )
        for end in range(len(text) + 1):
            shown = redact(("log",), text[:end], cut=end < len(text))
            for secret in secrets:
                leaked = [
                    secret[i : i + 6]
                    for i in range(len(secret) - 5)
                    if secret[i : i + 6] in shown
                ]
                assert not leaked, (text[:end], shown)
