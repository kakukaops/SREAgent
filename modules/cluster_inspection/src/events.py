"""Incident-local observations. Shared attachment alone does not prove a network fault."""
from collections import defaultdict
from datetime import datetime, timezone
from itertools import pairwise

from modules.observability.src.npu_metric_catalog import BY_KEY
from modules.topology.src.fabric_links import active_links, bind_chain
from . import batch, rules, log_evidence

NETWORK_SIGNALS = {rules.NETWORK, *(BY_KEY[k].official for k in (
    "roce_rx_error_total", "roce_tx_error_total", "roce_fcs_total"))}
MAX_MARKS = 64


def bindings(plan, devices):
    """Validate an optional, operator-supplied revision of direct RoCE attachments."""
    if "network_inventory" not in plan:
        return {}
    inv = plan["network_inventory"]
    if (not isinstance(inv, dict) or set(inv)-{"expected_electrical","rail_pairs"} != {"source", "cluster_id", "revision", "bindings"}
            or any(inv[k] != plan[k] for k in ("source", "cluster_id"))
            or not isinstance(inv["revision"], str) or not batch.ID.fullmatch(inv["revision"])
            or not isinstance(inv["bindings"], list)):
        raise ValueError("invalid network snapshot")
    electrical = inv.get("expected_electrical", {})
    if not isinstance(electrical, dict):
        raise ValueError("invalid electrical reference")
    for switch, entries in electrical.items():
        if not isinstance(entries, dict):
            raise ValueError("invalid electrical reference")
        for port, spec in entries.items():
            labels = dict(cluster_id=plan["cluster_id"], switch_uid=switch, port=port)
            if (tuple(sorted(labels.items())) not in devices or not isinstance(spec, dict)
                    or set(spec) != {"width","speed"} or type(spec["width"]) is not int
                    or not 0 < spec["width"] <= 1024 or type(spec["speed"]) not in (float,int)
                    or not 0 < spec["speed"] < 2**53):
                raise ValueError("invalid or unregistered electrical profile")
    ports, result, switch_names, uplinks = set(), {}, {}, {}
    for asset in inv["bindings"]:
        fields = ("node_uid", "exporter_vdie_id", "physical_npu", "switch", "switch_uid", "port")
        if not isinstance(asset, dict) or any(not isinstance(asset.get(k), str)
                                              or not batch.ID.fullmatch(asset[k]) for k in fields):
            raise ValueError("invalid network binding")
        die = asset["node_uid"], asset["exporter_vdie_id"]
        port = asset["switch_uid"], asset["port"]
        labels = dict(cluster_id=plan["cluster_id"], node_uid=die[0], vdie_id=die[1])
        if tuple(sorted(labels.items())) not in devices or die in result or port in ports:
            raise ValueError("unregistered or ambiguous network binding")
        links = asset.get("physical_links")
        if not isinstance(links, list) or len(links) != 1 or not isinstance(links[0], dict):
            raise ValueError("expected one direct access link")
        link = links[0]
        if (link.get("segment") != "roce_access" or not isinstance(link.get("source_ref"), str)
                or not link["source_ref"].strip() or len(link["source_ref"].encode()) > 256
                or not isinstance(link.get("link_id"), str) or len(link["link_id"].encode()) > 512
                or not link.get("valid_from") or not isinstance(link.get("right"), dict)
                or (link["right"].get("device_uid"), link["right"].get("port")) != port):
            raise ValueError("invalid direct RoCE endpoint")
        try:
            bind_chain(asset, links, plan["source"])
            active_links(links, datetime.fromtimestamp(plan["start_ms"]/1000, timezone.utc))
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ValueError("invalid topology evidence") from exc
        uplink = (die[0], asset["physical_npu"], link["left"]["port"])
        if uplinks.setdefault(uplink, port) != port:
            raise ValueError("one physical port cannot have two peers in the same revision")
        if switch_names.setdefault(asset["switch_uid"], asset["switch"]) != asset["switch"]:
            raise ValueError("ambiguous switch identity")
        ports.add(port)
        result[die] = link
    pairs = inv.get("rail_pairs", [])
    if not isinstance(pairs, list):
        raise ValueError("invalid rail mappings")
    for pair in pairs:
        if not isinstance(pair,list) or len(pair)!=4 or any(
                not isinstance(entry,list) or len(entry)!=2 or not all(isinstance(v,str) for v in entry)
                or tuple(entry) not in result for entry in pair):
            raise ValueError("unregistered rail endpoint")
        a,b,c,d = map(tuple,pair)
        if (len({a,b,c,d})!=4 or a[0]==c[0] or any(
                x[0]!=y[0] or result[x]["left"]["device"]!=result[y]["left"]["device"]
                for x,y in ((a,b),(c,d)))):
            raise ValueError("invalid backup or peer")
    return result


