# ANCHOR extraction code

Run these commands from `code/`. The pipeline reads the [benchmark](../datasets/) directly. For the annotation workflow, see the [CEH-5W1H skill](../skill/).

## Installation

Use Python 3.10 or later. Install the dependencies and download the spaCy models for the languages you plan to process.

```shell
python -m pip install -r requirements.txt
python -m spacy download zh_core_web_sm
python -m spacy download en_core_web_sm
python -m spacy download es_core_news_sm
```

## Usage

Set the Chat Completions-compatible endpoint, model name, and checkpoint paths in [config/anchor.json](config/anchor.json). If the endpoint requires an API key, set `ANCHOR_API_KEY`. Inference requires matching weights for the discriminator and the 4W boundary heads. You can train them or supply existing checkpoints. The default checkpoint paths are `code/checkpoints/discriminator/` and `code/checkpoints/four_w/` relative to the repository root. [Training scripts](training/)

```shell
python -m ceh.runner --input examples/documents.jsonl --tag example
python -m ceh.runner --corpus CEC,DEIE --limit 1 --tag sample
python -m ceh.runner --corpus all --tag all-corpora
```

For custom input, provide a JSONL file with one document per line. Each document needs `doc_id`, `text`, and `lang` (`zh`, `en`, or `es`). The `--limit` option sets the maximum number of documents read per corpus. Results are written to `outputs/raw/<tag>/` under the repository root. Use `--resume` to continue a run with the same input and configuration.

## Corpus access

By default the reader loads the [manifest](../datasets/manifest.json) from `../datasets/`. To use another copy of the benchmark, set `ANCHOR_RELEASE_DIR` to the directory containing its manifest and compressed corpus files. The command line also accepts `--release-dir`.

## Training inputs

The [training pool](training/pool.json) lists the 722 documents used for training and calibration. To rebuild the training records from the benchmark, run the following command.

```shell
python training/prepare.py --data-only
```

The default training workspace is `runs/training/` at the repository root. Set `ANCHOR_TRAIN_DIR` to choose another directory.
