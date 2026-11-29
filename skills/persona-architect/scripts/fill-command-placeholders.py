# GENERATED from shared/fill-command-placeholders.py by scripts/vendor_shared.py. Edit the source, then rerun the script.
#!/usr/bin/env python3
"""Fill the placeholders of a shell command template with environment-variable references.

  python3 fill-command-placeholders.py NAME=VAR [NAME=VAR ...] < template

Reads a `command` template on stdin and prints it with each {NAME} replaced by
${VAR+"${VAR}"}, a reference to the environment variable VAR. The caller then runs the printed
line with bash and puts each value in that variable's environment, so a value is never parsed as
shell code: a path or id holding a space, a quote, `$`, a backtick, a backslash, `;` or a newline
arrives as exactly that text, in one word, and cannot inject a command.

The replacement is the same wherever the placeholder sits, so the template is never parsed: bash
expands ${VAR+"${VAR}"} to the value as one unsplit, unglobbed word unquoted (`--file
{prompt_file}`), inside double quotes (`"{prompt_file}"`, `out="{output_file}"`), inside $(...),
backticks, an unquoted here-document or a ${...} default, and glued to other text. Like any shell
variable it does not expand inside single quotes, $'...' or a quoted here-document (<<'EOF'), so
never put a placeholder there. Text that is not a listed placeholder, such as '{"permissions":...}'
or ${HOME}, is printed unchanged.

The one template refused (exit 2) has a listed placeholder right after a backslash, such as
"a\\{prompt_file}", also across backslash-newline line continuations and whatever the number of
backslashes: one could escape the `$` of the reference and leave the value unquoted, and inside
backticks bash removes a level of backslashes before the inner parse, so an even run is no safer.
Put any other character between them, for example "a\\\\""{prompt_file}".

The reference is right for one shell parse. A template that hands a filled placeholder to a
second parse, through eval or bash -c "...", parses the value as shell text there.
"""

import re
import sys

NAME_RE = re.compile(r"[a-z][a-z0-9_]*")
VAR_RE = re.compile(r"[A-Z_][A-Z0-9_]*")
PLACEHOLDER_RE = re.compile(r"\{([a-z][a-z0-9_]*)\}")


class EscapedPlaceholder(ValueError):
    pass


def follows_backslash(template: str, start: int) -> bool:
    """True when the text before `start`, less any backslash-newline continuations, ends in `\\`."""
    end = start
    while end >= 2 and template.startswith("\\\n", end - 2):
        end -= 2
    return end >= 1 and template[end - 1] == "\\"


def fill(template: str, names: dict[str, str]) -> str:
    def reference(m: re.Match) -> str:
        name = m.group(1)
        var = names.get(name)
        if var is None:
            return m.group(0)
        if follows_backslash(template, m.start()):
            raise EscapedPlaceholder(
                f"{{{name}}} follows a backslash, which can escape the `$` of its reference; "
                "put another character between them"
            )
        return '${' + var + '+"${' + var + '}"}'

    return PLACEHOLDER_RE.sub(reference, template)


def main(argv: list[str]) -> int:
    names: dict[str, str] = {}
    for arg in argv:
        name, sep, var = arg.partition("=")
        if not sep or not NAME_RE.fullmatch(name) or not VAR_RE.fullmatch(var):
            print(f"fill-command-placeholders: expected NAME=VAR, got {arg!r}", file=sys.stderr)
            return 2
        names[name] = var
    if not names:
        print("fill-command-placeholders: name at least one NAME=VAR", file=sys.stderr)
        return 2
    try:
        filled = fill(sys.stdin.read(), names)
    except EscapedPlaceholder as e:
        print(f"fill-command-placeholders: {e}", file=sys.stderr)
        return 2
    sys.stdout.write(filled)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
