# MacroLifting - the core

Status: proposed first implementation, 2026-12-18.

This document narrows the broader design in [spec.md](spec.md) into a usable first system. [later.md](later.md) holds extensions and research questions.

## 1. Purpose

MacroLifting discovers and applies reusable text patterns and transformations from examples. A user can supply an entire corpus, a few representative fragments, an explicitly written template, or paired examples of what they have and what they want.

The system gives the user a library of inspectable rules. A rule has a pattern, named parameters, examples, and a well-defined way to construct text. A transformation also has a target pattern and a mapping from input parameters to output parameters.

The same machinery should work on source code, documentation, logs, configuration files, semi-structured records and other text. An optional language adapter can provide better boundaries, types and validation for a particular format.

The first product is an interactive tool for recognizing recurring structures, extracting their parameters, and applying example-driven rewrites.

## 2. Two kinds of learning

| Input | Learned artifact | What it enables |
| --- | --- | --- |
| Several similar text fragments | A parameterized macro | Recognition, extraction, compression and generation |
| Several paired `have` / `want` fragments | A directed transformation | Translation, refactoring, migration and normalization |
| Explicit patterns supplied by a user | A macro or transformation | Immediate use, even with zero corpus examples |

Both learning tasks operate over the same token sequences, captures and template bodies. Both retain the examples and the bindings recovered from them. A transformation can refer to two macros that were independently discovered in different corpora.

### One-sided learning

Consider two service descriptions from the corpus.

```text
Service: billing
Owner: finance
Health: /billing/health
```

```text
Service: search
Owner: platform
Health: /search/health
```

The miner can generalize both fragments into a macro.

```text
service_card(service, owner)

Service: {{service}}
Owner: {{owner}}
Health: /{{service}}/health
```

The two occurrences of `service` share a binding. A successful match extracts one value for both occurrences. Expansion with that value reproduces the matched text.

Each occurrence of `service_card` also becomes a row in a table of observed instances, with columns `service`, `owner` and a reference to the original fragment.

### Paired learning

Given two or more examples of a recurring change, discover a pattern for each side and link the corresponding parameters.

```text
HAVE                       WANT
service=billing            Service: billing
owner=finance              Owner: finance

service=search             Service: search
owner=platform             Owner: platform
```

The resulting rule shares bindings across the source and target patterns.

```text
have:
  service={{service}}
  owner={{owner}}

want:
  Service: {{service}}
  Owner: {{owner}}
```

Matching the `have` produces bindings. Instantiating the `want` with those bindings produces the translated text. A new example can refine the rule, narrow its scope, disambiguate parameters or lead to a new specialized rule.

This is programming by example applied to text structures. A corpus of paired examples supplies evidence of how the structures correspond.

## 3. Minimal representation

Use a lossless sequence of tokens, with original byte offsets and text available for every token. Tokenization can recognize word runs, digits, punctuation, whitespace and layout. Lines, paragraphs, indentation and balanced delimiters provide candidate region boundaries. A document always has a literal representation, even when its structure is unknown or malformed.

The initial pattern language has five primitives.

| Primitive | Meaning |
| --- | --- |
| Literal | Exact text, including whitespace |
| Capture | A named contiguous span of tokens |
| Sequence | An ordered list of parts |
| Constraint | A capture type, equality check, range or simple predicate |
| Reference | An application of an existing macro with explicit arguments |

Useful starter capture types are `token`, `span`, `identifier`, `integer` and `line`. A capture has a raw spelling for reconstruction and can have a typed interpretation for validation or transformation. Types are explicit constraints on matching.

The output template uses literals, bound parameter references and bounded constructors. It can compose acyclic macro references. Start with flat patterns and simple block boundaries, then learn hierarchical compositions once this representation works.

The following data model captures the main relationships.

```text
Document = {id, source, content_hash, original_bytes}
Fragment = {document_id, start_byte, end_byte}
Example = {id, fragment}
Pair = {id, have_fragment, want_fragment, origin, status}

Macro = {id, name, pattern, parameter_types, evidence}
Application = {macro_id, bindings, source_fragment}

Rewrite = {
  id, name, have_pattern, want_template,
  parameter_types, preconditions, evidence, tests
}

Patch = {source_fragment, rewrite_id, bindings, replacement}
```

The sketches in this document describe the logical representation. The exact serialization and authoring syntax can be chosen during implementation. Reuse the idea of readable Markdown files with structured metadata and stable content hashes from [spec.md](spec.md).

## 4. Operations shared by the whole system

```text
match(pattern, text)              -> candidate bindings and source spans
expand(template, bindings)       -> text
fold(library, text)               -> sequence of macro applications and literals
generalize(examples)              -> candidate macros
learn(pairs)                      -> candidate rewrites
search(pattern, corpus)           -> matching fragments
propose(rewrite, fragment)        -> candidate patch and validation results
```

