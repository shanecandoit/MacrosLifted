# MacroLifting prototype

An interactive Python 3.9+ tool for learning and applying text patterns from examples. The prototype uses the standard library.

Open [guide.html](guide.html) for a hands-on walkthrough, including creating and applying your own rule from scratch.

Run these commands from the project directory in Git Bash.

```bash
python -m macrolift
```

The interactive prompt accepts these commands.

```text
lift> learn examples/arithmetic.json
lift> show multiply-to-addition
lift> find multiply-to-addition examples/inputs/arithmetic.txt
lift> preview multiply-to-addition examples/inputs/arithmetic.txt
lift> apply multiply-to-addition examples/inputs/arithmetic.txt
lift> learn examples/javascript-map.json
lift> preview loop-to-map examples/inputs/loop.js
lift> apply loop-to-map examples/inputs/loop.js
lift> examples loop-to-map 1
lift> learn examples/javascript-filter.json
lift> apply loop-to-filter examples/inputs/filter.js
lift> learn examples/python-to-javascript.json
lift> preview comprehension-to-js-map examples/inputs/list-comprehension.py
```

Learn a reusable macro, discover additional candidates from the corpus, and fold a document.

```text
lift> learn examples/service-macro.json
lift> ingest examples/corpus
lift> mine 10
lift> rules
lift> suggest examples/inputs/service.txt
lift> find service-card
lift> fold examples/inputs/service.txt
```

Use `expand` with the folded JSON path printed by `fold` to recover the original bytes. Use `show` to inspect inferred parameter names and `render` to fill them in.

Additional commands and syntax are available through `help`.

## Create your own rule

From the project directory in Git Bash, create a local working directory.

```bash
mkdir -p work
```

Save the following teaching manifest as `work/issue-label.json`. Each `have` is source text and each `want` is its expected result.

```json
{
  "name": "issue-label",
  "boundary": "lines",
  "pairs": [
    {"have": "Issue: 17 | state: open", "want": "#17 [open]"},
    {"have": "Issue: 34 | state: closed", "want": "#34 [closed]"},
    {"have": "Issue: 52 | state: pending", "want": "#52 [pending]"}
  ]
}
```

Save a separate file named `work/issues.txt` with new records to translate.

```text
Issue: 81 | state: open
Issue: 97 | state: blocked
Note: review the queue
```

Start the REPL with `python -m macrolift` and run these commands inside it.

```text
learn work/issue-label.json
show issue-label
suggest work/issues.txt
find issue-label work/issues.txt
preview issue-label work/issues.txt
apply issue-label work/issues.txt
examples issue-label 1
```

The output contains two rewritten records and the original note. The command prints its path under `outputs/processed/`.

```text
#81 [open]
#97 [blocked]
Note: review the queue
```

To extend the rule, add more varied pairs to the manifest and learn it again. Use the rule name printed by `learn` if a new definition is discovered. To find occurrences across a corpus, use `ingest PATH` with local files or a directory, then `find issue-label` to search the ingested snapshots.

The ignored `work/` directory is a convenient place for your own experiments. Put reusable manifests and referenced fixtures under `examples/` when you want to share them with the project.

## Example manifest formats

Use an `examples` array to learn a macro from unpaired fragments. An example or the `have` or `want` entry of a pair can also be a file reference, with optional byte boundaries. Relative file paths are resolved from the manifest directory.

```json
{"file": "corpus/billing.txt", "start_byte": 0, "end_byte": 16}
```

For paired files, put the references directly in the pair definition. This is useful when you have existing examples of an original document and its desired result.

```json
{
  "name": "my-translation",
  "pairs": [
    {"have": {"file": "before-1.txt"}, "want": {"file": "after-1.txt"}},
    {"have": {"file": "before-2.txt"}, "want": {"file": "after-2.txt"}}
  ]
}
```

Author a rule directly with `define RULE.json`.

```json
{
  "name": "normalize-service",
  "have": "service={{service:identifier}}\nowner={{owner:identifier}}",
  "want": "Service: {{service}}\nOwner: {{owner}}"
}
```

