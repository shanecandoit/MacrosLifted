import json
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from macrolift.engine import (
    Rule, decode, encode, find_matches, generalize, learn_rewrite, parse_pattern,
    render, tokenize,
)
from macrolift.workspace import (
    Workspace, apply_proposals, proposals, select_proposals,
)
from macrolift.repl import main


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class EngineTests(unittest.TestCase):
    def test_lossless_tokens(self):
        data = b"a\r\n\t\xff\xc3\xa9\n  b\r"
        text = decode(data)
        self.assertEqual(encode("".join(tokenize(text))), data)

    def test_shared_capture(self):
        pattern = parse_pattern("{{name:identifier}} / {{name}}")
        self.assertEqual(find_matches(pattern, "alpha / alpha", full=True)[0].bindings, {"name": "alpha"})
        self.assertEqual(find_matches(pattern, "alpha / beta", full=True), [])

    def test_variable_width_generalization(self):
        examples = ["[a b] done", "[longer value here] done", "[] done"]
        pattern, bindings = generalize(examples)
        self.assertEqual([render(pattern, row) for row in bindings], examples)
        for example in examples:
            self.assertTrue(find_matches(pattern, example, full=True))

    def test_repeat_learning_and_boundary_conditions(self):
        pairs = [("3 * 4", "3 + 3 + 3 + 3"), ("8 * 2", "8 + 8"), ("7 * 1", "7"), ("5 * 0", "0")]
        rule = learn_rewrite("repeat", pairs, boundary="lines")
        text = "12 * 5\r\n2 * 0\n6 * 1\n3 * 33\n-3 * 4\n3 * 4.5\n"
        selected = select_proposals(proposals(rule, text))
        self.assertEqual(len(selected), 3)
        self.assertEqual(apply_proposals(text, selected), "12 + 12 + 12 + 12 + 12\r\n0\n6\n3 * 33\n-3 * 4\n3 * 4.5\n")

    def test_ambiguous_matches_require_selection(self):
        rule = Rule("ambiguous", parse_pattern("x {{value:span}}"), parse_pattern("{{value:span}}"))
        candidates = proposals(rule, "x one two")
        self.assertGreater(len(candidates), 1)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            select_proposals(candidates)
        self.assertEqual(len(select_proposals(candidates, 1)), 1)

    def test_loose_rewrite_preserves_outer_layout_and_captured_text(self):
        rule = Rule(
            "layout", parse_pattern("  old(\n    {{value:expr}}\n  );\n"),
            parse_pattern("  begin();\n  new({{value:expr}});\n", {"value": "expr"}),
            boundary="lines", whitespace="loose",
        )
        source = 'function f() {\r\n\told(\r\n\t\tcall("x)", other(\r\n  1))\r\n\t);\r\n}\r\n'
        expected = 'function f() {\r\n\tbegin();\r\n\tnew(call("x)", other(\r\n  1)));\r\n}\r\n'
        selected = select_proposals(proposals(rule, source))
        self.assertEqual(apply_proposals(source, selected), expected)
        self.assertEqual(Rule.from_data(rule.to_data()).id, rule.id)
        exact = Rule("layout", rule.have, rule.want, boundary="lines")
        self.assertNotEqual(exact.id, rule.id)
        self.assertEqual(proposals(exact, source), [])
        old_data = exact.to_data()
        del old_data["whitespace"]
        self.assertEqual(Rule.from_data(old_data).id, exact.id)

    def test_learn_balanced_expression_from_nested_and_simple_examples(self):
        rule = learn_rewrite("migration", [
            ("console.log(value);", "logger.info(value);"),
            ("console.log(format(user));", "logger.info(format(user));"),
            ("console.log(item.name);", "logger.info(item.name);"),
        ], boundary="lines", whitespace="loose")
        self.assertEqual(rule.have, parse_pattern("console.log({{v1:expr}});"))
        source = '    console.log( format(user.name, lookup("x)")) );\r\n'
        candidates = proposals(rule, source)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(apply_proposals(source, select_proposals(candidates)),
                         '    logger.info(format(user.name, lookup("x)")));\r\n')
        self.assertEqual(proposals(rule, "console.log(foo(bar);\n"), [])