def marks(name, points, rule):
    """Keep exact observation points or positive (start,end] increments, never a whole-window delta."""
    if rule["status"] == "signal" and name in rules.HEALTH:
        return [(r["timestamp_ms"], None, 0) for r in points if r["value"] == 0]
    if rule["status"] == "signal" or (name == rules.SWITCH_COUNTER and rule["status"] == "observed"):
        return [(b["timestamp_ms"], a["timestamp_ms"], b["value"]-a["value"])
                for a, b in pairwise(points) if b["value"] > a["value"]]
    return []


def collect(raw, reports):
    """Called before valid samples leave the batch. Suppressed marks are counted."""
    records = []
    omitted = 0
    for name, rows in raw.items():
        if name not in rules.HEALTH | rules.ERRORS | {rules.SWITCH_COUNTER}:
            continue
        by_id = defaultdict(list)
        for row in rows:
            by_id[tuple(sorted(row["labels"].items()))].append(row)
        for resource in reports[name]["resources"]:
            rule = resource.get("rule")
            if not rule:
                continue
            labels = resource["labels"]
            found = marks(name, by_id[tuple(sorted(labels.items()))], rule)
            omitted += max(0, len(found)-MAX_MARKS)
            for end, start, value in found[-MAX_MARKS:]:
                records.append(dict(metric=name, labels=labels, timestamp_ms=end, interval_start_ms=start,
                                    value=value, query_status=reports[name]["query_status"]))
    return records, omitted


def valid(link, *times):
    return all(active_links([link], datetime.fromtimestamp(t/1000, timezone.utc))
               for t in times if t is not None)


