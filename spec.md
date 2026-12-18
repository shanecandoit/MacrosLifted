
# Lift v0.2: a grammar library mined from arbitrary text

Status: draft, 2026-12-17. Supersedes the AST-centric v0.1 (`macro-lifting-spec.md`); v0.1's storage format, hashing and expansion cache still apply (§9).

Goal: build a **macro tool** that mines a **library** (a probabilistic grammar of templates with typed slots and alternatives) from a mixed corpus (code, Wikipedia, legal and other templated text), then uses that library to **compress, expand, match, generate and retrieve**, all deterministically.

---

## 0. TL;DR

- **Arbitrary text, no required parser.** The input is character-class tokens + layout tokens + a "soft tree" built from brackets, indentation and blank lines. Real parsers (tree-sitter, wikitext) are optional *hints*, never dependencies.
- **Three mining moves stacked:**
  1. Exact repeats (suffix array, Re-Pair).
  2. Fuzzy templates (Drain/LSH clustering + multiple alignment = sequence [[Anti-unification]]).
  3. Grammar induction (slots whose values are themselves templates become nonterminals with alternatives).
- **Objective:** a two-part [[Minimum description length]] code in real bits, measured by actually entropy-coding the derivations.
- **The compressor is also the generator.** Decoding random bits through the same entropy coder samples from the library, so the fuzzer comes for free.
- **Best evaluation trick:** Wikipedia *already uses macros* (`{{Infobox …}}`, `{{cite web …}}`). Mine rendered Wikipedia text and score how well the lifter rediscovers the templates its editors wrote.
- **Mostly integrate rather than invent.** Every stage has an existing tool or a well-documented algorithm (§12).

---

## 1. Corpus

| Corpus | Why | Template density | Notes |
|---|---|---|---|
| **Synthetic planted grammars** | Ground truth for unit tests: generate from a known PCFG, check recovery | Controlled | Build first; it's the cheapest honest test |
| **Simple English Wikipedia, rendered** | Small, real, and its template calls are ground truth | High (infoboxes, citations, navboxes) | Pair rendered HTML/text with the source wikitext |
| **English Wikipedia** | Scale test | High | Same pairing, larger |
| **Code** (a few large repos in 2–3 languages, then a The Stack v2 slice) | Boilerplate-heavy; tree-sitter available as an optional oracle | High | Rosetta Code adds cross-language parallel tasks for later translation work |
| **Templated legal/business text** (SEC EDGAR filings, the CUAD contract set) | "Forms" in the wild | High | Good demo material |
| **Project Gutenberg prose** | Negative control | Low | The lifter should find little here; if it finds a lot, it's overfitting |

**The Wikipedia pairing in detail.** Raw wikitext contains the template *calls*. Rendered HTML (Wikimedia publishes Parsoid HTML dumps) or plaintext contains the *expansions*. Feed the lifter only the expansions, and use the calls (parsed with mwparserfromhell) as gold labels. Note that many cleaned "Wikipedia text" datasets strip infoboxes and citations entirely, which removes exactly the signal you want.

---

## 2. Data model

~~~
Token    := u32 id into an interned table: char-class runs (letters | digits | space | single punct)
            + layout tokens: NL, BLANK, INDENT(n), DEDENT
SoftTree := nested spans from brackets ()[]{}<> and quotes, indent blocks, blank-line paragraphs, lines

Rule (nonterminal) N := alternatives [ (Template, weight) ]
Template := body: [ Text(tokens) | Hole(n) | Ref(N) ], slots: [SlotType]
SlotType := Enum{values, weights}
          | Int{lo, hi, dist} | Pattern{regex, generator}   -- e.g. \d{4}-\d{2}-\d{2}
          | Fixed{width, inner}                             -- fixed-width fields (forms, COBOL PIC, ASCII screens)
          | Ref(N)                                          -- the value is a sub-derivation
          | Free{char model}                                -- residue text
          | Computed{expr over other slots}                 -- v2: Starlark, pure, fueled