Matching variable-length captures can produce several valid bindings. Preserve the alternatives until a user, a constraint or a deterministic cost policy resolves the ambiguity. A global fold chooses non-overlapping matches and retains all unmatched text as literal residue.

For a fixed library, folding and expansion preserve the original bytes. User-authored rewrites intentionally produce new output. An inverse rewrite is a separate rule with its own applicability conditions and evidence.

Matching and expansion use explicit, deterministic patterns and bounded output constructors. Corpus content is data. Language-specific validators operate through controlled interfaces with explicit inputs. External tools, including LLMs, can propose candidate rules. Accepted definitions remain reproducible through the core engine.

Rule selection operates over a chosen source range. Applying a rewrite substitutes only that range, preserving surrounding content. Each proposal carries the source snapshot it matched so stale patches can be detected. Overlapping rewrites are alternative proposals until the user resolves them. A user can run a selected sequence of rules, preview the combined result and undo the changes.

## 5. How pattern mining works

1. Ingest local text files and user-supplied examples. Keep original content and document boundaries.
2. Find exact repeats through repeated token subsequences. Implement a simple frequent-repeat method or Sequitur first. Each exact rule is a macro with zero parameters.
3. Find similar lines and blocks using token length, shared literal anchors and token shingles.
4. Align candidate examples. Preserve common chunks as literals and abstract differing runs into captures. Permit captures spanning multiple tokens. Use an alignment budget and retain several plausible candidates when useful.
5. Compare each proposed capture across all examples. Where two positions consistently contain the same values, propose one shared capture.
6. Verify that the pattern matches its supporting examples and that expansion reproduces them. Refine or split incompatible clusters.
7. Score and retain worthwhile candidates, record their source instances, and allow users to promote, name, edit or pin them.

Exact repetition provides anchors for fuzzy templates. Anti-unification provides candidate generalizations. The scoring system and examples determine which generalizations are worth retaining. A variable-length sequence can have multiple reasonable generalizations, depending on the alignment and permitted capture language.

### Minimum description length

For a macro library `G` and corpus `D`, estimate the combined description cost.

```text
cost = L(G) + L(D | G)
gain = cost_before - cost_after
```

The model cost includes literal content, definitions, parameter descriptors and references. The corpus cost includes applications, bindings, literal residue, boundaries and the information needed to decode them. Count overlapping occurrences only when their matches can coexist in the chosen cover.

An initial implementation can score candidates using a simple deterministic encoding or a clearly labelled symbol-cost estimate. Keep the same encoding assumptions for all candidates. A full entropy coder can follow once the resulting rules are useful.

For paired learning, the analogous objective is the cost of describing a rewrite plus the cost of encoding the target examples given their source examples. Count any target literal residue that the rule cannot explain. Also measure exact target prediction on held-out pairs. A user-pinned rule can stay in the library based on its practical usefulness.

## 6. How to learn a bridge between `have` and `want`

The crucial operation is **joint anti-unification of paired examples**. Two independently learned macros may also be supplied as the endpoints of a bridge.

1. Group related pairs by structural similarity on both sides. Preserve the pairing throughout generalization.
2. Generalize the source fragments into a `have` pattern and the target fragments into a `want` pattern.
3. Align the observations for each candidate capture across the ordered pairs. A source capture with observed values `[billing, search]` can explain a target capture with the same observed values. This supports reordered, omitted or repeated parameters.
4. Propose a target construction using the captured input values, fixed literals and a small language of deterministic constructors. A user may supply a missing parameter explicitly or specify a parameter mapping.
5. Replay the paired examples, reject candidates that fail their applicable tests, and rank surviving candidates by simplicity, supporting examples, scope and held-out success.
6. Offer the candidate rules with their source evidence and examples of new proposed applications.

If two source columns always have identical observed values, there may be several viable mappings to a target column. Show the alternatives and request a discriminating example, such as a pair in which those source columns differ. The user's choice or additional example can resolve the ambiguity.

### Finding further examples

Paired fragments can come from a few especially useful sources.

- Explicit pairs written or selected by the user.
- Before-and-after revisions or accepted patches, with a common document identity and known edit boundary.
- Parallel implementations sharing a task identifier, such as examples of the same operation in different programming languages.
- Records that render into another representation, with a known record identifier.

Search the corpus for more `have` matches and independently find `want`-like examples. Rank candidate pairs by shared identifiers, metadata, captured values and structural similarity. A pair produced by search is provisional evidence until its correspondence has been established through an existing linkage or user confirmation. The user can also label an example that should be excluded.

This creates a feedback loop. An accepted pair expands the rule's evidence, and a counterexample gives the learner a reason to specialize, constrain or revise it. Keep confirmed pairs, unconfirmed candidates, rejected examples and generated predictions identifiable in the example collection.

