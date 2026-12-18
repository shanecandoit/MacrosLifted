# MacroLifting - later work

These extensions build on the matcher, template language, example-driven transformations and provenance model in [core.md](core.md). Many are promising research directions. Each should earn its implementation through a concrete use case or evaluation.

## 1. A richer learned grammar

| Idea | Why it is interesting | When to revisit |
| --- | --- | --- |
| Hierarchical library learning | Compose lines into blocks, blocks into sections, and sections into documents | Flat macro mining reliably identifies useful components |
| Alternative and optional productions | Discover several valid ways to describe the same structure | Multiple observed variants recur frequently |
| Repeated and recursive structures | Describe lists, trees and arbitrarily nested documents | Bounded repetition and acyclic composition are proven useful |
| Model merging | Combine independently observed categories into a compact grammar | There is evidence of fragmentation in the learned libraries |
| Complex inferred types | Learn dates, identifiers, fixed-width fields, enumerations and value dependencies | Primitive capture types become the main limitation |
| Higher-order abstractions | Learn macros that take other macros as parameters | Concrete examples establish a need for this expressive power |

The hierarchical grammar in [spec.md](spec.md) is a plausible longer-term destination. Establish which representations are useful through the initial transformation and corpus-mining experiments.

## 2. More expressive transformations

- Discover transformations with variable numbers of input and output components, such as moving a list of fields into a nested record.
- Learn computed parameters from examples using a bounded program synthesis language. The first version already supports direct substitution and explicit bounded repetition.
- Learn lookup-table mappings for terminology, unit conversion, language-specific identifiers and schema migrations.
- Discover guards and applicability constraints from successful examples and counterexamples. Expose uncertainty and let users test the proposed constraints.
- Learn common sequences of edits, such as an API migration that requires updating an import and then several call sites.
- Search for alternative rewrite paths through a library of previously approved transformations. Measure termination and equivalence for the supported domain.
- Infer context-dependent and semantics-aware transformations using language-specific analysis, such as JavaScript scope, control flow and data flow.
- Discover equivalence classes using e-graphs where the domain supplies a sound equational theory.

There is a natural progression from learning a local edit to learning a family of domain-specific translators. Explore [Refazer](https://arxiv.org/abs/1608.09000), [Getafix](https://arxiv.org/abs/1902.06111) and [Stitch](https://arxiv.org/abs/2211.16605) once the initial experiments reveal where richer synthesis or generalization would help.

### Translation experiments

- Assemble aligned programming examples from collections such as Rosetta Code. Learn correspondence between idioms that share a task and test the resulting transformations on held-out tasks.
- Learn transformations between SQL dialects, configuration languages, document formats or API versions. These offer specific syntactic domains and practical validation methods.
- Explore bilingual templated documents, UI localization strings, product descriptions and standardized correspondence. These provide useful alignment evidence for constrained natural-language translation.
- Investigate richer natural-language translation, contextual word selection and grammatical agreement using hybrid symbolic and statistical approaches. These require stronger semantic models and more evidence than fixed template translation.

Full programming-language translation remains a larger research problem involving type systems, libraries, runtime behavior and whole-program context.

## 3. Better compression and inference

The core's initial MDL estimate is suitable for comparing candidate abstractions. Later work can give compression results independent experimental value.

- Implement a fully specified decoder and actual entropy coding of the library, application choices, slot values and residue.
- Compare serialized corpus size against shared-dictionary and conventional compressors on controlled training and held-out datasets.
- Measure whether better compression produces more useful abstractions for authoring, extraction and translation.
- Evaluate suffix arrays, Re-Pair, Sequitur, anchor indexes, locality-sensitive hashing and bounded multiple-sequence alignment for larger corpora.
- Explore compression-driven search ranking and anomaly detection using description cost relative to a learned grammar.
- Investigate incremental learning, library version migration and deterministic distributed mining when corpus size warrants them.

Synthetic planted grammars provide measurable recovery targets. The rendered-Wikipedia experiment in [spec.md](spec.md) remains a promising real-world benchmark because template instances from the original source can supply gold labels.

## 4. Generation and probabilistic grammars

- Learn distributions over alternatives, parameter values and recurring parameter relationships.
- Sample new forms, logs, test cases, document variants and narrowly defined code fragments from the grammar.
- Add domain validators, rejection sampling and eventually constraint solving for generated content.
- Investigate property-based testing with derivation-aware mutation and shrinking.
- Study a probabilistic decoder that samples from the learned distributions under explicit size and depth limits.
- Learn a generator from the source-side patterns and a translator from aligned examples, then generate corresponding source and target test pairs.

The main open question is how well syntactic structure and explicit constraints predict meaningful new examples. Report validity and diversity for each domain alongside compression.

## 5. Retrieval-augmented generation

The core already supports exact structural search and links from a rule application to its evidence. Build on that foundation.

- Index macro IDs, parameter bindings, structural paths and source locations alongside text embeddings.
- Retrieve templates and instance tables, and measure whether this reduces LLM context tokens while preserving answer quality.
- Let an LLM choose from a retrieved set of macros, provide parameters and request deterministic expansion.
- Use learned transformations as tools in an agent workflow, with previews and domain-specific validation of proposed changes.
- Experiment with grammar-constrained decoding of short derivation descriptions.
- Retrieve analogical examples that share a structure while differing in topic, or share a topic while using alternative structures.
- Use accepted and rejected suggestions as ranking feedback for future retrieval and rule synthesis.

Evaluate these ideas against ordinary text retrieval and ordinary LLM editing. Useful metrics include task success, source attribution, context size in model tokens, validity and human acceptance.

## 6. Richer editors and collaboration

- Interactive visual editing of a library as a graph of compositions and alternative productions.
- Side-by-side example alignment, constraints and candidate parameter mappings for complex transformations.
- Example-based authoring of complete documents from nested macros and data tables.
- Corpus-specific autocomplete and structural completion of partially written documents.
- Versioned shared libraries with names, ownership, approval histories and reproducible expansion caches.

Keep the early rule browser focused on a simple inspect, select, fill, preview, apply and refine workflow.

## 7. Research questions worth keeping

1. How closely does description-length gain correlate with human judgments of abstraction usefulness?
2. How many diverse paired examples are needed to recover a useful transformation and its applicability conditions?
3. Can learned abstractions improve out-of-sample translation by exposing common structure between languages?
4. Can counterexamples and user choices reliably refine incorrect or overly general rules?
5. Does a shared learned library reduce LLM context usage or improve structural generation on real tasks?
6. Can editing on macro applications produce clearer, smaller document diffs than text-oriented editing?

These experiments are valuable even if the strongest claims in the original proposal turn out to be domain-dependent.
