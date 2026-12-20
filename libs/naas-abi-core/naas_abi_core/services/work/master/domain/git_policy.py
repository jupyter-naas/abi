"""Which git commands the Master runs at once, and which wait for the owner's approval. git always runs with an argv,
never through a shell.

A read is a subcommand of the read-only set, first, with no option that writes a file or runs a command. Anything else
is a write, and a request."""

import re
from collections.abc import Sequence

READS = {"status", "log", "show", "diff", "rev-parse", "merge-base"}
# Options that write a file, run a command, or read files outside the repository, wherever they come.
UNSAFE = (
    "-c", "--output", "--ext-diff", "--textconv", "--exec", "--upload-pack", "--receive-pack", "--no-index",
    "--show-signature",  # runs gpg.program, which the repository configures
    "--recurse-submodules",  # a submodule's own configuration may name filters: reads ignore submodules
    "--remerge-diff",  # redoes a merge, with the merge driver the repository configures
    # `status` takes negations: this one undoes the `--ignore-submodules=all` that a read gets. The others either turn off an
    # option refused here, or do what a read does already (`--no-ext-diff`, `--no-textconv`).
    "--no-ignore-submodules",
)  # fmt: skip
# The reads that parse their options with parse-options, which takes them anywhere, past paths too. The others (`log`,
# `diff`, `show`, `reflog`) use the revision parser, which refuses an option after a path, and takes no abbreviation
# nor negation: there, an option a read gets right after the subcommand can't be undone.
PERMUTING = {"status"}
# `--diff-merges=remerge` (or `r`, or as the next argument) redoes a merge too.
REMERGE = {"remerge", "r"}
# Reads ignore submodules: these would look into them again.
SUBMODULES = ("--ignore-submodules", "--submodule")
SUBMODULES_IGNORED = (
    "--ignore-submodules",
    "--ignore-submodules=all",
    "--submodule",
    "--submodule=short",
    "--submodule=log",
)
# Commands that parse their options with git's parse-options (`status` among the reads) take any unique start of a long
# option for it: `--ignore-sub=none` is `--ignore-submodules=none`. A long option that starts one these watch counts as
# that one, and as a write when it starts several. Real options that are also the start of a watched one stay
# themselves: git prefers an exact name.
WATCHED = tuple(
    option
    for option in (*UNSAFE, *SUBMODULES, "--diff-merges")
    if option.startswith("--")
)
EXACT = {"--text"}  # `diff --text`, not `--textconv`
AMBIGUOUS = "--ambiguous"
# A format placeholder that checks a signature (`%G?`, `%GS`, …): gpg.program again.
SIGNATURE_PLACEHOLDER = "%G"
# Options that take git out of the folder it was asked to run in: refused outright.
RELOCATING = ("-C", "--git-dir", "--work-tree")
# `git branch` lists with these; any other option, or a name without `--list`, makes or changes a branch.
BRANCH_LISTING = {
    "-a", "--all", "-r", "--remotes", "-v", "-vv", "--verbose", "--no-color", "--color", "--no-column", "--column",
    "--show-current", "-i", "--ignore-case", "--omit-empty", "--no-abbrev", "--abbrev",
}  # fmt: skip
BRANCH_VALUES = (
    "--contains",
    "--no-contains",
    "--merged",
    "--no-merged",
    "--points-at",
    "--sort",
    "--format",
)
CONFIG_READS = ("--get", "--get-regexp", "--list", "-l")
CONFIG_SAFE = {"--get", "--get-regexp", "--list", "-l", "--show-origin", "--show-scope", "--null", "-z", "--name-only",
               "--local", "--global", "--system", "--worktree", "--includes", "--no-includes", "--bool", "--int",
               "--path", "--type", "--default"}  # fmt: skip
WORKTREE_LIST = {"--porcelain", "-v", "--verbose", "-z"}
REFLOG_WRITES = {"expire", "delete", "drop"}
# `reflog` subcommands that take no log options; any other first argument is `reflog show`'s.
REFLOG_PLAIN = {"exists", "list", *REFLOG_WRITES}
# Reads that may show a diff (`reflog` is a log, and takes `-p`): never through a diff program the repository configures.
DIFFS = {"diff", "log", "show", "reflog"}
# Reads that take paths. Given two paths of which one is outside the work tree (`/dev/null` is), `git diff` compares the
# two files wherever they are (no-index mode, which git turns on by itself): a read never names such a path. The other
# reads refuse one, so the rule is the same for all of them.
WITH_PATHS = {"status", *DIFFS}


def _named(arg: str, option: str) -> bool:
    return arg == option or arg.startswith(option + "=")


def refusal(argv: Sequence[str]) -> str | None:
    """Why git can't run this at all, read or write; None when it can."""
    if not argv:
        return (
            'Name the git command to run, like `master_git(task=44, argv=["status"])`.'
        )
    if any(not isinstance(arg, str) or "\0" in arg for arg in argv):
        return "git takes plain text arguments."
    for arg in argv:
        if not arg.startswith("-"):
            break
        if any(
            _named(arg, option) or (option == "-C" and arg.startswith("-C"))
            for option in RELOCATING
        ):
            return f"{arg.split('=')[0]} would take git out of its folder: use `task` or `project` to choose where it runs."
    return None