## 7. A small transformation language

Direct substitution and rearrangement of captures handle many useful transformations. The core should also support a small number of bounded, pure output constructors. These cover simple cases in which the target is a function of the source, such as translating multiplication into repeated addition.

```text
have            want
3 * 4           3 + 3 + 3 + 3
7 * 2           7 + 7
9 * 1           9
5 * 0           0
```

The paired examples suggest a rule with a computed target.

```text
have: {{value: nonnegative_integer}} * {{count: nonnegative_integer}}
want: repeat_join(value, count, separator=" + ", empty="0")
guard: count <= 32
```

For this example, the domain is elementary arithmetic on nonnegative integer literals. The limit of 32 is an illustrative output budget. The rule has defined behavior at zero and one and can be tested on unseen operands. A symbolic repetition count, arbitrary program expression or language-specific multiplication operator would require an appropriate additional rule and semantics.

Implement `repeat_join` as an explicit, bounded constructor in the first version. A small candidate search can try this constructor when the target consists of repeated captured values with a common separator and a captured integer supplies the count. Retain the constructor only if it explains the paired examples, including boundary cases. The user can also author it directly.

Restrict the early construction language to literal text, captured values, concatenation, macro calls and this simple form of bounded repetition. Introduce more primitives when additional concrete examples justify them. Every target parameter must be bound from the source, computed by an explicit constructor, or provided as a user input before expansion.

## 8. First programming use case - JavaScript iteration rewrites

Learn narrow, recurring transformations such as changing a loop that accumulates projected values into a `map` expression.

```javascript
const prices = [];
for (const product of products) {
  prices.push(getPrice(product));
}
```

```javascript
const prices = products.map(product => getPrice(product));
```

Several such pairs could produce this illustrative rule.

```text
have:
  const {{out}} = [];
  for (const {{item}} of {{items}}) {
    {{out}}.push({{project}}({{item}}));
  }

want:
  const {{out}} = {{items}}.map({{item}} => {{project}}({{item}}));
```

Begin with strict identifier captures, exact layout or explicitly captured whitespace, and a restricted, tested subset of JavaScript. The repeated captures constrain the accumulator and item references.

This transformation has semantic preconditions. For example, the source should be an ordinary dense array with standard iteration and `map` behavior, the accumulator should be fresh, and the projection should be well behaved and independent of the accumulator. A JavaScript adapter can help recognize the structural shape and validators can test the behavior in the supported domain. If applicability conditions remain unresolved, present the result as a candidate patch requiring review.

The same experiment can cover a simple `filter` loop and then `filter(...).map(...)`. Keep each transformation separately testable. The initial goal is learning a correct, useful family of rewrites from diverse examples.

### Extending the pilot to cross-language translation

An aligned collection of Python and JavaScript examples could produce another local transformation family.

```text
Python
prices = [get_price(product) for product in products]

JavaScript
const prices = products.map(product => get_price(product));
```

```text
have: {{out}} = [{{project}}({{item}}) for {{item}} in {{items}}]
want: const {{out}} = {{items}}.map({{item}} => {{project}}({{item}}));
```

The two patterns can be independent macros linked through an explicit parameter mapping. Both views have the same four parameter roles in this example. Establish the correspondence through diverse, task-aligned examples, and scope the mapping to compatible values, function bindings and declaration contexts in the two languages. Names that need translation can be mapped explicitly.

This is a practical early test of idiom-level translation. A transformation library can accumulate more such bridges as new examples become available.

## 9. Rule selection and the user experience

Given a selection in a file, show applicable macros and rewrite rules. Each rule's detail view includes the following information and actions.

- A readable signature and its `have` and `want` patterns.
- Captured values and any parameters the user still needs to supply.
- A concrete preview and a diff against the selected source.
- Supporting and counterexamples, with links to original fragments.
- Rule scope, observed success, applicability checks and validation results.
- Actions to apply the rule, edit the rule, refine it with another example, or save the preview as a new example.

The user can start with a blank rule, select existing examples, specify a desired output or ask the miner for candidates. Every accepted transformation should be inspectable as ordinary patterns and constructors.

Use deterministic identifiers for macro and rewrite definitions. Hash a canonical representation of the pattern, output construction, constraints and referenced definitions. Keep human-readable aliases and evolving example references in library metadata. Record the engine version with each run. Each example should refer to a specific immutable content snapshot plus a byte range, with a human-readable location such as a path, source revision and line range. A rule can cite many example IDs, and an example can support many rules. Preserve a rule's version when recording an application so the result remains reproducible after edits.

The system can export an occurrence table containing the parameters, source reference, macro version and applied rule version. Approved paired examples double as golden tests with an exact expected target. Negative examples record fragments for which a particular rule should decline application, and near-miss examples can record an alternative expected target.

