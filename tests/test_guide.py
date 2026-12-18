"""Run guide.html as a script so the documented walkthrough cannot drift from the code.

The guide marks its code blocks with attributes that this test understands.

- ``<pre data-copy data-label="Git Bash">``: shell commands. Heredocs (``cat > FILE <<'TAG'``),
  ``mkdir -p`` and ``python -m macrolift`` launches are executed. The example ``cd`` is ignored
  because the walkthrough uses a temporary checkout. The suite invocation is skipped to avoid recursion.
- ``<pre data-copy data-label="REPL">``: REPL commands. Every line must run without an error.
- ``<pre data-output>``: a consecutive excerpt of the most recent REPL output (ignoring blank
  lines). ``data-output="exact"`` checks the entire output. ``…`` stands for a variable path.
- ``<pre data-file="PATH">``: the exact contents of a project file, ignoring a trailing newline.
- ``<pre data-artifact="CATEGORY">``: the contents of the artifact just saved by a command.
- ``<pre data-preview="PATH">``: the expected rewritten file for a preview diff.
- ``<pre data-expand="PATH">``: expand the folded artifact just saved and compare it to PATH.
"""

import contextlib
import difflib
import io
import os
import re
import shlex
import shutil
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urlparse

from macrolift.repl import LiftShell, main


ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "guide.html"
REPL_LABELS = {"REPL", "MacroLifting REPL"}


class GuideParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.links = []
        self.section = "top"
        self._pre = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "section" and "id" in attributes:
            self.section = attributes["id"]
        elif tag == "pre":
            self._pre = {"attrs": attributes, "text": [], "section": self.section, "line": self.getpos()[0]}
        elif tag == "a" and attributes.get("href"):
            self.links.append(attributes["href"])

    def handle_endtag(self, tag):
        if tag == "pre" and self._pre is not None:
            self._pre["text"] = "".join(self._pre["text"])
            self.blocks.append(self._pre)
            self._pre = None

    def handle_data(self, data):
        if self._pre is not None:
            self._pre["text"].append(data)


def parse_guide() -> GuideParser:
    parser = GuideParser()
    parser.feed(GUIDE.read_text(encoding="utf-8"))
    return parser


