"""Persistent libraries, corpus snapshots, mining, and processed artifacts."""

from __future__ import annotations

import bisect
import json
import os
import re
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .engine import (
    Literal, Match, Rule, application_cost, canonical_json, capture_types, decode,
    digest, encode, estimated_gain, find_matches, generalize, learn_rewrite,
    parse_pattern, pattern_from_data, render, tokenize,
)

IGNORED_DIRECTORIES = {".git", ".venv", "venv", "__pycache__", "node_modules", "outputs"}
MAX_TEXT_BYTES = 1_000_000


class UnsupportedTextFile(ValueError):
    """A file outside the size or text limits of recursive processing."""


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as temp:
        temporary = Path(temp.name)
        json.dump(value, temp, ensure_ascii=True, indent=2)
        temp.write("\n")
    try:
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip(".-")[:100] or "document"


def subreference(reference: dict, text: str, start: int, end: int) -> dict:
    beginning = reference["start_byte"]
    return {
        **reference,
        "start_byte": beginning + len(encode(text[:start])),
        "end_byte": beginning + len(encode(text[:end])),
    }


@dataclass(frozen=True)
class Proposal:
    match: Match
    replacement: str


def proposals(rule: Rule, text: str) -> List[Proposal]:
    results = []
    for match in rule.matches(text):
        try:
            replacement = rule.replace(text, match)
        except ValueError:
            continue
        results.append(Proposal(match, replacement))
    return results


def select_proposals(candidates: Sequence[Proposal], selection: Optional[int] = None) -> List[Proposal]:
    if selection is not None:
        if not 1 <= selection <= len(candidates):
            raise ValueError(f"Choose a match from 1..{len(candidates)}")
        return [candidates[selection - 1]]
    if not candidates:
        raise ValueError("No applicable matches")
    ordered = sorted(candidates, key=lambda proposal: (proposal.match.start, proposal.match.end))
    for previous, current in zip(ordered, ordered[1:]):
        if current.match.start < previous.match.end:
            raise ValueError("Some matches overlap or have ambiguous bindings. Use find and choose a match number.")
    return ordered


def apply_proposals(text: str, selected: Sequence[Proposal]) -> str:
    cursor = 0
    chunks = []
    for proposal in selected:
        match = proposal.match
        if match.start < cursor or match.end > len(text):
            raise ValueError("Patches must be ordered, non-overlapping source spans")
        chunks.extend((text[cursor:match.start], proposal.replacement))
        cursor = match.end
    chunks.append(text[cursor:])
    return "".join(chunks)


