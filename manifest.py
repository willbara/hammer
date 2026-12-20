# SPDX-License-Identifier: GPL-3.0-or-later
"""Non-executing reader and conservative editor for simple AML string arrays."""

import re

from library import valid

FIELDS = ("require", "load_after", "load_before")


def field(k):
    return re.compile(r"(?m)^[ \t]*" + k + r"\s*=\s*\{([^{}]*)\}")


STRING = re.compile(r"""["']([^'"\n\\]+)["']""")


def parse(text):
    result = {}
    for k in FIELDS:
        m = field(k).search(text)
        if m and not STRING.sub("", m[1]).strip(" ,\t\r\n"):
            result[k] = STRING.findall(m[1])
    return result


def update(text, values):
    original = parse(text)
    for k in FIELDS:
        names = values.get(k, [])
        if any(not valid(n) or "'" in n for n in names):
            raise ValueError("Unsupported folder name.")
        if original.get(k, []) == names:
            continue
        value = " " + ", ".join('"' + n + '"' for n in names) + " " if names else ""
        m = field(k).search(text)
        if m and k in original:
            text = text[: m.start(1)] + value + text[m.end(1) :]
        else:
            if re.search(r"\b" + k + r"\s*=", text):
                raise ValueError(f"Complex {k} field. Use the raw editor.")
            start = re.search(r"(?m)^return\s*\{[ \t]*(\r?\n)", text)
            if not start:
                raise ValueError("Unsupported manifest. Use the raw editor.")
            text = text[: start.end()] + "\t" + k + " = {" + value + "}," + start[1] + text[start.end() :]
    return text
