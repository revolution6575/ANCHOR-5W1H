# ANCHOR-5W1H

ANCHOR is a cluster-grounded framework for extracting 5W1H records from Chinese, English, and Spanish documents. It pairs a prompted large language model (LLM) with a small language model (SLM) built on mmBERT. Given a document, ANCHOR identifies a cluster of related events, marks the main event, and links each role to a span in the source text. An event in the cluster can supply the reason for another event or describe how it was carried out. Character offsets use an exclusive end index, so `text[start:end]` recovers the source span.

## Repository

| Component | Contents |
| --- | --- |
| [Code](code/) | Extraction pipeline, model configuration, training scripts, and example inputs |
| [Datasets](datasets/) | Ten corpora across three languages and seven domains, with 26,110 documents and 82,286 annotated events |
| [Annotation skill](skill/) | CEH-5W1H instructions, annotation and review protocols, validation scripts, and worked examples |

## Method

1. The LLM proposes up to five candidate events with their triggers and relations. For each grounded candidate, the LLM jointly drafts who, when, where, and what in one response using the trigger and the source text. The prompt includes guidance on what to retain in the action or state description. ANCHOR ranks the candidates by trigger position, predicate status, 4W coverage, and incoming event relations. It keeps up to three events and marks the highest-ranked one as the main event.
2. The SLM encodes the document once with mmBERT, using 512-token windows with a 128-token overlap. For each selected event and each of the four roles, start and end boundary heads propose evidence spans. ANCHOR merges these with spans from the syntactic parse and any draft answer found in the text.
3. The LLM refines all four roles together for each event. It sees the full document, the triggers of all selected events, and the target event’s candidate spans. For each role, it can choose a candidate, quote another source span, or leave the role empty.
4. The SLM reuses the document encoding to score evidence for why and how. Each role has its own boundary and role-scoring heads conditioned on the target trigger and the refined 4W. Each role can take one span above its own threshold or remain empty. A span can fill only one of these two roles for the same event.

## Getting started

To run ANCHOR, start in the repository root and switch to the code directory.

```shell
cd code
python -m pip install -r requirements.txt
```

Install the spaCy models for your input languages and configure the LLM endpoint and trained checkpoints before inference. [Setup and usage](code/README.md)

To read the benchmark without loading a model, run the following example from `code/`. The corpus reader locates the top-level `datasets/` directory automatically.

```python
from bench.release import records

article = next(records("DEIE"))
print(article["Id"], article["Text"])
```

For annotation, copy the [ceh-5w1h](skill/ceh-5w1h/) directory into a compatible agent's skills directory. The [skill guide](skill/README.md) describes how to annotate a document, review the resulting event clusters, and validate the output.
