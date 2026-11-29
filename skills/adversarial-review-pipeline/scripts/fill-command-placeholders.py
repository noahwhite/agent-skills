# GENERATED from shared/fill-command-placeholders.py by scripts/vendor_shared.py. Edit the source, then rerun the script.
#!/usr/bin/env python3
"""Fill the placeholders of a shell command template with environment-variable references.

  python3 fill-command-placeholders.py NAME=VAR [NAME=VAR ...] < template

Reads a `command` template on stdin and prints it with each {NAME} replaced by a reference
to the environment variable VAR. The caller then runs the printed line with `bash -c` and
puts each value in that variable's environment, so a value is never parsed as shell code:
a path or id holding a space, a quote, `$`, a backtick, a backslash, `;` or a newline
arrives as exactly that text, in one word, and cannot inject a command.

The replacement depends on where the placeholder sits, so both template styles work:
  - unquoted, also inside $(...) or backticks: "${VAR}"  (`--file {prompt_file}`)
  - inside double quotes: ${VAR}  (`"{prompt_file}"`, `out="{output_file}"`)
  - after an unquoted `#` that starts a word: left as it is (a comment)
A placeholder inside single quotes, $'...' or a ${...} expansion would not expand there,
and a template whose quotes, $( or ${ never close cannot be read safely: either exits 2 with
the reason on stderr and prints nothing. Text that is not a listed placeholder, such as
'{"permissions":...}' or ${HOME}, is printed unchanged.
"""

import re
import sys

NAME_RE = re.compile(r"[a-z][a-z0-9_]*")
VAR_RE = re.compile(r"[A-Z_][A-Z0-9_]*")
WORD_START = set(" \t\n;&|()<>")


class Refused(Exception):
    pass


def fill(template: str, names: dict[str, str]) -> str:
    out: list[str] = []
    # Each frame is [kind, paren depth]: U (command text), D (double quotes), C ($(...)),
    # B (backticks) or P (${...}).
    stack: list[list] = [["U", 0]]
    i, n = 0, len(template)

    def placeholder_at(j: int) -> str | None:
        if template[j] != "{":
            return None
        end = template.find("}", j)
        if end < 0:
            return None
        name = template[j + 1 : end]
        return name if name in names else None

    while i < n:
        c = template[i]
        kind = stack[-1][0]
        name = placeholder_at(i)
        if name is not None:
            if kind in ("U", "C", "B"):
                out.append('"${' + names[name] + '}"')
            elif kind == "D":
                out.append("${" + names[name] + "}")
            else:
                raise Refused(f"{{{name}}} is inside a ${{...}} expansion, where it cannot be filled")
            i += len(name) + 2
            continue
        two = template[i : i + 2]
        if c == "\\":
            out.append(template[i : i + 2])
            i += 2
            continue
        if kind == "D":
            if c == '"':
                stack.pop()
            elif two == "$(":
                stack.append(["C", 0])
                out.append(two)
                i += 2
                continue
            elif two == "${":
                stack.append(["P", 0])
                out.append(two)
                i += 2
                continue
            elif c == "`":
                stack.append(["B", 0])
            out.append(c)
            i += 1
            continue
        # Command text: U, C, B, or the inside of a ${...} expansion (P).
        if c == "'" or two == "$'":
            start = i + (2 if two == "$'" else 1)
            j = start
            while j < n and template[j] != "'":
                j += 2 if two == "$'" and template[j] == "\\" else 1
            if j >= n:
                raise Refused("a single quote is never closed")
            for m in re.finditer(r"\{([a-z][a-z0-9_]*)\}", template[start:j]):
                if m.group(1) in names:
                    raise Refused(f"{{{m.group(1)}}} is inside single quotes, where it would not expand")
            out.append(template[i : j + 1])
            i = j + 1
            continue
        if c == "#" and kind != "P" and (i == 0 or template[i - 1] in WORD_START):
            j = template.find("\n", i)
            j = n if j < 0 else j
            out.append(template[i:j])
            i = j
            continue
        if c == '"':
            stack.append(["D", 0])
        elif two == "$(":
            stack.append(["C", 0])
            out.append(two)
            i += 2
            continue
        elif two == "${":
            stack.append(["P", 0])
            out.append(two)
            i += 2
            continue
        elif c == "`":
            if kind == "B":
                stack.pop()
            else:
                stack.append(["B", 0])
        elif kind == "C" and c == "(":
            stack[-1][1] += 1
        elif kind == "C" and c == ")":
            if stack[-1][1]:
                stack[-1][1] -= 1
            else:
                stack.pop()
        elif kind == "P" and c == "}":
            stack.pop()
        out.append(c)
        i += 1
    if len(stack) != 1:
        raise Refused("a double quote, backtick, $( or ${ is never closed")
    return "".join(out)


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
        sys.stdout.write(fill(sys.stdin.read(), names))
    except Refused as exc:
        print(f"fill-command-placeholders: template refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