class GuideWalkthrough:
    def __init__(self, case: unittest.TestCase):
        self.case = case
        self.shell = None
        self.recent = ""

    def fail(self, block, message):
        self.case.fail(f"guide.html line {block['line']} (#{block['section']}): {message}")

    def start_session(self, argv):
        with patch.object(LiftShell, "cmdloop", autospec=True) as loop:
            self.case.assertEqual(main(argv), 0)
        loop.assert_called_once()
        self.shell = loop.call_args.args[0]

    def run_bash(self, block):
        lines = block["text"].splitlines()
        index = 0
        while index < len(lines):
            line = lines[index].strip()
            index += 1
            if not line or line.startswith("#"):
                continue
            heredoc = re.fullmatch(r"cat\s*>\s*(\S+)\s*<<\s*'?(\w+)'?", line)
            words = shlex.split(line)
            if heredoc:
                path, tag = heredoc.groups()
                body = []
                while index < len(lines) and lines[index] != tag:
                    body.append(lines[index])
                    index += 1
                if index == len(lines):
                    self.fail(block, f"unterminated heredoc {tag}")
                index += 1
                Path(path).write_bytes(("\n".join(body) + "\n").encode("utf-8"))
            elif words[0] == "cd":
                continue
            elif words[:2] == ["mkdir", "-p"]:
                for path in words[2:]:
                    Path(path).mkdir(parents=True, exist_ok=True)
            elif words[:3] == ["python", "-m", "unittest"]:
                continue
            elif words[:3] == ["python", "-m", "macrolift"]:
                argv = words[3:]
                if "-c" in argv or "--command" in argv:
                    buffer = io.StringIO()
                    with contextlib.redirect_stdout(buffer):
                        status = main(argv)
                    if status != 0:
                        self.fail(block, f"{line!r} exited with {status}:\n{buffer.getvalue()}")
                else:
                    self.start_session(argv)
            else:
                self.fail(block, f"the test does not know how to run this Git Bash command: {line!r}")

    def run_repl(self, block):
        if self.shell is None:
            self.fail(block, "a REPL block appears before any `python -m macrolift` launch")
        self.recent = ""
        for line in block["text"].splitlines():
            command = line.strip()
            if not command:
                continue
            buffer = io.StringIO()
            self.shell.had_error = False
            self.shell.stdout = buffer
            with contextlib.redirect_stdout(buffer):
                self.shell.onecmd(command)
            self.recent += buffer.getvalue()
            if self.shell.had_error:
                self.fail(block, f"command {command!r} failed:\n{buffer.getvalue()}")

    def check_output(self, block):
        produced = [line for line in self.recent.splitlines() if line.strip()]
        expected = [line for line in block["text"].splitlines() if line.strip()]
        patterns = [".*?".join(re.escape(part) for part in line.split("…")) for line in expected]
        starts = range(len(produced) - len(expected) + 1)
        if block["attrs"]["data-output"] == "exact":
            starts = [0] if len(produced) == len(expected) else []
        if not any(all(re.fullmatch(pattern, actual) for pattern, actual in zip(
            patterns, produced[start:start + len(expected)]
        )) for start in starts):
            self.fail(block, f"expected output excerpt:\n{block['text']}\nActual output:\n{self.recent}")

    def check_file(self, block):
        path = Path(block["attrs"]["data-file"])
        if not path.is_file():
            self.fail(block, f"data-file {path} does not exist")
        actual = path.read_text(encoding="utf-8").removesuffix("\n")
        if actual != block["text"].removesuffix("\n"):
            self.fail(block, f"the block differs from {path}:\n{actual}")

    def saved_path(self, block, category):
        paths = []
        for line in self.recent.splitlines():
            match = re.fullmatch(r"Saved (?:\d+ (?:rewrite|macro application)\(s\) to |exact expansion to |to )(.+)", line)
            if match and Path(match[1]).parent.name == category:
                paths.append(Path(match[1]))
        if len(paths) != 1:
            self.fail(block, f"expected one saved {category} artifact in:\n{self.recent}")
        return paths[0]

    def check_artifact(self, block):
        path = self.saved_path(block, block["attrs"]["data-artifact"])
        actual = path.read_bytes().decode("utf-8").removesuffix("\n")
        if actual != block["text"].removesuffix("\n"):
            self.fail(block, f"the block differs from saved artifact {path}:\n{actual}")

    def check_preview(self, block):
        path = Path(block["attrs"]["data-preview"])
        source = path.read_text(encoding="utf-8")
        expected = block["text"] + ("\n" if source.endswith("\n") else "")
        diff = "".join(difflib.unified_diff(
            source.splitlines(keepends=True), expected.splitlines(keepends=True),
            fromfile=str(path), tofile=f"{path} (preview)",
        ))
        if diff not in self.recent:
            self.fail(block, f"expected preview diff:\n{diff}\nActual output:\n{self.recent}")

    def check_expand(self, block):
        path = self.saved_path(block, "folded")
        command = block["text"].replace("outputs/folded/FILENAME.json", shlex.quote(str(path)))
        self.run_repl({**block, "text": command})
        expanded = self.saved_path(block, "expanded")
        self.case.assertEqual(expanded.read_bytes(), Path(block["attrs"]["data-expand"]).read_bytes())

    def run(self, blocks):
        for block in blocks:
            attrs = block["attrs"]
            if "data-copy" in attrs:
                label = attrs.get("data-label", "")
                if label == "Git Bash":
                    self.run_bash(block)
                elif label in REPL_LABELS:
                    self.run_repl(block)
                else:
                    self.fail(block, f"unknown code block label {label!r}")
            if "data-output" in attrs:
                self.check_output(block)
            if "data-file" in attrs:
                self.check_file(block)
            if "data-artifact" in attrs:
                self.check_artifact(block)
            if "data-preview" in attrs:
                self.check_preview(block)
            if "data-expand" in attrs:
                self.check_expand(block)


class GuideTests(unittest.TestCase):
    def test_walkthrough_commands_and_outputs(self):
        guide = parse_guide()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(ROOT / "examples", root / "examples")
            previous = Path.cwd()
            os.chdir(root)
            try:
                GuideWalkthrough(self).run(guide.blocks)
            finally:
                os.chdir(previous)

    def test_local_links_exist(self):
        for href in parse_guide().links:
            target = urlparse(href)
            if target.scheme or target.netloc or not target.path:
                continue
            with self.subTest(href=href):
                self.assertTrue((ROOT / unquote(target.path)).exists(), f"guide.html links to a missing file: {href}")


if __name__ == "__main__":
    unittest.main()
