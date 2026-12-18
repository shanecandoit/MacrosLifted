"""Pattern matching, expansion, anti-unification, and paired-rule induction."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, Union


TOKEN = re.compile(r"\r\n|\r|\n|[^\S\r\n]+|\w+|[^\w\s]")
PLACEHOLDER = re.compile(r"\{\{([A-Za-z_]\w*)(?::([a-z_]+))?\}\}")
IDENTIFIER = re.compile(r"(?:[^\W\d]|[$])[\w$]*\Z")
NATURAL = re.compile(r"(?:0|[1-9][0-9]*)\Z")
INTEGER = re.compile(r"-?(?:0|[1-9][0-9]*)\Z")
CAPTURE_TYPES = {"span", "line", "token", "identifier", "integer", "nonnegative_integer"}
MAX_CAPTURE_TOKENS = 128
MAX_REPEAT = 32


def tokenize(text: str) -> List[str]:
    return TOKEN.findall(text)


def decode(data: bytes) -> str:
    return data.decode("utf-8", errors="surrogateescape")


def encode(text: str) -> bytes:
    return text.encode("utf-8", errors="surrogateescape")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("ascii")


@dataclass(frozen=True)
class Literal:
    text: str


@dataclass(frozen=True)
class Capture:
    name: str
    kind: str = "span"


@dataclass(frozen=True)
class RepeatJoin:
    value: str
    count: str
    separator: str
    empty: str = ""
    min_count: int = 0
    max_count: int = MAX_REPEAT


Part = Union[Literal, Capture, RepeatJoin]
Pattern = Tuple[Part, ...]
Bindings = Dict[str, str]


def compact(parts: Iterable[Part]) -> Pattern:
    result: List[Part] = []
    for part in parts:
        if isinstance(part, Literal):
            if not part.text:
                continue
            if result and isinstance(result[-1], Literal):
                result[-1] = Literal(result[-1].text + part.text)
                continue
        result.append(part)
    return tuple(result)


def parse_pattern(text: str, known: Optional[Dict[str, str]] = None) -> Pattern:
    types = dict(known or {})
    parts: List[Part] = []
    cursor = 0
    for match in PLACEHOLDER.finditer(text):
        parts.append(Literal(text[cursor:match.start()]))
        name, specified = match.groups()
        kind = specified or types.get(name, "span")
        if kind not in CAPTURE_TYPES:
            raise ValueError(f"Unknown capture type: {kind}")
        if name in types and types[name] != kind:
            raise ValueError(f"Conflicting capture types for {name}")
        types[name] = kind
        parts.append(Capture(name, kind))
        cursor = match.end()
    parts.append(Literal(text[cursor:]))
    return compact(parts)


def capture_types(pattern: Pattern) -> Dict[str, str]:
    types: Dict[str, str] = {}
    for part in pattern:
        if isinstance(part, Capture):
            if not re.fullmatch(r"[A-Za-z_]\w*", part.name) or part.kind not in CAPTURE_TYPES:
                raise ValueError(f"Invalid capture: {part}")
            if part.name in types and types[part.name] != part.kind:
                raise ValueError(f"Conflicting capture types for {part.name}")
            types[part.name] = part.kind
    return types


def accepts(kind: str, value: str) -> bool:
    if kind == "span":
        return True
    if kind == "line":
        return bool(value) and "\n" not in value and "\r" not in value
    if kind == "token":
        return len(tokenize(value)) == 1
    if kind == "identifier":
        return IDENTIFIER.fullmatch(value) is not None
    if kind == "integer":
        return INTEGER.fullmatch(value) is not None
    if kind == "nonnegative_integer":
        return NATURAL.fullmatch(value) is not None
    raise ValueError(f"Unknown capture type: {kind}")


def render(parts: Pattern, bindings: Bindings) -> str:
    pieces: List[str] = []
    for part in parts:
        if isinstance(part, Literal):
            pieces.append(part.text)
        elif isinstance(part, Capture):
            if part.name not in bindings:
                raise ValueError(f"Missing parameter: {part.name}")
            value = bindings[part.name]
            if not accepts(part.kind, value):
                raise ValueError(f"{part.name} must be a {part.kind}")
            pieces.append(value)
        else:
            value = bindings.get(part.value)
            count = bindings.get(part.count)
            if value is None or count is None or not NATURAL.fullmatch(count):
                raise ValueError("repeat_join requires a value and a nonnegative integer count")
            repetitions = int(count)
            if not part.min_count <= repetitions <= part.max_count:
                raise ValueError(f"Repeat count must be in {part.min_count}..{part.max_count}")
            pieces.append(part.separator.join([value] * repetitions) if repetitions else part.empty)
    return "".join(pieces)


def display(parts: Pattern) -> str:
    chunks = []
    for part in parts:
        if isinstance(part, Literal):
            chunks.append(part.text)
        elif isinstance(part, Capture):
            chunks.append("{{" + part.name + ":" + part.kind + "}}")
        else:
            chunks.append(
                f"repeat_join({part.value}, {part.count}, separator={part.separator!r}, "
                f"empty={part.empty!r}, range={part.min_count}..{part.max_count})"
            )
    return "".join(chunks)


def pattern_data(parts: Pattern) -> list:
    result = []
    for part in parts:
        if isinstance(part, Literal):
            result.append({"literal": part.text})
        elif isinstance(part, Capture):
            result.append({"capture": part.name, "type": part.kind})
        else:
            result.append({"repeat_join": {
                "value": part.value, "count": part.count, "separator": part.separator,
                "empty": part.empty, "min_count": part.min_count, "max_count": part.max_count,
            }})
    return result


def pattern_from_data(items: list) -> Pattern:
    parts: List[Part] = []
    for item in items:
        if "literal" in item:
            parts.append(Literal(item["literal"]))
        elif "capture" in item:
            parts.append(Capture(item["capture"], item.get("type", "span")))
        elif "repeat_join" in item:
            parts.append(RepeatJoin(**item["repeat_join"]))
        else:
            raise ValueError(f"Unknown pattern part: {item}")
    return compact(parts)


@dataclass
class Rule:
    name: str
    have: Pattern
    want: Optional[Pattern] = None
    evidence: list = field(default_factory=list)
    scope: str = ""
    gain: Optional[int] = None
    boundary: str = "tokens"
    output_extension: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.name or not self.have:
            raise ValueError("A rule needs a name and a nonempty source pattern")
        if self.boundary not in {"tokens", "lines"}:
            raise ValueError("Boundary must be tokens or lines")
        if self.output_extension and not re.fullmatch(r"\.[A-Za-z0-9][A-Za-z0-9._-]*", self.output_extension):
            raise ValueError("Output extension must be a file suffix, such as .js")
        if any(isinstance(part, RepeatJoin) for part in self.have):
            raise ValueError("Constructors belong in the target pattern")
        types = capture_types(self.have)
        if self.want is None:
            return
        for part in self.want:
            if isinstance(part, Capture) and types.get(part.name) != part.kind:
                raise ValueError(f"Unbound or conflicting target parameter: {part.name}")
            if isinstance(part, RepeatJoin):
                if part.value not in types or types.get(part.count) not in {"integer", "nonnegative_integer"}:
                    raise ValueError("repeat_join parameters must come from the source pattern")
                if not 0 <= part.min_count <= part.max_count <= MAX_REPEAT:
                    raise ValueError(f"Repeat bounds must be within 0..{MAX_REPEAT}")

    @property
    def kind(self) -> str:
        return "macro" if self.want is None else "rewrite"

    @property
    def id(self) -> str:
        definition = {"have": pattern_data(self.have), "want": None if self.want is None else pattern_data(self.want)}
        if self.boundary != "tokens":
            definition["boundary"] = self.boundary
        return digest(canonical_json(definition))

    def instantiate(self, bindings: Bindings) -> str:
        render(self.have, bindings)
        return render(self.have if self.want is None else self.want, bindings)

    def matches(self, text: str) -> List[Match]:
        matches = find_matches(self.have, text)
        if self.boundary == "tokens":
            return matches
        return [match for match in matches if (
            (match.start == 0 or text[match.start - 1] in "\r\n")
            and (match.end == len(text) or text[match.end] in "\r\n" or text[match.end - 1] in "\r\n")
        )]

    def to_data(self) -> dict:
        return {
            "id": self.id, "name": self.name, "kind": self.kind, "have": pattern_data(self.have),
            "want": None if self.want is None else pattern_data(self.want),
            "evidence": self.evidence, "scope": self.scope, "gain": self.gain, "boundary": self.boundary,
            "output_extension": self.output_extension,
        }

    @classmethod
    def from_data(cls, data: dict) -> Rule:
        rule = cls(
            data["name"], pattern_from_data(data["have"]),
            None if data.get("want") is None else pattern_from_data(data["want"]),
            data.get("evidence", []), data.get("scope", ""), data.get("gain"), data.get("boundary", "tokens"),
            data.get("output_extension"),
        )
        if data.get("id", rule.id) != rule.id:
            raise ValueError(f"Rule identity mismatch: {rule.name}")
        return rule


@dataclass(frozen=True)
class Match:
    start: int
    end: int
    bindings: Bindings


def find_matches(pattern: Pattern, text: str, *, full: bool = False, limit: int = 5000) -> List[Match]:
    """Enumerate bounded, token-aligned matches, including alternate bindings."""
    tokens = tokenize(text)
    offsets = [0]
    for token in tokens:
        offsets.append(offsets[-1] + len(token))
    steps = [tuple(tokenize(part.text)) if isinstance(part, Literal) else part for part in pattern]
    matches: List[Match] = []
    visits = 0

    def walk(step: int, position: int, start: int, bindings: Bindings) -> None:
        nonlocal visits
        visits += 1
        if visits > 250_000:
            raise ValueError("Match search budget exceeded. Use a more specific pattern or a smaller file.")
        if step == len(steps):
            if position > start and (not full or position == len(tokens)):
                matches.append(Match(offsets[start], offsets[position], dict(bindings)))
                if len(matches) > limit:
                    raise ValueError(f"More than {limit} matches. Use a more specific pattern.")
            return
        part = steps[step]
        if isinstance(part, tuple):
            if tuple(tokens[position:position + len(part)]) == part:
                walk(step + 1, position + len(part), start, bindings)
            return
        if not isinstance(part, Capture):
            raise ValueError("Cannot match an output constructor")
        if part.name in bindings:
            expected = tokenize(bindings[part.name])
            if tokens[position:position + len(expected)] == expected:
                walk(step + 1, position + len(expected), start, bindings)
            return
        minimum = 0 if part.kind == "span" else 1
        maximum = min(len(tokens), position + MAX_CAPTURE_TOKENS)
        if part.kind == "token":
            maximum = min(maximum, position + 1)
        if full and step == len(steps) - 1:
            endpoints = [len(tokens)] if position + minimum <= len(tokens) <= maximum else []
        else:
            endpoints = range(position + minimum, maximum + 1)
        next_step = steps[step + 1] if step + 1 < len(steps) else None
        for end in endpoints:
            if isinstance(next_step, tuple) and tuple(tokens[end:end + len(next_step)]) != next_step:
                continue
            value = text[offsets[position]:offsets[end]]
            if accepts(part.kind, value):
                bindings[part.name] = value
                walk(step + 1, end, start, bindings)
                del bindings[part.name]

    for start in ([0] if full else range(len(tokens))):
        walk(0, start, start, {})
    return sorted(matches, key=lambda match: (match.start, match.end, sorted(match.bindings.items())))


def infer_type(values: Sequence[str]) -> str:
    for kind in ("nonnegative_integer", "integer", "identifier", "token", "line", "span"):
        if all(accepts(kind, value) for value in values):
            return kind
    raise AssertionError("Every value is a span")


def generalize(examples: Sequence[str]) -> Tuple[Pattern, List[Bindings]]:
    """Align every sequence against the first and retain shared token anchors."""
    if not examples:
        raise ValueError("At least one example is required")
    sequences = [tokenize(example) for example in examples]
    first = sequences[0]
    if not first:
        raise ValueError("A source example must contain text")
    alignments = [{index: index for index in range(len(first))}]
    for sequence in sequences[1:]:
        alignment = {}
        for block in SequenceMatcher(None, first, sequence, autojunk=False).get_matching_blocks():
            for offset in range(block.size):
                alignment[block.a + offset] = block.b + offset
        alignments.append(alignment)
    anchors = sorted(set.intersection(*(set(alignment) for alignment in alignments)))
    binding_rows: List[Bindings] = [{} for _ in examples]
    captures: Dict[Tuple[str, ...], Capture] = {}
    parts: List[Part] = []
    previous = [0] * len(examples)

    def gap(ends: Sequence[int]) -> None:
        values = tuple("".join(sequence[start:end]) for sequence, start, end in zip(sequences, previous, ends))
        if len(set(values)) == 1:
            parts.append(Literal(values[0]))
            return
        capture = captures.get(values)
        if capture is None:
            capture = Capture(f"v{len(captures) + 1}", infer_type(values))
            captures[values] = capture
            for bindings, value in zip(binding_rows, values):
                bindings[capture.name] = value
        parts.append(capture)

    for anchor in anchors:
        positions = [alignment[anchor] for alignment in alignments]
        gap(positions)
        parts.append(Literal(first[anchor]))
        previous = [position + 1 for position in positions]
    gap([len(sequence) for sequence in sequences])
    pattern = compact(parts)
    for example, bindings in zip(examples, binding_rows):
        if render(pattern, bindings) != example:
            raise ValueError("Generalization failed to reconstruct an example")
        if not any(match.bindings == bindings for match in find_matches(pattern, example, full=True)):
            raise ValueError("Generalized captures exceed the supported matching boundaries")
    return pattern, binding_rows


def infer_repeat(source: Pattern, rows: Sequence[Bindings], wants: Sequence[str]) -> Optional[Pattern]:
    types = capture_types(source)
    for count in types:
        if types[count] != "nonnegative_integer":
            continue
        counts = [int(row[count]) for row in rows]
        if max(counts) > MAX_REPEAT or len(set(counts)) < 2:
            continue
        for value in types:
            if value == count:
                continue
            for row, target, repetitions in zip(rows, wants, counts):
                if repetitions < 2 or not row[value]:
                    continue
                item = row[value]
                separator_size, remainder = divmod(len(target) - repetitions * len(item), repetitions - 1)
                if separator_size < 0 or remainder:
                    continue
                separator = target[len(item):len(item) + separator_size]
                zero_targets = {target for target, n in zip(wants, counts) if n == 0}
                if len(zero_targets) > 1:
                    continue
                empty = next(iter(zero_targets), "")
                candidate = (RepeatJoin(value, count, separator, empty, 0 if zero_targets else 1),)
                if all(render(candidate, row) == want for row, want in zip(rows, wants)):
                    return candidate
    return None


def learn_rewrite(name: str, pairs: Sequence[Tuple[str, str]], boundary: str = "tokens", output_extension: Optional[str] = None) -> Rule:
    if len(pairs) < 2:
        raise ValueError("Supply at least two paired examples to learn a transformation")
    haves, wants = zip(*pairs)
    source, rows = generalize(haves)
    if not capture_types(source):
        raise ValueError("The source examples have no variation. Supply more diverse examples.")
    target: Optional[Pattern] = None
    if len(set(wants)) == 1:
        target = compact((Literal(wants[0]),))
    elif all(wants):
        try:
            generalized, target_rows = generalize(wants)
            mapping = {}
            for capture in capture_types(generalized):
                values = [row[capture] for row in target_rows]
                corresponding = [name for name in capture_types(source) if [row[name] for row in rows] == values]
                if len(corresponding) == 1:
                    mapping[capture] = corresponding[0]
            if len(mapping) == len(capture_types(generalized)):
                source_types = capture_types(source)
                target = tuple(
                    Capture(mapping[part.name], source_types[mapping[part.name]]) if isinstance(part, Capture) else part
                    for part in generalized
                )
        except ValueError:
            pass
    if target is None:
        target = infer_repeat(source, rows, wants)
    if target is None:
        raise ValueError("Could not explain the target with captured values or bounded repetition. Add examples or define a rule.")
    rule = Rule(name, source, target, boundary=boundary, output_extension=output_extension)
    for (have, want), row in zip(pairs, rows):
        if render(source, row) != have or rule.instantiate(row) != want:
            raise ValueError("Candidate rule failed example replay")
    return rule


def definition_cost(pattern: Pattern) -> int:
    return 1 + sum(len(tokenize(part.text)) if isinstance(part, Literal) else 2 for part in pattern)


def application_cost(bindings: Bindings) -> int:
    return 1 + sum(len(tokenize(value)) for value in bindings.values())


def estimated_gain(pattern: Pattern, examples: Sequence[str], rows: Sequence[Bindings]) -> int:
    return sum(len(tokenize(example)) - application_cost(row) for example, row in zip(examples, rows)) - definition_cost(pattern)
