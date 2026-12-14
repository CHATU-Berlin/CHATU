"""Check live Rasa services, the CHATU gateway, or a staged model archive."""

import argparse
import asyncio
from collections import Counter, defaultdict
import json
import logging
from pathlib import Path
import random
import sys
from uuid import uuid4

import requests
import yaml
from rasa.shared.nlu.training_data.entities_parser import replace_entities

CHATU = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CHATU))
from chatu_lib.config import Config
from chatu_lib.service_ports import read_service_ports


def plain_examples(examples):
    if isinstance(examples, str):
        examples = (line.strip()[2:] for line in examples.splitlines()
                    if line.strip().startswith("- "))
    else:
        examples = (item["text"] for item in examples if item)
    for example in examples:
        text = replace_entities(example).strip()
        if text and not text.startswith("/"):
            yield text


def load_examples(data):
    examples = defaultdict(set)
    for path in sorted(data.rglob("*")):
        if path.suffix not in (".yml", ".yaml"):
            continue
        document = yaml.load(path.read_text(encoding="utf-8"),
                             Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or {}
        for record in document.get("nlu", []):
            if "intent" in record:
                examples[record["intent"]].update(plain_examples(record.get("examples", "")))
    if not examples:
        raise ValueError(f"No Rasa NLU intents found in {data}")
    return examples


def text_key(text):
    return " ".join(text.casefold().split())


def labels_by_text(examples):
    labels = defaultdict(set)
    for label, texts in examples.items():
        for text in texts:
            labels[text_key(text)].add(label)
    return labels


def sample_cases(corpora, services, bots, intents, samples, seed, *, through_gateway=False, check_routes=True):
    direct = {bot for bot, row in services.items()
              if check_routes and row.get("direct") == "1" and bot != "chatu"}
    gateway_labels = labels_by_text(corpora["chatu"]) if direct else {}
    direct_labels = labels_by_text({
        bot: {text for examples in corpora[bot].values() for text in examples}
        for bot in direct
    })
    for bot in bots:
        examples = corpora[bot]
        labels = labels_by_text(examples)
        for intent, texts in sorted(examples.items()):
            if intents and intent not in intents:
                continue
            if through_gateway and bot == "chatu" and intent in direct:
                continue  # These gateway labels are covered by the specialist's examples.
            candidates = {}
            for text in sorted(texts):
                key = text_key(text)
                if labels[key] == {intent}:
                    candidates.setdefault(key, text)
            if not candidates:
                yield {"kind": "intent", "bot": bot, "expected": intent,
                       "skipped": "No unambiguous text examples"}
                continue
            rng = random.Random(f"{seed}:{bot}:{intent}")
            for text in rng.sample(list(candidates.values()), min(samples, len(candidates))):
                case = {"kind": "intent", "bot": bot, "text": text, "expected": intent}
                if not through_gateway or bot == "chatu":
                    yield case
                if bot not in direct:
                    continue
                key = text_key(text)
                result = case if through_gateway else {**case, "kind": "gateway_nlu", "expected": bot}
                if direct_labels[key] != {bot} or gateway_labels.get(key, {bot}) != {bot}:
                    result["skipped"] = "Example has conflicting gateway labels"
                yield result


def request(client, service, path, *, payload=None, timeout=10):
    url = f"http://127.0.0.1:{service['rasa_port']}/{path}"
    response = client.get(url, timeout=timeout) if payload is None else client.post(
        url, json=payload, timeout=timeout,
    )
    response.raise_for_status()
    return response.json()


def ranked_result(case, prediction):
    intent = prediction["intent"]
    actual, confidence = intent["name"], intent["confidence"]
    if not 0 <= confidence <= 1:
        raise ValueError(f"Invalid prediction: {intent}")
    ranking = {actual: confidence} if actual else {}
    for entry in prediction.get("intent_ranking") or []:
        if entry.get("name"):
            ranking.setdefault(entry["name"], entry.get("confidence"))
    expected = case["expected"]
    return {**case, "actual": actual, "actual_confidence": confidence,
            "expected_confidence": ranking.get(expected), "ranking": list(ranking),
            "expected_rank": list(ranking).index(expected) + 1 if expected in ranking else None,
            "passed": expected == actual}


def gateway_cases():
    return json.loads((CHATU / "tests/gateway_cases.json").read_text(encoding="utf-8"))


async def check_archive(model, cases):
    from rasa.core.agent import Agent
    from rasa.utils.log_utils import configure_structlog

    configure_structlog(logging.WARNING)
    agent = Agent.load(model)
    results = []
    for case in cases:
        if "skipped" in case:
            results.append(case)
            continue
        try:
            result = ranked_result(case, await agent.parse_message(case["text"]))
        except (ValueError, KeyError, TypeError) as error:
            result = {**case, "passed": False, "error": str(error)}
        results.append(result)
    return results


def archive_cases(corpora, services, bot, intents, samples, seed):
    yield from sample_cases(corpora, services, [bot], intents, samples, seed, check_routes=False)
    if bot == "chatu" and not intents:
        for case in gateway_cases():
            target = case["bot"]
            if target == bot or services.get(target, {}).get("direct") == "1":
                yield {**case, "kind": "gateway_nlu", "expected": case["expected"] if target == bot else target}


def check_nlu(client, cases, services):
    available = {}
    for case in cases:
        if "skipped" in case:
            yield case
            continue
        endpoint = "chatu" if case["kind"] == "gateway_nlu" else case["bot"]
        if endpoint not in available:
            try:
                request(client, services[endpoint], "status")
                available[endpoint] = True
            except (requests.RequestException, ValueError) as error:
                available[endpoint] = False
                yield {"kind": "health", "bot": endpoint, "passed": False, "error": str(error)}
        if not available[endpoint]:
            yield {**case, "skipped": f"Unavailable Rasa endpoint for {endpoint}"}
            continue
        try:
            prediction = request(client, services[endpoint], "model/parse", payload={"text": case["text"]})
            yield ranked_result(case, prediction)
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            yield {**case, "passed": False, "error": str(error)}


def check_gateway(client, cases, services):
    for case in cases:
        result = {**case, "kind": "gateway_webhook"}
        if "skipped" in case:
            yield result
            continue
        sender = f"chatu-regression-{uuid4().hex}"
        try:
            replies = request(client, services["chatu"], "webhooks/rest/webhook",
                              payload={"sender": sender, "message": case["text"]}, timeout=120)
            if not isinstance(replies, list):
                raise ValueError("The gateway webhook did not return a list of replies")
            bots = sorted({reply["custom"]["bot"] for reply in replies
                           if isinstance(reply, dict) and isinstance(reply.get("custom"), dict)
                           and isinstance(reply["custom"].get("bot"), str)})
            # A specialist heading alone does not demonstrate delivery. Read the
            # recorded user turn to see which intent the specialist actually used.
            tracker = request(client, services[case["bot"]],
                              f"conversations/{sender}/tracker?include_events=ALL")
            intents = [event["parse_data"]["intent"]["name"] for event in tracker["events"]
                       if event["event"] == "user"]
            actual_intent = intents[-1] if intents else None
            expected_bots = [case["bot"]]
            if case["bot"] != "chatu":
                bots = [bot for bot in bots if bot != "chatu"]
            result.update(actual_bots=bots, actual_intent=actual_intent,
                          passed=bots == expected_bots and actual_intent == case["expected"])
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            result.update(passed=False, error=str(error))
        yield result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=CHATU.parent / ".runtime")
    parser.add_argument("mode", choices=("nlu", "gateway"))
    parser.add_argument("--bot", action="append", help="Repeat to select more than one bot")
    parser.add_argument("--model", type=Path, help="Test a local model archive for one bot in nlu mode")
    parser.add_argument("--intent", action="append", help="Only sample the given NLU intent(s)")
    parser.add_argument("--sampled", action="store_true", help="Send sampled examples through the gateway webhook")
    parser.add_argument("--samples", type=int, default=1, help="Random samples per NLU intent")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, help="Write the full JSON report to this path")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples must be positive")
    if args.mode == "nlu" and args.sampled:
        parser.error("--sampled requires gateway mode")
    if args.model is not None and (args.mode != "nlu" or len(args.bot or []) != 1):
        parser.error("--model requires nlu mode and one --bot")
    if args.mode == "gateway" and args.intent and not args.sampled:
        parser.error("--intent requires nlu or gateway --sampled")

    workspace = args.workspace.resolve()
    try:
        config = Config(workspace / "config.json", workspace / "config_local.json")
        services = read_service_ports(workspace / config.get("ports_file", "ports.csv"))
        direct = [bot for bot, row in services.items() if row.get("direct") == "1"]
        bots = list(dict.fromkeys(args.bot or direct))
        if set(bots) - services.keys():
            raise ValueError("Unknown bot(s): " + ", ".join(sorted(set(bots) - services.keys())))
        if args.model is None and "chatu" not in services:
            raise ValueError("The gateway chatu is missing from the port registry")
        if args.mode == "gateway" and set(bots) - set(direct):
            raise ValueError("Gateway checks require directly routable bots. Use nlu for managed parsers.")
        if args.mode == "nlu" or args.sampled:
            directory = workspace / config.get("bots_dir", "bots")
            needed = set(bots) if args.model else set(bots) | set(direct) | {"chatu"}
            corpora = {bot: load_examples(directory / bot / "data") for bot in sorted(needed)}
            if args.intent:
                missing = set(args.intent) - {intent for bot in bots for intent in corpora[bot]}
                if missing:
                    raise ValueError("Unknown intent(s) for selected bots: " + ", ".join(sorted(missing)))
            if args.model:
                cases = archive_cases(corpora, services, bots[0], args.intent, args.samples, args.seed)
            else:
                cases = sample_cases(corpora, services, bots, args.intent, args.samples, args.seed,
                                     through_gateway=args.sampled)
        else:
            cases = [case for case in gateway_cases() if case["bot"] in bots]
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as error:
        parser.error(str(error))

    if args.model:
        if not args.model.is_file():
            parser.error(f"Model archive does not exist: {args.model}")
        results = asyncio.run(check_archive(args.model, cases))
    else:
        with requests.Session() as client:
            client.trust_env = False
            check = check_gateway if args.mode == "gateway" else check_nlu
            results = list(check(client, cases, services))
    counts = Counter()
    for result in results:
        outcome = "skipped" if "skipped" in result else ("passed" if result["passed"] else "failed")
        counts[result["bot"], result["kind"], outcome] += 1
        if outcome == "failed":
            severity = "WARNING" if result.get("expected_rank") else "CRITICAL"
            detail = {key: value for key, value in result.items() if key != "passed"}
            print(f"{severity} " + json.dumps(detail, ensure_ascii=False))
    for bot, kind in sorted({(bot, kind) for bot, kind, _ in counts}):
        print(f"{bot:12} {kind:17} {counts[bot, kind, 'passed']} passed, "
              f"{counts[bot, kind, 'failed']} failed, {counts[bot, kind, 'skipped']} skipped")
    if args.mode == "nlu" or args.sampled:
        print(f"Seed: {args.seed}")
    if args.output:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        args.output.write_text(json.dumps({"mode": args.mode, "seed": args.seed, "results": results},
                                          ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    passed = sum(count for (_, _, outcome), count in counts.items() if outcome == "passed")
    failed = sum(count for (_, _, outcome), count in counts.items() if outcome == "failed")
    if not passed and not failed:
        print("No checks ran", file=sys.stderr)
    return int(bool(failed) or not passed)


if __name__ == "__main__":
    sys.exit(main())