def is_read(argv: Sequence[str]) -> bool:
    """Whether the Master may run it without asking."""
    if not argv or argv[0].startswith("-"):
        return False  # an option before the subcommand
    argv = [argv[0], *(_unabbreviated(arg) for arg in argv[1:])]
    if AMBIGUOUS in argv:
        return False
    if any(_named(arg, option) for arg in argv for option in UNSAFE):
        return False
    if any(SIGNATURE_PLACEHOLDER in arg for arg in argv):
        return False
    if any(
        _named(arg, option) and arg not in SUBMODULES_IGNORED
        for arg in argv
        for option in SUBMODULES
    ):
        return False
    if _remerges(argv):
        return False
    command, rest = argv[0], list(argv[1:])
    if command in WITH_PATHS and any(_outside(arg) for arg in rest):
        return False
    if command in READS:
        return True
    if command == "reflog":
        return not rest or rest[0] not in REFLOG_WRITES
    if command == "worktree":
        return rest[:1] == ["list"] and all(arg in WORKTREE_LIST for arg in rest[1:])
    if command == "branch":
        return _branch_lists(rest)
    if command == "config":
        return any(arg in CONFIG_READS for arg in rest) and all(
            not arg.startswith("-") or arg.split("=")[0] in CONFIG_SAFE for arg in rest
        )
    return False


def _outside(arg: str) -> bool:
    """Whether the argument may name a file outside the work tree: an absolute path (`/dev/null` too), a home folder's
    (`~`), or one with a `..` part. A revision range (`a..b`, `a...b`, `..b`) has no `..` part: it stays a read."""
    return arg.startswith(("/", "~")) or ".." in arg.split("/")


def _branch_lists(args: list[str]) -> bool:
    listing = "--list" in args or "-l" in args
    names = []
    i = 0
    while i < len(args):
        arg = args[i]
        if (
            arg in ("--list", "-l")
            or arg in BRANCH_LISTING
            or arg.startswith(("--sort=", "--format=", "--abbrev="))
        ):
            pass
        elif any(_named(arg, option) for option in BRANCH_VALUES):
            if "=" not in arg:
                i += 1  # its value
        elif arg.startswith("-"):
            return False
        else:
            names.append(arg)
        i += 1
    return listing or not names


def _unabbreviated(arg: str) -> str:
    """The watched option `arg` stands for, with its value; `arg` itself when it stands for none, AMBIGUOUS when it
    could stand for several."""
    if not arg.startswith("--") or arg == "--":
        return arg
    name, equals, value = arg.partition("=")
    if name in WATCHED or name in EXACT or len(name) < 3:
        return arg
    meant = [option for option in WATCHED if option.startswith(name)]
    if len(meant) > 1:
        return AMBIGUOUS
    return f"{meant[0]}{equals}{value}" if meant else arg


def _remerges(argv: Sequence[str]) -> bool:
    for arg, after in zip(argv, [*argv[1:], None]):
        if arg.startswith("--diff-merges=") and arg.split("=", 1)[1] in REMERGE:
            return True
        if arg == "--diff-merges" and after in REMERGE:
            return True
    return False


def option_slot(argv: Sequence[str]) -> int | None:
    """Where the subcommand's own options go: right after it, after `show` for `reflog show`; None for a `reflog`
    subcommand that takes no log options."""
    if not argv:
        return None
    if argv[0] == "reflog":
        first = argv[1] if len(argv) > 1 else None
        if first == "show":
            return 2
        return None if first in REFLOG_PLAIN else 1
    return 1


def with_options(argv: Sequence[str], *options: str) -> tuple[str, ...]:
    """`argv` with `options` right after its subcommand, where no option can take one of them for its value, and the
    policy refuses every option that would undo them. A command that takes options anywhere (`status`) gets them last
    too, before any `--` or `--end-of-options`, where they win over any the Master gave. The others refuse an option
    after a path (`log -p a.txt`), so they get only the first ones. As it is when its subcommand takes no options of its
    own (`reflog exists`)."""
    slot = option_slot(argv)
    if slot is None:
        return tuple(argv)
    if argv[0] not in PERMUTING:
        return (*argv[:slot], *options, *argv[slot:])
    end = next(
        (
            i
            for i, arg in enumerate(argv)
            if i >= slot and arg in ("--", "--end-of-options")
        ),
        len(argv),
    )
    return (*argv[:slot], *options, *argv[slot:end], *options, *argv[end:])


