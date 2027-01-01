# CEH-5W1H annotation skill

CEH stands for Clustered Event Hypergraph. The skill groups related events, links 5W1H roles to spans in the source text, and records relations between events. An independent reviewer checks the annotations before release.

## Installation

Copy the entire [ceh-5w1h](ceh-5w1h/) directory into your agent's skills directory. Keep the directory name and its contents together so that [SKILL.md](ceh-5w1h/SKILL.md) can resolve the references and scripts. Semantic annotation and review require model access.

## Annotation workflow

1. Read the [annotation instructions](ceh-5w1h/SKILL.md) and [output schema](ceh-5w1h/references/schema.md). For corpora with existing labels, use the [mapping guide](ceh-5w1h/references/dataset-annotation-mapping.md).
2. Follow the [extraction protocol](ceh-5w1h/references/extractor-protocol.md) to identify the main and supporting events and assign evidence to each role.
3. Use the [review protocol](ceh-5w1h/references/critic-protocol.md) and [validation scripts](ceh-5w1h/scripts/) to check the records. The [state machine](ceh-5w1h/references/state-machine.md) specifies where to resume when a correction is needed.

The [worked examples](ceh-5w1h/examples/) include a case where one event explains another. The [benchmark](../datasets/) contains the released annotations. See [code](../code/) for the extraction model.

## Local tests

From `skill/`, run the following command with Python 3.11 or later. The tests use local fixtures and require no model credentials.

```shell
python -m unittest discover -s ceh-5w1h/tests -q
```

The skill is distributed under the [MIT License](LICENSE).