class EventIndex:
    def __init__(self, plan, links):
        self.links = links
        self.revision = plan.get("network_inventory", {}).get("revision")
        self.bounded_gap = plan.get("max_gap_ms") is not None
        self.nodes = defaultdict(list)
        self.ports = {}
        self.codes = defaultdict(list)
        self.omitted_codes = 0
        self.logs = log_evidence.LogEvidence(plan)
        self.omitted = 0

    def add_logs(self, ref, logs):
        self.logs.add(ref, logs)

    def add_codes(self, ref, entry):
        self.omitted_codes += entry.get("omitted_codes", 0)
        for row in entry.get("code_samples", ()):
            labels = row["labels"]
            key = labels["node_uid"], labels["vdie_id"], row["timestamp_ms"], row["code"]
            self.codes[key].append(dict(ref=ref, metric=entry["metric"], query_status=entry["query_status"]))

    def add(self, ref, observations):
        records, omitted = observations
        self.omitted += omitted
        for record in records:
            labels = record["labels"]
            t = record["timestamp_ms"]
            if record["metric"] == rules.SWITCH_COUNTER:
                self.ports[labels["switch_uid"], labels["port"], t] = dict(record, ref=ref)
            else:
                self.nodes[labels["node_uid"], t].append(dict(record, ref=ref))

    def finish(self, summary, emit, allocation=None):
        self.logs.finish(summary, emit)
        attached = defaultdict(list)
        event_refs, unresolved, multi, multi_cards = {}, 0, 0, 0
        for index, ((uid, t), rows) in enumerate(sorted(self.nodes.items()), 1):
            ref = f"event-{index:06d}"
            event_refs[uid, t] = ref
            rows.sort(key=lambda r: (r["labels"]["vdie_id"], r["metric"]))
            dies = {r["labels"]["vdie_id"] for r in rows}
            multi += len(dies) > 1
            cards = set()
            for position, row in enumerate(rows):
                die = row["labels"]["vdie_id"]
                link = self.links.get((uid, die))
                start = row["interval_start_ms"]
                if allocation:
                    row["allocation"] = allocation.record(ref, position, row)
                if link and valid(link, start, t):
                    row["physical_npu"] = link["left"]["device"]
                    cards.add(row["physical_npu"])
                if row["metric"] not in NETWORK_SIGNALS:
                    continue
                if "physical_npu" not in row:
                    unresolved += 1
                    continue
                switch, port = link["right"]["device_uid"], link["right"]["port"]
                item = dict(node_uid=uid, vdie_id=die, event_ref=ref, port=port, metric=row["metric"],
                            link_id=link["link_id"], source_ref=link["source_ref"])
                discard = self.ports.get((switch, port, t))
                if (discard and self.bounded_gap and row["query_status"] == discard["query_status"] == "complete"
                        and valid(link, discard["interval_start_ms"])
                        and (start is None or start == discard["interval_start_ms"])):
                    item.update(port_ref=discard["ref"], discard_delta=discard["value"],
                                start_ms=discard["interval_start_ms"])
                attached[switch, t].append(item)
            multi_cards += len(cards) > 1
            if emit:
                emit(dict(kind="node_event", ref=ref, node_uid=uid, timestamp_ms=t,
                          die_count=len(dies), mapped_card_count=len(cards), evidence=rows,
                          log_lookup=self.logs.lookup("node_uid", uid, t, cards, self.revision, ref, emit)))

        if self.codes:
            summary["code_observations"] = dict(count=len(self.codes), omitted=self.omitted_codes,
                                                example_ref="code-000001")
            for index, ((uid, die, stamp, code), evidence) in enumerate(sorted(self.codes.items()), 1):
                if emit:
                    emit(dict(kind="code_event", ref=f"code-{index:06d}", node_uid=uid, vdie_id=die,
                              timestamp_ms=stamp, code=code, code_family="npu_exporter.error_code",
                              same_time_event=event_refs.get((uid, stamp)),
                              evidence=sorted(evidence, key=lambda row: row["metric"])))

        domains = set()
        common, confirmed = 0, 0
        examples = []
        for (switch, t), members in sorted(attached.items()):
            nodes = {r["node_uid"] for r in members}
            if len(nodes) < 2:
                continue
            # Counters from different sampling intervals must not be treated as simultaneous.
            aligned = defaultdict(set)
            for row in members:
                if "start_ms" in row:
                    aligned[row["start_ms"]].add(row["node_uid"])
            support = {start for start, ids in aligned.items() if len(ids) >= 2}
            for row in members:
                row["supports_domain"] = row.get("start_ms") in support
            supporting = {row["node_uid"] for row in members if row["supports_domain"]}
            if supporting:
                domains.add(switch)
                confirmed += 1
            else:
                common += 1
            record = dict(ref=f"domain-{common+confirmed:06d}", switch_uid=switch, timestamp_ms=t,
                          status="shared_evidence" if supporting else "common_attachment",
                          node_count=len(nodes), supporting_nodes=len(supporting), revision=self.revision)
            if emit:
                ports = {item["port"] for item in members}
                lookup = self.logs.lookup("switch_uid", switch, t, ports, self.revision, record["ref"], emit)
                emit(dict(kind="domain_event", evidence=members, log_lookup=lookup, **record))
            examples.append(record)
        summary.update(node_events=len(self.nodes), multi_die_events=multi, multi_card_events=multi_cards, omitted_marks=self.omitted,
                       shared_switches=len(domains), shared_events=confirmed, attachment_only_events=common,
                       unmapped_network_marks=unresolved)
        if examples:
            summary["domain_example"] = min(examples, key=lambda r: (r["status"] != "shared_evidence", r["ref"]))
        return event_refs