class Workspace:
    def __init__(self, output: Path):
        self.output = output.resolve()
        self.output.mkdir(parents=True, exist_ok=True)
        self.library_path = self.output / "library.json"
        self.corpus_path = self.output / "corpus.json"
        self.rules = [Rule.from_data(item) for item in read_json(self.library_path)["rules"]] if self.library_path.exists() else []
        self.corpus = read_json(self.corpus_path)["documents"] if self.corpus_path.exists() else []

    def snapshot(self, data: bytes, origin: str) -> dict:
        identity = digest(data)
        relative = f"sources/{identity}.txt"
        path = self.output / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(data)
        elif path.read_bytes() != data:
            raise ValueError(f"Snapshot integrity error: {path}")
        return {"origin": origin, "sha256": identity, "snapshot": relative, "start_byte": 0, "end_byte": len(data)}

    def source(self, path: Path, *, text_only: bool = False) -> Tuple[dict, str]:
        path = path.resolve()
        if text_only and path.stat().st_size > MAX_TEXT_BYTES:
            raise UnsupportedTextFile("over 1 MB")
        data = path.read_bytes()
        if text_only and b"\0" in data:
            raise UnsupportedTextFile("contains NUL bytes")
        return self.snapshot(data, str(path)), decode(data)

    def directory_files(self, directory: Path) -> Iterable[Path]:
        """Walk local files in a stable order, excluding generated and dependency trees."""
        base = directory.resolve()
        if base == self.output or self.output in base.parents:
            return

        def report_error(error):
            raise error

        for root, directories, files in os.walk(base, onerror=report_error):
            parent = Path(root)
            directories[:] = sorted(name for name in directories if (
                name not in IGNORED_DIRECTORIES
                and not (parent / name).is_symlink()
                and (parent / name) != self.output
                and (parent / name).resolve() == parent / name
            ))
            for name in sorted(files):
                path = parent / name
                if path.is_file() and not path.is_symlink():
                    yield path

    def read_reference(self, reference: dict) -> str:
        path = self.output / "sources" / f"{reference['sha256']}.txt"
        data = path.read_bytes()
        if digest(data) != reference["sha256"]:
            raise ValueError(f"Snapshot integrity error: {path}")
        start, end = reference["start_byte"], reference["end_byte"]
        if not 0 <= start <= end <= len(data):
            raise ValueError("Invalid source byte range")
        return decode(data[start:end])

    def save_library(self) -> None:
        write_json(self.library_path, {"version": 1, "rules": [rule.to_data() for rule in self.rules]})

    def add_rule(self, rule: Rule) -> Rule:
        for existing in self.rules:
            if existing.id == rule.id:
                def evidence_key(example):
                    return canonical_json({side: example[side] for side in ("example", "have", "want") if side in example})

                known = {evidence_key(example) for example in existing.evidence}
                for example in rule.evidence:
                    key = evidence_key(example)
                    if key not in known:
                        existing.evidence.append(example)
                        known.add(key)
                if rule.gain is not None and (existing.gain is None or rule.gain > existing.gain):
                    existing.gain = rule.gain
                if rule.output_extension:
                    existing.output_extension = rule.output_extension
                self.save_library()
                return existing
        if any(existing.name == rule.name for existing in self.rules):
            rule.name += "-" + rule.id[:8]
        self.rules.append(rule)
        self.save_library()
        return rule

    def rule(self, identifier: str) -> Rule:
        exact = [rule for rule in self.rules if rule.name == identifier or rule.id == identifier]
        matches = exact or [rule for rule in self.rules if rule.id.startswith(identifier)]
        if len(matches) != 1:
            raise ValueError(f"{'Ambiguous' if matches else 'Unknown'} rule: {identifier}")
        return matches[0]

    def ingest(self, paths: Sequence[Path]) -> Tuple[List[dict], List[str]]:
        sources = set()
        skipped = []
        for path in paths:
            path = path.resolve()
            if path.is_file():
                sources.add(path)
            elif path.is_dir():
                for candidate in path.rglob("*"):
                    if not candidate.is_file():
                        continue
                    resolved = candidate.resolve()
                    if self.output == resolved or self.output in resolved.parents:
                        continue
                    if any(part in {".git", ".venv", "__pycache__", "node_modules"} for part in candidate.relative_to(path).parts):
                        continue
                    sources.add(resolved)
            else:
                raise ValueError(f"Path does not exist: {path}")
        by_origin = {reference["origin"]: reference for reference in self.corpus}
        added = []
        for path in sorted(sources):
            if path.stat().st_size > MAX_TEXT_BYTES:
                skipped.append(f"{path} (over 1 MB)")
                continue
            data = path.read_bytes()
            if b"\0" in data:
                skipped.append(f"{path} (contains NUL bytes)")
                continue
            reference = self.snapshot(data, str(path))
            by_origin[reference["origin"]] = reference
            added.append(reference)
        self.corpus = sorted(by_origin.values(), key=lambda reference: reference["origin"])
        write_json(self.corpus_path, {"version": 1, "documents": self.corpus})
        return added, skipped

    def sample(self, value, manifest: Path, label: str) -> Tuple[str, dict]:
        if isinstance(value, str):
            return value, self.snapshot(encode(value), f"{manifest.resolve()}#{label}")
        if isinstance(value, dict) and "file" in value:
            path = manifest.parent / value["file"]
            reference, _ = self.source(path)
            reference["start_byte"] = value.get("start_byte", 0)
            reference["end_byte"] = value.get("end_byte", reference["end_byte"])
            return self.read_reference(reference), reference
        raise ValueError(f"{label} must be text or a file reference")

    def learn(self, manifest: Path) -> Rule:
        data = read_json(manifest)
        name = data.get("name", manifest.stem)
        evidence = []
        if "pairs" in data:
            pairs = []
            for index, pair in enumerate(data["pairs"]):
                have, have_ref = self.sample(pair["have"], manifest, f"pairs/{index}/have")
                want, want_ref = self.sample(pair["want"], manifest, f"pairs/{index}/want")
                pairs.append((have, want))
                evidence.append({"have": have_ref, "want": want_ref, "status": "provided"})
            rule = learn_rewrite(name, pairs, data.get("boundary", "tokens"), data.get("output_extension"), data.get("whitespace", "exact"))
        elif "examples" in data:
            examples = []
            for index, example in enumerate(data["examples"]):
                text, reference = self.sample(example, manifest, f"examples/{index}")
                examples.append(text)
                evidence.append({"example": reference, "status": "provided"})
            pattern, rows = generalize(examples)
            rule = Rule(name, pattern, gain=estimated_gain(pattern, examples, rows), boundary=data.get("boundary", "tokens"), output_extension=data.get("output_extension"), whitespace=data.get("whitespace", "exact"))
        else:
            raise ValueError("A learning manifest needs examples or pairs")
        rule.scope = data.get("scope", "")
        rule.evidence = evidence
        return self.add_rule(rule)

    def define(self, manifest: Path) -> Rule:
        data = read_json(manifest)
        have = data.get("have", data.get("pattern"))
        if not isinstance(have, (str, list)):
            raise ValueError("Provide a have pattern")
        source = parse_pattern(have) if isinstance(have, str) else pattern_from_data(have)
        want = data.get("want")
        if isinstance(want, str):
            target = parse_pattern(want, capture_types(source))
        elif isinstance(want, list):
            target = pattern_from_data(want)
        elif isinstance(want, dict) and "repeat_join" in want:
            target = pattern_from_data([want])
        elif want is None:
            target = None
        else:
            raise ValueError("Invalid want template")
        rule = Rule(data.get("name", manifest.stem), source, target, scope=data.get("scope", ""), boundary=data.get("boundary", "tokens"), output_extension=data.get("output_extension"), whitespace=data.get("whitespace", "exact"))
        for index, pair in enumerate(data.get("pairs", [])):
            have_text, have_ref = self.sample(pair["have"], manifest, f"pairs/{index}/have")
            want_text, want_ref = self.sample(pair["want"], manifest, f"pairs/{index}/want")
            matches = find_matches(rule.have, have_text, full=True, whitespace=rule.whitespace)
            predictions = [apply_proposals(have_text, [Proposal(match, rule.replace(have_text, match))]) for match in matches]
            if want_text not in predictions:
                raise ValueError(f"Defined rule fails example {index + 1}")
            rule.evidence.append({"have": have_ref, "want": want_ref, "status": "provided"})
        return self.add_rule(rule)

    def mine(self, limit: int = 20) -> List[Rule]:
        if not self.corpus:
            raise ValueError("Ingest some text files first")
        candidates = mine_macros((reference, self.read_reference(reference)) for reference in self.corpus)
        return [self.add_rule(rule) for rule in candidates[:limit]]

    def artifact(self, category: str, name: str, data: bytes, extension: str) -> Path:
        directory = self.output / category
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{safe_name(name)}-{digest(data)[:12]}{extension}"
        if path.exists() and path.read_bytes() != data:
            raise ValueError(f"An output already exists with different content: {path}")
        if not path.exists():
            path.write_bytes(data)
        return path

    def save_patch(self, rule: Rule, source_path: Path, selected: Sequence[Proposal], reference: dict, text: str) -> Tuple[Path, Path]:
        if source_path.read_bytes() != encode(text):
            raise ValueError("Source has changed since matching")
        result = apply_proposals(text, selected)
        path = self.artifact("processed", f"{source_path.stem}-{rule.name}", encode(result), rule.output_extension or source_path.suffix or ".txt")
        record = {
            "version": 1, "source": reference, "output": str(path), "output_sha256": digest(encode(result)),
            "rule": rule.to_data(), "patches": [
                {"source": subreference(reference, text, proposal.match.start, proposal.match.end),
                 "bindings": proposal.match.bindings, "replacement": proposal.replacement}
                for proposal in selected
            ],
        }
        record_path = self.artifact("patches", path.stem, canonical_json(record) + b"\n", ".json")
        return path, record_path

    def fold(self, path: Path) -> Tuple[Path, int]:
        reference, text = self.source(path)
        segments, used_rules = fold_text(text, self.rules)
        record = {"version": 1, "source": reference, "segments": segments, "rules": {rule.id: rule.to_data() for rule in used_rules}}
        if expand_fold(record) != text:
            raise ValueError("Fold did not preserve the source")
        data = json.dumps(record, ensure_ascii=True, indent=2).encode("utf-8") + b"\n"
        output = self.artifact("folded", path.name, data, ".json")
        return output, sum("rule" in segment for segment in segments)

    def expand(self, path: Path) -> Path:
        record = read_json(path)
        text = expand_fold(record)
        source = Path(record["source"]["origin"])
        return self.artifact("expanded", source.stem, encode(text), source.suffix or ".txt")