Capture types include `span`, `line`, `expr`, `token`, `identifier`, `integer` and `nonnegative_integer`. An `expr` captures balanced delimiters and quoted strings, including nested calls. A repeated capture must contain the same text. Variable-length captures have a 128-token limit. A target may also use the bounded `repeat_join` constructor, as in the learned arithmetic example. Set `"boundary": "lines"` in a manifest to require matches to span complete lines, or use the default `tokens` for token-aligned fragments. Set `"whitespace": "loose"` to match different spacing, indentation and line endings. Exact whitespace is the default. Set `"output_extension": ".js"` for a rule producing JavaScript files from another format.

## Rewrite a directory

From the REPL, pass a directory to `find`, `preview` or `apply` to process its text files recursively.

```text
lift> find issue-label work
lift> preview issue-label work
lift> apply issue-label work
```

Directory rewrites save processed files and per-file provenance records under the workspace. Files with ambiguous matches or rewrite errors are reported individually and skipped while the other files are processed. Select a single file when supplying a match number. The [guide's directory walkthrough](guide.html#directories) demonstrates learning a code migration with nested expressions.

## Saved artifacts

By default, the REPL saves its state and results under `outputs/`.

| Location | Contents |
| --- | --- |
| `library.json` | Persisted macro and rewrite definitions, evidence references and metadata |
| `corpus.json` | Ingested document identities |
| `sources/` | Content-addressed original text and example snapshots |
| `processed/` | Rewritten files |
| `patches/` | Source spans, parameters, rule definitions and output hashes for each rewrite |
| `folded/` | Literal residue and macro applications, with the original rule definitions embedded |
| `expanded/` | Byte-verified expansions of folded documents |
| `generated/` | Manually instantiated rules |

Source files are read directly from the selected paths. Processed artifacts have separate content-derived filenames.

Run commands non-interactively with `-c`, which can be repeated, or use `--output` to create a separate workspace.

```bash
python -m macrolift -c 'learn examples/arithmetic.json' -c 'apply multiply-to-addition examples/inputs/arithmetic.txt'
```

## Source control

The repository contains the application, tests, documentation and reusable teaching examples. The `.gitignore` excludes local state and generated artifacts.

| Check in | Purpose |
| --- | --- |
| `macrolift/`, `tests/` | Python engine, REPL and regression tests |
| `examples/` | Shareable manifests and their referenced corpus and input fixtures |
| `README.md`, `guide.html` | Usage instructions |
| `core.md`, `spec.md`, `later.md` | Core design and research roadmap |
| `.gitignore`, `.gitattributes` | Repository hygiene and portable fixture line endings |

| Exclude | Purpose |
| --- | --- |
| `outputs/` | Generated rule libraries, snapshots, patches and processed files, including machine-specific paths |
| `work/` | Personal experiments and corpora |
| `__pycache__/`, `*.pyc`, local environments and tool caches | Python and development artifacts |

A fresh checkout can reproduce the included demonstrations from `examples/` using the guide. The `outputs/` directory is created as needed by the REPL. Keep the entire `examples/` tree together since some manifests reference files in its corpus and inputs directories.

## Current scope

The first miner uses exact token repeats, line/block clustering and anchored alignment. Its description-length gain is a deterministic token-cost estimate. Paired induction supports direct capture transfer, bracket-aware alignment and bounded repeated output. The token-aligned matcher supports exact and loose whitespace modes.

For exact multiline patterns, use examples and input files with matching line endings. Loose mode accepts LF and CRLF and adapts literal replacement layout to the input. File-reference examples preserve their original bytes, and the bundled fixtures use LF across platforms.

`find` enumerates applicable matches. When matches overlap, `preview` and `apply` accept a match number to resolve the ambiguity. Code transformations are syntactic proposals. Check language-specific behavior and the documented rule scope before applying them to production code.

See [core.md](core.md) for the design and [later.md](later.md) for the research and implementation extensions.