Derivation := (rule, alt index, [slot value]) tree
Doc        := (lib_id, root derivation)          -- "a reference into the corpus grammar + parameters"
~~~

The derivation has two kinds of parameters, as discussed:
- **Structural**: `alt index` per nonterminal, a switch-case over alternatives.
- **Last-mile**: slot values (text, numbers, enums).

Identity follows v0.1: templates are hashed with slots numbered by first occurrence and aliases excluded; rules are hashed over their sorted alternative hashes; `lib_id` is a Merkle root. Weights are stored *beside* the hash, not in it, so re-estimating probabilities doesn't change identity.

---

## 3. Mining pipeline

### 3.1 Normalize and tokenize
- NFC, LF line endings, tabs kept as tokens. Document boundaries become sentinel tokens.
- Char-class tokenization, then interning. **Exactness:** the token stream must reproduce the bytes exactly (round-trip invariant I1).
- Build the soft tree. Unbalanced brackets are allowed; the tree is a hint, not a guarantee.

### 3.2 Exact repeats
- **Suffix array + LCP** over the concatenated token stream → maximal repeats with `count ≥ k` and `len ≥ m`.
- **Well-formedness filter:** a repeat must align with soft-tree boundaries (a whole line, whole bracket span, or whole block), or stay within one line. This single filter removes most junk like `) {\n  x =`.
- **Re-Pair** (or Sequitur, for streaming) over the filtered stream gives a hierarchy of exact rules. Keep these rules for compression; they also seed §3.3.

### 3.3 Fuzzy templates: the core
1. **Line level:** Drain-style clustering (a fixed-depth prefix tree keyed on token count and leading tokens) → line templates with `<*>` slots. This is exactly what log parsers do, and it works on any line-oriented text.
2. **Block level:** MinHash over token shingles + LSH banding → candidate clusters of paragraphs, code blocks and infobox-like regions.
3. **Within a cluster:** progressive **multiple sequence alignment** (pairwise Needleman–Wunsch/edit-distance alignment, merged guide-tree style):
   - A column that never varies → `Text`.
   - A column that varies → `Hole`.
   - Columns that vary together with identical values per instance → **one shared slot** (the nonlinear `i` case).
   - Gap columns → optional pieces, encoded as `Enum{present, absent}` alternatives.
4. Clusters too diverse to align (cost above a threshold) are split, not forced.

Sequence alignment is anti-unification for sequences: the least general template that covers all members.

### 3.4 Hierarchy: "docs contain docs"
- Replace template instances by `App(tid)` tokens and rerun §3.2–3.3 on the rewritten stream → templates of templates.
- **Slot values are themselves a sub-corpus.** Collect all values of slot `j` of template `t` and lift them recursively. If they're mostly instances of other templates, the slot becomes `Ref(N)`.

### 3.5 Grammar induction: alternatives
- A slot that becomes `Ref(N)` already defines a nonterminal: its alternatives are the templates seen in that slot.
- **Merge** nonterminals whose alternative sets or contexts overlap strongly (Bayesian model merging, Stolcke & Omohundro 1994). Accept a merge only if total bits drop (§4).
- Result: a PCFG whose terminals are typed slots. Weights = smoothed counts.

### 3.6 Slot typing
For each slot, profile its observed values (FlashProfile-style pattern profiling, Padhye et al. 2018) and choose the type that codes the values in the fewest bits:
- Few distinct values → `Enum`
- Numeric → `Int` (range + distribution)
- Consistent shape → `Pattern` (regex + generator)
- Constant width → `Fixed`
- Otherwise → `Free` with a character-class unigram/bigram model

Store 3–5 example values per slot (they help naming and humans).

### 3.7 Selection
- Candidates come from §3.2–3.5. Greedy by bit gain with a priority queue; recompute only the affected candidates after each acceptance.
- **Tie-break: gain desc, then tid asc** (determinism).
- Stop when gain < τ bits. Then a pruning pass removes rules whose removal *lowers* the total (late rules can make early ones redundant).