@dataclass(frozen=True)
class Region:
    text: str
    reference: dict
    kind: str


def document_regions(reference: dict, text: str) -> Iterable[Region]:
    def region(start: int, end: int, kind: str) -> Optional[Region]:
        content = text[start:end]
        if content.strip() and 3 <= len(tokenize(content)) <= 512:
            return Region(content, subreference(reference, text, start, end), kind)
        return None

    whole = region(0, len(text), "document")
    if whole:
        yield whole
    cursor = 0
    block_start = 0
    for line in text.splitlines(keepends=True):
        end = cursor + len(line)
        if line.strip():
            item = region(cursor, end, "line")
            if item:
                yield item
        else:
            block = region(block_start, cursor, "block")
            if block:
                yield block
            block_start = end
        cursor = end
    block = region(block_start, cursor, "block")
    if block:
        yield block


def nonoverlapping_regions(regions: Sequence[Region]) -> List[Region]:
    selected = []
    end_by_source = {}
    for item in sorted(regions, key=lambda region: (region.reference["origin"], region.reference["end_byte"], region.reference["start_byte"])):
        reference = item.reference
        origin = reference["origin"]
        if reference["start_byte"] >= end_by_source.get(origin, 0):
            selected.append(item)
            end_by_source[origin] = reference["end_byte"]
    return selected


