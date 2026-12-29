"""Read the same generated Rasa data as the training and validation commands."""

from functools import lru_cache
import os
from pathlib import Path
import sys
from unittest.mock import patch

# The CLI prepends its checkout to sys.path. Keep runtime prompt imports isolated.
with patch.object(sys, "path", sys.path.copy()):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from check_routing import CHATU, Config, labels_by_text, load_examples, read_service_ports, text_key


@lru_cache(maxsize=1)
def training_data():
    workspace = Path(os.environ.get("CHATU_TEST_WORKSPACE", CHATU.parent / ".runtime")).resolve()
    config = Config(workspace / "config.json", workspace / "config_local.json")
    services = read_service_ports(workspace / config.get("ports_file", "ports.csv"))
    direct = [bot for bot, row in services.items() if row["direct"] == "1"]
    directory = workspace / config.get("bots_dir", "bots")
    corpora = {bot: load_examples(directory / bot / "data") for bot in direct}
    return services, corpora


def intent_samples(bot):
    _, corpora = training_data()
    examples = corpora[bot]
    labels = labels_by_text(examples)
    for intent, texts in sorted(examples.items()):
        for text in sorted(texts, key=lambda value: (len(value), value)):
            if labels[text_key(text)] == {intent}:
                yield intent, text
                break


def conversation_sample(bot):
    """Choose a natural, unambiguous sentence suitable for lexical retrieval."""
    _, corpora = training_data()
    examples = corpora[bot]
    labels = labels_by_text(examples)
    candidates = ((label, text) for label, texts in examples.items() for text in texts
                  if 4 <= len(text.split()) <= 12 and len(text) <= 100
                  and all(char.isalpha() or char in " ?.,!-" for char in text)
                  and labels[text_key(text)] == {label})
    sample = max(candidates, key=lambda pair: (len(set(pair[1].split())), pair[1], pair[0]), default=None)
    if sample is None:
        raise AssertionError(f"No unambiguous training sentence suitable for memory retrieval in {bot}")
    return sample