## 10. Other uses supported by the same core

| Use case | Example | Core operation |
| --- | --- | --- |
| Format conversion | INI-style records to prose, or text records to Markdown tables | Paired extraction and expansion |
| Data cleaning | Turn different representations of an account identifier into a standard spelling | Capture and rewrite |
| Code style migration | Replace a recurring outdated API call with its newer equivalent | Paired rewrite |
| Cross-language code examples | Translate an explicitly supported family of Python or JavaScript idioms using shared task IDs | Align and rewrite |
| Template translation | Convert repeated English UI strings to a second language using approved phrase pairs | Capture and instantiate target wording |
| Data extraction | Turn repeating reports, logs or service cards into rows with source references | Match and export bindings |
| Document generation | Produce a release note or report component by filling its learned parameters | Expand |
| Search and auditing | Find occurrences of a deprecated pattern or a malformed variant | Match a library against a corpus |
| Educational rewriting | Demonstrate arithmetic identities or step-by-step symbolic operations within a defined domain | Apply bounded rewrite rules |
| Example-based authoring | Start a new document by reusing patterns seen in similar documents | Select, fill and compose macros |

The first code pilot is valuable because the examples and expected results are directly inspectable. A non-code format conversion using the same engine is an equally important test of the general-purpose design.

## 11. First implementation and acceptance criteria

Start in Python with small local fixtures and a CLI. An interactive pattern browser can follow the same engine API. A database is optional initially. Plain files and a manifest are sufficient to demonstrate rule identity, provenance and reproducibility.

| Milestone | Deliverable | Acceptance criterion |
| --- | --- | --- |
| M0 | Lossless tokenization, patterns, bindings, matcher and expander | Fold and expand reproduce every test document byte-for-byte, including whitespace and unmatched regions |
| M1 | Hand-authored `have` / `want` rules, patch preview, example references | Apply a strict rule to new text, reject nonmatches, and retrieve the supporting original fragments |
| M2 | Paired examples and bridge induction | Learn the shared bindings and target template from several pairs, predict held-out targets, and expose ambiguous mappings |
| M3 | Bounded repetition | Learn or author the multiplication-to-addition rule and pass zero, one, multiple-count and out-of-scope cases |
| M4 | One-sided macro discovery | Mine repeated and fuzzy patterns in a mixed small corpus, preserve all content, and report support and description cost |
| M5 | JavaScript loop migration and a non-code conversion | Use the common engine for both domains, exercise validators and counterexamples, and inspect multiple previously unseen examples. Try a narrow, task-aligned cross-language pair as an additional translation fixture |
| M6 | Rule browser and reusable library | Select a match, inspect its evidence, fill parameters, preview and apply a patch, then save an accepted example with its provenance |

Keep separate training and evaluation pairs, ideally split by source document or task. Treat duplicate copies as the same source when measuring independent support. Test negative examples and ambiguous patterns along with successful matches. Test reproducibility with the same inputs, rule versions and settings. Record the number of suggestions accepted, rejected and requiring review, as well as exact match and exact target reproduction rates. Assess behavioral preservation within the stated domain using applicable semantic constraints or validation tests.

The demonstration is complete when a user can provide a few `have` / `want` pairs, inspect a proposed transformation, find new applicable fragments, preview a correct result on a held-out example and trace the rule back to the evidence that produced it. The same library should also be able to recognize and generate ordinary text macros.

## Related work

- [Sequitur, Nevill-Manning and Witten](https://arxiv.org/abs/cs/9709102) - exact hierarchical structure from sequences.
- [Anti-unification for Unranked Terms and Hedges](https://link.springer.com/article/10.1007/s10817-013-9285-6) - generalizations over variable-length sequence structures.
- [Stitch: Top-Down Synthesis for Library Learning](https://arxiv.org/abs/2211.16605) - compression-driven discovery of reusable abstractions in programs.
- [Refazer: Learning Syntactic Program Transformations from Examples](https://www.microsoft.com/en-us/research/publication/learning-syntactic-program-transformations-from-examples/) - example-driven synthesis and ranking of transformations.
- [Getafix: Learning to Fix Bugs Automatically](https://arxiv.org/abs/1902.06111) - anti-unification and contextual ranking of edits mined from historical fixes.
- [Programming by Examples: Applications, Algorithms, and Ambiguity Resolution](https://www.microsoft.com/en-us/research/publication/programming-examples-applications-algorithms-ambiguity-resolution/) - the broader research program behind example-driven data manipulation and interactive disambiguation.
- [The Minimum Description Length Principle for Pattern Mining: A Survey](https://link.springer.com/article/10.1007/s10618-022-00846-z) - choosing patterns through the cost of encoding a model and its data.