def mine_macros(documents: Iterable[Tuple[dict, str]]) -> List[Rule]:
    groups = defaultdict(list)
    seen_documents = set()
    token_total = 0
    for reference, text in documents:
        if reference["sha256"] in seen_documents:
            continue
        seen_documents.add(reference["sha256"])
        token_total += len(tokenize(text))
        if token_total > 100_000:
            raise ValueError("Prototype mining supports up to 100,000 tokens. Use a smaller corpus.")
        for region in document_regions(reference, text):
            tokens = tokenize(region.text)
            first = next((token for token in tokens if token.strip()), "")
            shape = tuple("<number>" if token.isdecimal() else "<word>" if token.isidentifier() else token for token in tokens)
            groups[("exact", region.text)].append(region)
            groups[(region.kind, first, shape)].append(region)
            groups[(region.kind, first, region.text.count("\n"))].append(region)
            if region.kind != "line":
                continue
            offsets = [0]
            for token in tokens:
                offsets.append(offsets[-1] + len(token))
            for start in range(len(tokens)):
                if not tokens[start].strip():
                    continue
                for width in range(4, min(9, len(tokens) - start + 1)):
                    end = start + width
                    if not tokens[end - 1].strip():
                        continue
                    snippet = region.text[offsets[start]:offsets[end]]
                    fragment = subreference(region.reference, region.text, offsets[start], offsets[end])
                    groups[("exact", snippet)].append(Region(snippet, fragment, "phrase"))
    rules: Dict[str, Rule] = {}
    for key, group in groups.items():
        unique = nonoverlapping_regions(group)
        if len(unique) < 2:
            continue
        # Exact groups need no alignment. Fuzzy groups are capped for the prototype.
        examples = [item.text for item in unique]
        if key[0] == "exact":
            pattern, rows = (Literal(examples[0]),), [{} for _ in examples]
        else:
            unique = unique[:32]
            examples = examples[:32]
            try:
                pattern, rows = generalize(examples)
            except ValueError:
                continue
        gain = estimated_gain(pattern, examples, rows)
        if gain <= 0 or not any(isinstance(part, Literal) and part.text.strip() for part in pattern):
            continue
        rule = Rule("mined", pattern, evidence=[{"example": item.reference, "status": "mined"} for item in unique], gain=gain)
        rule.name = "macro-" + rule.id[:10]
        previous = rules.get(rule.id)
        if previous is None or gain > previous.gain:
            rules[rule.id] = rule
    return sorted(rules.values(), key=lambda rule: (-rule.gain, rule.id))


