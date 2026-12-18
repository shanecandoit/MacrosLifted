"""The interactive MacroLifting shell."""

from __future__ import annotations

import argparse
import cmd
import difflib
import json
import shlex
import sys
from pathlib import Path

from .engine import capture_types, display, encode
from .workspace import UnsupportedTextFile, Workspace, apply_proposals, proposals, select_proposals


def arguments(line: str, minimum: int, maximum: int, usage: str) -> list:
    values = shlex.split(line)
    if not minimum <= len(values) <= maximum:
        raise ValueError(f"Usage: {usage}")
    return values


class LiftShell(cmd.Cmd):
    intro = "MacroLifting REPL. Type help to see commands."
    prompt = "lift> "

    def __init__(self, workspace: Workspace):
        super().__init__()
        self.workspace = workspace
        self.had_error = False

    def onecmd(self, line: str):
        try:
            return super().onecmd(line)
        except (ValueError, OSError, KeyError, TypeError) as error:
            print(f"Error: {error}", file=self.stdout)
            self.had_error = True
            return False

    def emptyline(self):
        return False

    def default(self, line):
        print(f"Unknown command: {line.split()[0]}. Type help.", file=self.stdout)
        self.had_error = True

    def do_ingest(self, line):
        """ingest PATH [PATH ...] - snapshot text files or directories for mining."""
        paths = shlex.split(line)
        if not paths:
            raise ValueError("Usage: ingest PATH [PATH ...]")
        added, skipped = self.workspace.ingest([Path(path) for path in paths])
        print(f"Ingested {len(added)} document(s). Corpus has {len(self.workspace.corpus)} document(s).")
        for message in skipped:
            print(f"Skipped {message}")
        print(self.workspace.corpus_path)

    def do_corpus(self, line):
        """corpus - list ingested documents and their snapshot IDs."""
        arguments(line, 0, 0, "corpus")
        for reference in self.workspace.corpus:
            print(f"{reference['sha256'][:12]}  {reference['origin']}")
        print(f"{len(self.workspace.corpus)} document(s)")

    def do_mine(self, line):
        """mine [LIMIT] - discover macros in the ingested corpus."""
        values = arguments(line, 0, 1, "mine [LIMIT]")
        limit = int(values[0]) if values else 20
        if limit < 1:
            raise ValueError("Limit must be positive")
        rules = self.workspace.mine(limit)
        for rule in rules:
            print(f"{rule.name:<24}  gain~{rule.gain:<5}  {len(rule.evidence)} examples")
        print(f"Saved {len(rules)} candidate macro(s) to {self.workspace.library_path}")

    def do_learn(self, line):
        """learn MANIFEST.json - infer a macro from examples or a rewrite from have/want pairs."""
        path, = arguments(line, 1, 1, "learn MANIFEST.json")
        self._print_rule(self.workspace.learn(Path(path)))
        print(f"Saved to {self.workspace.library_path}")

    def do_define(self, line):
        """define RULE.json - register an explicitly authored have/want rule or macro."""
        path, = arguments(line, 1, 1, "define RULE.json")
        self._print_rule(self.workspace.define(Path(path)))
        print(f"Saved to {self.workspace.library_path}")

    def do_rules(self, line):
        """rules - list saved macros and rewrites."""
        arguments(line, 0, 0, "rules")
        for rule in self.workspace.rules:
            gain = f"  gain~{rule.gain}" if rule.gain is not None else ""
            print(f"{rule.id[:12]}  {rule.kind:<7} {rule.name} ({len(rule.evidence)} examples){gain}")
        print(f"{len(self.workspace.rules)} rule(s)")

    def _print_rule(self, rule):
        print(f"{rule.name} [{rule.kind}, {rule.id[:12]}]")
        print("Have:")
        print(display(rule.have))
        if rule.want is not None:
            print("Want:")
            print(display(rule.want))
        if rule.scope:
            print(f"Scope: {rule.scope}")
        print(f"Match boundary: {rule.boundary}")
        print(f"Whitespace: {rule.whitespace}")
        if rule.output_extension:
            print(f"Output extension: {rule.output_extension}")
        print(f"Evidence: {len(rule.evidence)} example(s)")

    def do_show(self, line):
        """show RULE - display the pattern, target construction and scope."""
        identifier, = arguments(line, 1, 1, "show RULE")
        self._print_rule(self.workspace.rule(identifier))

    def do_examples(self, line):
        """examples RULE [NUMBER] - inspect the original evidence and its source references."""
        values = arguments(line, 1, 2, "examples RULE [NUMBER]")
        rule = self.workspace.rule(values[0])
        numbered = list(enumerate(rule.evidence, 1))
        if len(values) == 2:
            index = int(values[1])
            if not 1 <= index <= len(numbered):
                raise ValueError(f"Choose an example from 1..{len(numbered)}")
            numbered = [numbered[index - 1]]
        for index, evidence in numbered:
            print(f"Example {index} ({evidence.get('status', 'unknown')})")
            for side in ("example", "have", "want"):
                if side in evidence:
                    reference = evidence[side]
                    print(f"  {side}: {reference['origin']} bytes {reference['start_byte']}..{reference['end_byte']}")
                    print(self.workspace.read_reference(reference))
        if not numbered:
            print("No examples attached")

    def do_find(self, line):
        """find RULE [PATH] - enumerate matches in a file, directory or the ingested corpus."""
        values = arguments(line, 1, 2, "find RULE [PATH]")
        rule = self.workspace.rule(values[0])
        directory = False
        if len(values) == 2:
            path = Path(values[1])
            directory = path.is_dir()
            documents = self._directory_documents(path) if directory else [(path, *self.workspace.source(path))]
        else:
            documents = [(Path(reference["origin"]), reference, self.workspace.read_reference(reference)) for reference in self.workspace.corpus]
        total = 0
        for path, reference, text in documents:
            try:
                candidates = proposals(rule, text)
            except ValueError as error:
                if not directory:
                    raise
                self.had_error = True
                print(f"Skipped {path}: {error}")
                continue
            if candidates:
                print(reference["origin"])
            for index, candidate in enumerate(candidates, 1):
                match = candidate.match
                first = text.count("\n", 0, match.start) + 1
                last = text.count("\n", 0, max(match.start, match.end - 1)) + 1
                print(f"{index:>3}. lines {first}..{last}  {json.dumps(match.bindings, ensure_ascii=True)}")
                if rule.kind == "rewrite":
                    print(f"     -> {candidate.replacement!r}")
            total += len(candidates)
        print(f"{total} applicable match(es)")

    def do_suggest(self, line):
        """suggest FILE - list library rules applicable to a file."""
        filename, = arguments(line, 1, 1, "suggest FILE")
        _, text = self.workspace.source(Path(filename))
        applicable = 0
        for rule in self.workspace.rules:
            try:
                count = len(proposals(rule, text))
            except ValueError as error:
                print(f"{rule.name}: {error}")
                continue
            if count:
                print(f"{rule.name:<24} {rule.kind:<7} {count} match(es)")
                applicable += 1
        print(f"{applicable} applicable rule(s)")

    def _directory_documents(self, directory):
        for path in self.workspace.directory_files(directory):
            try:
                reference, text = self.workspace.source(path, text_only=True)
            except UnsupportedTextFile as error:
                print(f"Skipped {path}: {error}")
                continue
            except (OSError, ValueError) as error:
                print(f"Skipped {path}: {error}")
                self.had_error = True
                continue
            yield path, reference, text

    def _write_or_preview(self, rule, path, reference, text, selected, *, write):
        result = apply_proposals(text, selected)
        if write:
            output, record = self.workspace.save_patch(rule, path, selected, reference, text)
            print(f"Saved {len(selected)} rewrite(s) to {output}")
            print(f"Patch evidence: {record}")
        else:
            diff = "".join(line.rstrip("\r\n") + "\n" for line in difflib.unified_diff(
                text.splitlines(keepends=True), result.splitlines(keepends=True),
                fromfile=str(path), tofile=f"{path} (preview)"))
            print(diff or "The rule produces identical text.", end="\n" if not diff.endswith("\n") else "")

    def _patch(self, line, *, write: bool):
        values = arguments(line, 2, 3, "apply RULE PATH [MATCH_NUMBER]" if write else "preview RULE PATH [MATCH_NUMBER]")
        rule = self.workspace.rule(values[0])
        if rule.kind != "rewrite":
            raise ValueError("Choose a rewrite rule. Use fold or render for macros.")
        path = Path(values[1])
        selection = int(values[2]) if len(values) == 3 else None
        if not path.is_dir():
            reference, text = self.workspace.source(path)
            selected = select_proposals(proposals(rule, text), selection)
            self._write_or_preview(rule, path, reference, text, selected, write=write)
            return
        if selection is not None:
            raise ValueError("A match number requires a single file. Use find RULE DIRECTORY to locate files.")

        matched = rewrites = unmatched = review = 0
        for filename, reference, text in self._directory_documents(path):
            try:
                candidates = proposals(rule, text)
                if not candidates:
                    unmatched += 1
                    continue
                selected = select_proposals(candidates)
                if write:
                    print(filename)
                self._write_or_preview(rule, filename, reference, text, selected, write=write)
            except (OSError, ValueError) as error:
                print(f"Skipped {filename}: {error}")
                review += 1
                self.had_error = True
                continue
            matched += 1
            rewrites += len(selected)
        print(f"{'Saved' if write else 'Previewed'} {rewrites} rewrite(s) across {matched} file(s). "
              f"{unmatched} file(s) without matches; {review} file(s) with rewrite errors.")

    def do_preview(self, line):
        """preview RULE PATH [MATCH_NUMBER] - show proposed diffs for a file or directory."""
        self._patch(line, write=False)

    def do_apply(self, line):
        """apply RULE PATH [MATCH_NUMBER] - save rewritten files and patch records under outputs/."""
        self._patch(line, write=True)

    def do_render(self, line):
        """render RULE [NAME=VALUE ...] - fill a rule's parameters and save its expansion."""
        values = shlex.split(line)
        if not values:
            raise ValueError("Usage: render RULE [NAME=VALUE ...]")
        rule = self.workspace.rule(values[0])
        bindings = {}
        types = capture_types(rule.have)
        for argument in values[1:]:
            name, separator, value = argument.partition("=")
            if not separator or name not in types or name in bindings:
                raise ValueError(f"Invalid parameter: {argument}. Expected {', '.join(types)}")
            bindings[name] = value
        text = rule.instantiate(bindings)
        path = self.workspace.artifact("generated", rule.name, encode(text), rule.output_extension or ".txt")
        print(text)
        print(f"Saved to {path}")

    def do_fold(self, line):
        """fold FILE - encode text as macro applications and literals, then save JSON."""
        filename, = arguments(line, 1, 1, "fold FILE")
        path, count = self.workspace.fold(Path(filename))
        print(f"Saved {count} macro application(s) to {path}")

    def do_expand(self, line):
        """expand FOLDED.json - reconstruct original bytes and save a text file."""
        filename, = arguments(line, 1, 1, "expand FOLDED.json")
        path = self.workspace.expand(Path(filename))
        print(f"Saved exact expansion to {path}")

    def do_exit(self, line):
        """exit - leave the REPL. The library retains all saved rules."""
        return True

    do_quit = do_exit

    def do_EOF(self, line):
        print()
        return True


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MacroLifting example-driven text rewriting REPL")
    parser.add_argument("--output", type=Path, default=Path("outputs"), help="workspace and processed artifact directory")
    parser.add_argument("--command", "-c", action="append", help="run a REPL command without interactive input (repeatable)")
    args = parser.parse_args(argv)
    shell = LiftShell(Workspace(args.output))
    if args.command:
        for command in args.command:
            if shell.onecmd(command):
                break
    else:
        try:
            shell.cmdloop()
        except KeyboardInterrupt:
            print()
    return 1 if shell.had_error else 0