class WorkspaceTests(unittest.TestCase):
    def test_learning_and_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = Workspace(root / "outputs")
            rule = workspace.learn(EXAMPLES / "javascript-map.json")
            source = (EXAMPLES / "inputs" / "loop.js").read_text(encoding="utf-8")
            result = apply_proposals(source, select_proposals(proposals(rule, source)))
            self.assertEqual(result, "const names = users.map(user => getName(user));\n")
            reloaded = Workspace(workspace.output)
            saved = reloaded.rule("loop-to-map")
            self.assertEqual(saved.id, rule.id)
            first = saved.evidence[0]
            self.assertIn("const prices", reloaded.read_reference(first["have"]))

    def test_additional_translation_families(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Workspace(Path(directory) / "outputs")
            fixtures = [
                ("javascript-filter.json", "filter.js", "const valid = orders.filter(order => isValid(order));\n"),
                ("python-to-javascript.json", "list-comprehension.py", "const aliases = people.map(person => get_alias(person));\n"),
            ]
            for manifest, filename, expected in fixtures:
                with self.subTest(manifest=manifest):
                    rule = workspace.learn(EXAMPLES / manifest)
                    path = EXAMPLES / "inputs" / filename
                    reference, source = workspace.source(path)
                    selected = select_proposals(proposals(rule, source))
                    self.assertEqual(apply_proposals(source, selected), expected)
                    output, _ = workspace.save_patch(rule, path, selected, reference, source)
                    self.assertEqual(output.suffix, ".js")

    def test_formats_and_exact_fold_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = Workspace(root / "outputs")
            workspace.learn(EXAMPLES / "service-macro.json")
            workspace.ingest([EXAMPLES / "corpus"])
            workspace.mine(10)
            self.assertEqual(len(workspace.rule("service-card").evidence), 4)
            source = root / "service.txt"
            data = (EXAMPLES / "inputs" / "service.txt").read_bytes() + b"\r\n\xff\t"
            source.write_bytes(data)
            folded, count = workspace.fold(source)
            self.assertGreater(count, 0)
            expanded = workspace.expand(folded)
            self.assertEqual(expanded.read_bytes(), data)

    def test_defined_loose_rule_and_lossless_macro_fold(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = Workspace(root / "outputs")
            manifest = root / "rule.json"
            manifest.write_text(json.dumps({
                "name": "normalize",
                "have": "old({{value:expr}});",
                "want": "new({{value}});",
                "whitespace": "loose",
                "boundary": "lines",
                "pairs": [{"have": "\told( x );\r\n", "want": "\tnew(x);\r\n"}],
            }), encoding="utf-8")
            rule = workspace.define(manifest)
            self.assertEqual(Workspace(workspace.output).rule("normalize").id, rule.id)
            source = root / "notes.txt"
            data = b"Service: search\nOwner: platform\nService: billing\r\nOwner: finance\r\n"
            source.write_bytes(data)
            macro = Rule("card", parse_pattern("Service: {{name:identifier}}\nOwner: {{owner:identifier}}\n"),
                         whitespace="loose")
            workspace.add_rule(macro)
            folded, count = workspace.fold(source)
            self.assertEqual(count, 1)
            self.assertEqual(workspace.expand(folded).read_bytes(), data)

    def test_patch_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = Workspace(root / "outputs")
            rule = workspace.learn(EXAMPLES / "service-format.json")
            source = EXAMPLES / "inputs" / "service.txt"
            reference, text = workspace.source(source)
            selection = select_proposals(proposals(rule, text))
            output, record = workspace.save_patch(rule, source, selection, reference, text)
            self.assertEqual(output.read_bytes(), b"warehouse,operations\n")
            patch = json.loads(record.read_text(encoding="utf-8"))
            self.assertEqual(patch["rule"]["id"], rule.id)
            self.assertEqual(workspace.read_reference(patch["patches"][0]["source"]), text.rstrip("\n"))
            self.assertEqual(source.read_bytes(), encode(text))

    def test_directory_preview_and_apply(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "project"
            nested = source / "nested"
            nested.mkdir(parents=True)
            output = source / "artifacts"
            files = {
                source / "one.txt": b"old(a)\r\n",
                nested / "two.txt": b"  old ( b )\nold(c)\n",
                source / "unmatched.txt": b"unchanged\n",
                source / "ambiguous.txt": b"old(a) old(b)\n",
                source / "binary.txt": b"old(a)\0",
                source / "large.txt": b"old(a)" + b" " * 1_000_000,
            }
            for path, content in files.items():
                path.write_bytes(content)
            (source / ".git").mkdir()
            (source / ".git" / "ignored.txt").write_text("old(x)", encoding="utf-8")
            workspace = Workspace(output)
            (output / "ignored.txt").write_text("old(x)", encoding="utf-8")
            workspace.add_rule(Rule("change", parse_pattern("old({{value:line}})"),
                                    parse_pattern("new({{value:line}})"), whitespace="loose"))

            def run(command):
                buffer = io.StringIO()
                with contextlib.redirect_stdout(buffer):
                    status = main(["--output", str(output), "-c", f'{command} change "{source}"'])
                return status, buffer.getvalue()

            status, preview = run("preview")
            self.assertEqual(status, 1, preview)
            self.assertIn("Previewed 3 rewrite(s) across 2 file(s)", preview)
            self.assertIn("Some matches overlap or have ambiguous bindings", preview)
            self.assertFalse((output / "processed").exists())
            status, applied = run("apply")
            self.assertEqual(status, 1, applied)
            self.assertIn("Saved 3 rewrite(s) across 2 file(s)", applied)
            self.assertIn("contains NUL bytes", applied)
            self.assertIn("over 1 MB", applied)
            status, found = run("find")
            self.assertEqual(status, 0, found)
            self.assertIn("6 applicable match(es)", found)
            results = {}
            for path in (output / "patches").glob("*.json"):
                patch = json.loads(path.read_text(encoding="utf-8"))
                results[Path(patch["source"]["origin"])] = Path(patch["output"]).read_bytes()
            self.assertEqual(results, {source / "one.txt": b"new(a)\r\n", nested / "two.txt": b"  new(b)\nnew(c)\n"})
            for path, content in files.items():
                self.assertEqual(path.read_bytes(), content)


if __name__ == "__main__":
    unittest.main()