### 3.8 Naming (non-deterministic, outside the hash)
Aliases come from slot example values, soft-tree context (a heading line above, a code keyword) or an LLM. Names are metadata only.

---

## 4. The objective, in real bits

~~~
Total = L(G) + Σ_doc L(doc | G)

L(G)       = Σ_templates [ Σ text tokens · log2 |V|  +  slot type params ]
           + Σ_rules [ log2(#alts) overhead + weights ]
L(doc | G) = Σ_choices −log2 p(alt)  +  Σ_slots −log2 p(value | SlotType)
~~~

- **Approximate during the search** (count-based estimates per candidate).
- **Measure exactly at checkpoints:** serialize each derivation as a choice sequence and code it with a range/ANS coder (constriction), with probabilities from the grammar. The output size is the real `L(doc | G)`. No hand-waving about compression ratios.
- **Report against baselines:**
  - zstd -19
  - zstd with a trained dictionary (`zstd --train`)
  - xz
  - RLZ (relative Lempel–Ziv against a reference sample; the "shared dictionary + deltas" baseline)

  Expect to *lose* to neural/context-mixing compressors on bits. That's not the competition. The claim is **interpretable, addressable structure at a ratio competitive with dictionary zstd**.

---

## 5. Matcher: covering new docs with a fixed library

1. **Anchors:** build an Aho–Corasick automaton over every template's fixed `Text` runs and scan the doc → anchor hits.
2. **Chain:** dynamic programming over compatible anchor chains (seed-and-extend, as in sequence alignment) to instantiate templates, with slot values filling the gaps between anchors and typed-checked against their `SlotType`.
3. **Cover:** a DP over the soft tree picks the minimum-bit cover. Uncovered spans become `Free` residue.
4. **Optional exact parse:** export the library as a CFG and run an Earley parser (e.g. Lark) for small docs or verification.

Deterministic: fixed scan order and fixed tie-breaks.

Library migration (`lib₁ → lib₂`) = `match(lib₂, expand(lib₁, doc))`.

---

## 6. Generation and fuzzing

### 6.1 Total decoder = valid by construction
- A derivation is serialized as a **choice sequence** (preorder: alt indices, then slot draws).
- Decoding any bit string through the range coder with the grammar's probabilities yields a valid derivation. Random bits → **samples in proportion to the corpus**.
- Hypothesis is built on the same design (a choice sequence + shrinking), as is Zest (parametric generators: bit mutations become structural mutations). Shrinking is free: shorter or simpler choice sequences give simpler docs.

### 6.2 What a grammar can't guarantee, and the fixes, ranked
Syntax is guaranteed; meaning isn't. Examples: a worksheet answer must be an integer, "see §4.2" must point at an existing section, a NetHack map must be connected, an infobox's `born` must come before `died`.
1. **Computed slots, generated backwards.** Draw the answer, derive the question. Pure Starlark with step-limit fuel, referenced by hash.
2. **Generate-then-check** with domain validators and rejection. Fine while the acceptance rate stays above roughly 1%.
3. **A constraint solver (SMT)** for slot values, only where (1) and (2) fail.

### 6.3 Validity oracle
A generated doc is valid if `match` recovers the same derivation **and** every domain validator passes (tree-sitter parses the code, the wikitext renders, the arithmetic checks out).

---

## 7. RAG integration

- **Chunks are derivation subtrees**, not fixed windows. Each chunk is indexed by template id, rule path, slot values, and a text embedding of its expansion.
- **Two retrieval spaces:**
  - Structural: cosine over bag-of-template vectors (TF-IDF) → "same form, different values".
  - Semantic: text embeddings → "same topic".

  Fuse the rankings.
- **Context packing:** send the template once, then instances as argument tuples. Expand only what the model needs verbatim.
- **Structured output:** export the library (or the relevant subgrammar) as a Lark-style CFG and constrain decoding with llguidance or XGrammar. The model then emits a **derivation**: alternatives plus slot values. Expansion is deterministic, so the output is always well-formed.
- **Large docs by reference:** a doc travels as `(lib_id, derivation diff against a base doc)`, the grammar-level analogue of shared-dictionary transport.

---

## 8. Determinism and purity

Same rules as v0.1, restated:
- **Expansion is pure:** first-order bodies, an acyclic library, counted budgets (bytes and nodes, never wall time), canonical encoding.
- **Mining is deterministic given `(corpus manifest hash, params, lifter version)`:** sorted inputs, total tie-breaks, fixed-order reductions, seeded LSH and MinHash (seeds go in the params).
- **The only non-determinism is names,** and those are metadata.
- **Path dependence:** within an epoch the library is append-only; a new epoch relifts from scratch, with migration via §5.

---

## 9. Storage and runtime (unchanged from v0.1)

- Templates, rules and docs are markdown with YAML front matter; content-addressed paths; a library manifest with a Merkle root.
- An expansion cache keyed by `H(engine_ver ‖ tid ‖ arg hashes)`, write-once, safe under parallel workers.
- Past ~10⁵ entries, store cache and indexes in DuckDB, with md as the export view.
- New front-matter fields: `alts` + `weights` on rules; `slot.type` with its parameters; `examples`.

---

## 10. Invariants and evaluation

| # | Check | Pass criterion |
|---|---|---|
| I1 | Round trip `expand(lift(d)) == d` | 100%, every doc |
| I2 | Same inputs → same `lib_id` | Bit-identical across machines |
| I3 | Measured bits ≤ estimated bits + ε | Catches estimator bugs |
| E1 | **Planted-grammar recovery** | Template F1 and slot-boundary F1 against the generating PCFG, at several noise levels |
| E2 | **Wikipedia template rediscovery** | For each gold `{{template}}` instance: is it covered by one lifted template, and do the slots align with its parameters? Report recall per template family (infobox, cite, navbox) and precision of lifted templates against gold |
| E3 | Compression vs baselines | Bits/char vs zstd-dict, xz, RLZ, per corpus |
| E4 | Generation validity | % of random choice sequences passing the oracle (§6.3) per domain |
| E5 | Negative control | Gutenberg gain ≪ Wikipedia/code gain |
| E6 | Human usefulness | Label the top 50 templates per corpus: real idiom / trivial / junk |

E2 is the headline experiment: "an unsupervised lifter recovers X% of Wikipedia's hand-written template system from rendered text alone." I'm not aware of that measurement having been published in this form (worth a literature check before claiming it), and it doubles as a credible paper or blog result.

---

## 11. Milestones (at 10–20 h/week, rough)

| M | Scope | Effort | Exit test |
|---|---|---|---|
| M0 | Planted-grammar generator + tokenizer + round-trip harness | 1–2 wks | I1 green |
| M1 | Suffix array repeats + well-formedness filter + Re-Pair | 2–3 wks | Beats plain zstd on code with a dictionary; E1 for exact templates |
| M2 | Drain lines + LSH blocks + MSA templates + slot typing | 3–5 wks | E1 for fuzzy templates; E6 on one code corpus |
| M3 | Hierarchy, `Ref(N)` alternatives, MDL in real bits (constriction) | 3–4 wks | E3 tables; I3 |
| M4 | Wikipedia pairing + E2 | 2–3 wks | A recall number per template family. **Kill or rethink** if infobox recall stays low after tuning |
| M5 | Matcher, total-decoder generation, validators | 3–4 wks | E4 |
| M6 | RAG: subtree chunks, Lark export, constrained decoding demo | 2–4 wks | Demo: the LLM emits derivations that always expand cleanly |

---

## 12. Tools and algorithms to use, by stage

| Stage | Use | Notes |
|---|---|---|
| Tokenize / hints | Hand-rolled char-class lexer; tree-sitter (code hints); mwparserfromhell (wikitext gold labels) | Hints only |
| Exact repeats | libsais or divsufsort (suffix arrays), Kasai LCP; Re-Pair / BigRePair; Sequitur | Re-Pair ≈ BPE on a token stream; Sequitur for online mode |
| Line templates | **Drain3** (Python) or logdrain (Rust) | Drain3 supports a training phase followed by inference-only matching, and saved state |
| Block clustering | MinHash + LSH (datasketch in Python, or ~200 lines of Rust) | Seed everything |
| Alignment | edlib / parasail (pairwise), progressive MSA on top | MSA = sequence anti-unification |
| Tree abstraction | **Stitch** (Rust + Python bindings) on the soft tree serialized as s-expressions | Fast top-down library learning with arity and iteration caps; good for block-level structure in code |
| Equivalence-aware abstraction | babble on egg (e-graphs) | v3, only for domains with known rewrite rules |
| Grammar induction | Bayesian model merging (reimplement); ADIOS as reading | No maintained library worth depending on |
| Slot typing | FlashProfile algorithm (reimplement; the PROSE SDK is Microsoft's) | Pattern profiling over value sets |
| Entropy coding | **constriction** (Rust + Python; range coding and ANS) | Gives real bits, and decoding random bits = sampling |
| Matching | aho-corasick (anchors); Lark Earley parser (verification) | |
| Constrained decoding | **llguidance** (Lark-like CFG format) or XGrammar | Export the library as a CFG |
| Fuzzing references | Hypothesis (choice sequences), JQF/Zest (parametric generators), Nautilus and Grammarinator (grammar fuzzers) | Mostly design references; the generator is the decoder (§6.1) |
| Computed slots | Starlark (starlark-go or starlark-rust) with step limits | Pure and hermetic |
| Storage / stats | BLAKE3, DuckDB, markdown files | As in v0.1 |
| Baselines | zstd (+ `--train`), xz, RLZ | |

Language choice: prototype in Python (Drain3, datasketch, Stitch bindings, constriction and mwparserfromhell are all available), then port the hot path (tokenizer, suffix array, matcher, expander) to Rust. constriction and Stitch are Rust-native, so the port is incremental.

---

## 13. Risks, ranked

1. **Junk-template flood without syntax.** The well-formedness filter + bit-level MDL + τ are the defenses. E6 detects failure early.
2. **Alignment cost on big clusters.** MSA is expensive. Cap cluster size, sample members, and align the rest against the consensus.
3. **Grammar induction is brittle.** Merge criteria overfit or underfit. E1 with planted grammars is the guardrail: never tune on real data alone.
4. **Semantic validity in generation** needs per-domain validators and computed slots; that's per-domain work, not free.
5. **Rendered-Wikipedia noise.** Template expansions interleave with editor text, nested templates and parser functions (`{{#if:}}`), so gold alignment is messy. Start with infobox and cite families only.
6. **Scope creep.** 2D layouts (ASCII art, COBOL screens, NetHack) are out of v0.2 except `Fixed` width fields. Add them once E2 works.

---

## 14. References

- Nevill-Manning & Witten (1997), Sequitur. Larsson & Moffat (2000), Re-Pair. Gagie et al. (2019), BigRePair.
- Kuruppu, Puglisi & Zobel (2010), Relative Lempel–Ziv.
- He et al. (2017), Drain: online log parsing with a fixed-depth tree.
- Broder (1997) MinHash; Indyk & Motwani (1998) LSH.
- Plotkin (1970); Reynolds (1970), anti-unification.
- Stolcke & Omohundro (1994), Bayesian model merging. Solan et al. (2005), ADIOS.
- Padhye et al. (2018), FlashProfile. Padhye et al. (2019), Zest/JQF semantic fuzzing.
- Bowers et al. (POPL 2023), Stitch. Cao et al. (POPL 2023), babble. Ellis et al. (PLDI 2021), DreamCoder.
- Bamler et al., constriction. Dong et al. (2024), XGrammar. guidance-ai, llguidance.
- RFC 9842 (2025), Compression Dictionary Transport (shared-dictionary HTTP).