# What a read gets, by subcommand: a diff never goes through a program the repository configures, a log never checks a
# signature (`log.showSignature` runs `gpg.program`), and no read looks into a submodule (its own configuration may
# name filters).
NO_DIFF_PROGRAM = ("--no-ext-diff", "--no-textconv")
NO_SIGNATURE = ("--no-show-signature",)
NO_SUBMODULES = ("--ignore-submodules=all",)
SIGNED = {"log", "show", "reflog"}
WITH_SUBMODULES = {"status", "diff", "log", "show"}
# What a read runs with as `git -c`, before its subcommand: a merge's diff, when asked for, is never redone with the
# merge driver the repository configures (`log.diffMerges=remerge`), and `status` and `diff` never run the file system
# monitor the repository configures (`core.fsmonitor`).
READ_CONFIG = ("log.diffMerges=separate", "core.fsmonitor=false")


def read_argv(argv: Sequence[str]) -> tuple[str, ...]:
    """The argv a read runs with: `NO_DIFF_PROGRAM` for a diff, `NO_SIGNATURE` for a log, `NO_SUBMODULES` for a read
    that would look into submodules. Its config is `READ_CONFIG`."""
    if not argv:
        return tuple(argv)
    options = (
        *(NO_DIFF_PROGRAM if argv[0] in DIFFS else ()),
        *(NO_SIGNATURE if argv[0] in SIGNED else ()),
        *(NO_SUBMODULES if argv[0] in WITH_SUBMODULES else ()),
    )
    return with_options(argv, *options) if options else tuple(argv)


# A URL's credentials, found by a scan rather than a pattern: it runs in linear time, whatever git printed. For each
# `://`, the scheme is read backwards from it, and any run that ends in `http` or `https` counts as http(s): `url.https`
# (as `git config --list` prints an insteadOf), `git+https`, and the safe side for anything else glued before it. The
# authority runs to the first `/`, blank or NUL: a quote never ends it, so a quote in a password can't hide what follows.
# Up to its last `@`, an http(s) URL's whole userinfo goes: a token may be its user (`https://<token>@`,
# `https://<token>:x-oauth-basic@`) or its password, of any length, holding `@`, `?`, `#` or a quote. Another scheme's
# password goes; its user (`ssh://git@host`) is no secret. A query, fragment or quoted text holding an `@` right after
# the host, with no path or blank between, hides the host too: the safe side. Output cut short (`cut`) may end inside a
# URL's authority, before its last `@`: that authority goes whole.
SCHEME = 64  # the most of a scheme read backwards: enough for any, and bounded
URL_ENDS = " \t\r\n\0/"
EXTRAHEADER_KEY = re.compile(r"(?im)(^|\t)([^\s=]*extraheader)([= ]).*$")
EXTRAHEADER = re.compile(r"extraheader", re.IGNORECASE)
HIDDEN = "***"


def redact(argv: Sequence[str], text: str, cut: bool = False) -> str:
    """What git printed, out or errors, read or approved write, with the credentials git keeps hidden: a remote URL's
    token, and every `http.*.extraheader` value (an `Authorization:` header, as CI sets it). `git config --get` of such
    a key prints its value alone, so all of it is hidden. `cut`: git printed more than `text` holds."""
    text = _hide_url_credentials(text, cut)
    if not argv or argv[0] != "config":
        return text
    if any(EXTRAHEADER.search(arg) for arg in argv[1:] if not arg.startswith("-")):
        return "\n".join(HIDDEN if line else line for line in text.split("\n"))
    if "-z" in argv or "--null" in argv:
        # Entries end with NUL, and a newline parts each key from its value.
        return "\0".join(_hide_entry(entry) for entry in text.split("\0"))
    # `--list` and `--get-regexp` print `key=value` and `key value`: the key stays, the value goes.
    return EXTRAHEADER_KEY.sub(rf"\1\2\3{HIDDEN}", text)


def _hide_entry(entry: str) -> str:
    key, newline, _ = entry.partition("\n")
    return f"{key}\n{HIDDEN}" if newline and EXTRAHEADER.search(key) else entry


def _scheme_char(char: str) -> bool:
    return char.isascii() and (char.isalnum() or char in "+.-")


def _http(scheme: str) -> bool:
    """Any scheme read backwards that ends in `http` or `https`."""
    return scheme.lower().endswith(("http", "https"))


def _authority_end(text: str, start: int) -> int:
    end = start
    while end < len(text) and text[end] not in URL_ENDS:
        end += 1
    return end


def _hide_url_credentials(text: str, cut: bool = False) -> str:
    parts, done = [], 0
    found = text.find("://")
    while found != -1:
        start = found
        while start > 0 and found - start < SCHEME and _scheme_char(text[start - 1]):
            start -= 1
        authority = found + 3
        end = _authority_end(text, authority)
        at = text.rfind("@", authority, end)
        if cut and end == len(text):
            # Cut inside its authority: the `@` found may be one inside a password. None of it shows.
            parts += [text[done:authority], HIDDEN]
            done = end
        elif at != -1 and start < found:
            if _http(text[start:found]):
                parts += [text[done:authority], HIDDEN]
                done = at
            elif (colon := text.find(":", authority, at)) != -1:
                parts += [text[done : colon + 1], HIDDEN]
                done = at
        # No `://` lies inside the authority, which holds no `/`, but the next one's `:` may end it.
        found = text.find("://", max(end - 1, found + 3))
    return "".join(parts) + text[done:]
