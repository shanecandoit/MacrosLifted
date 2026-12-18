import json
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


if __name__ == "__main__":
    unittest.main()