def fold_text(text: str, rules: Sequence[Rule]) -> Tuple[list, List[Rule]]:
    candidates = []
    for rule in rules:
        if rule.kind != "macro":
            continue
        # A folded application expands to the literal template plus its
        # bindings, so only exact matches can reproduce the original bytes.
        for match in rule.matches(text, exact=True):
            gain = len(tokenize(text[match.start:match.end])) - application_cost(match.bindings)
            if gain > 0:
                candidates.append((match.end, match.start, rule.id, gain, rule, match))
    candidates.sort(key=lambda item: (item[0], item[1], item[2], sorted(item[5].bindings.items())))
    ends = [candidate[0] for candidate in candidates]
    costs = [0]
    choices = []
    for index, (_, start, _, gain, _, _) in enumerate(candidates):
        previous = bisect.bisect_right(ends, start, 0, index)
        include = costs[previous] + gain
        take = include > costs[-1]
        costs.append(include if take else costs[-1])
        choices.append((take, previous))
    chosen = []
    index = len(candidates)
    while index:
        take, previous = choices[index - 1]
        if take:
            chosen.append(candidates[index - 1])
            index = previous
        else:
            index -= 1
    segments = []
    used = {}
    cursor = 0
    for end, start, _, _, rule, match in reversed(chosen):
        if start > cursor:
            segments.append({"literal": text[cursor:start]})
        segments.append({"rule": rule.id, "bindings": match.bindings})
        used[rule.id] = rule
        cursor = end
    if cursor < len(text):
        segments.append({"literal": text[cursor:]})
    return segments, list(used.values())


def expand_fold(record: dict) -> str:
    rules = {identity: Rule.from_data(data) for identity, data in record["rules"].items()}
    chunks = []
    for segment in record["segments"]:
        if "literal" in segment:
            chunks.append(segment["literal"])
        else:
            rule = rules[segment["rule"]]
            if rule.kind != "macro" or rule.id != segment["rule"]:
                raise ValueError("Folded documents must reference their original macros")
            chunks.append(render(rule.have, segment["bindings"]))
    result = "".join(chunks)
    expected = record.get("source", {}).get("sha256")
    if expected and digest(encode(result)) != expected:
        raise ValueError("Expanded content hash differs from the original source")
    return result
