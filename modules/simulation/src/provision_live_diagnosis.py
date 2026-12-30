"""Install the dedicated live diagnosis rule in a local Nightingale demo database."""
import argparse
import json
import os
import sqlite3
from pathlib import Path
from time import time
from urllib.parse import urlsplit

from modules.simulation.src.live_diagnosis import ALERT_DURATION_METRIC, ALERT_METRIC, TARGET

NAME = "SREAgent A3 实时故障诊断"
RULE_NAME = "训练作业连续变慢（模拟）"
PREVIOUS_RULE_NAME = "A3 训练 Step 耗时异常（模拟）"
RULE_NOTE = "训练作业连续 3 个 Step 变慢，确认步耗时超过 120 ms。该告警表示作业性能异常，具体原因由诊断报告给出。"


def provision(db, group, source, endpoint, token):
    url = urlsplit(endpoint)
    if (url.scheme != "http" or (url.hostname not in {"127.0.0.1", "localhost"} and url.netloc != "tools:8086")
            or url.path != "/tools/submit_nightingale_fault_alert" or url.query or url.fragment
            or url.username or not token):
        raise ValueError("configure the authenticated local Nightingale callback")
    if not db.execute("SELECT id FROM busi_group WHERE id = ?", (group,)).fetchone():
        raise ValueError("Nightingale business group does not exist")
    if not db.execute("SELECT id FROM datasource WHERE identifier = ? AND plugin_type = 'prometheus'",
                      (source,)).fetchone():
        raise ValueError("Nightingale replay datasource does not exist")
    now = int(time())

    def save(table, fields, *, group_id=None):
        clause, key = "name = ?", (NAME,)
        if group_id is not None:
            clause += " AND group_id = ?"
            key += (group_id,)
        rows = db.execute(f"SELECT id FROM {table} WHERE {clause}", key).fetchall()
        if len(rows) > 1:
            raise ValueError(f"duplicate local replay record in {table}")
        if table == "alert_rule":
            legacy = db.execute("SELECT id FROM alert_rule WHERE name IN (?, ?) AND group_id = ?",
                                (RULE_NAME, PREVIOUS_RULE_NAME, group_id)).fetchall()
            rows += legacy
            if len(rows) > 1:
                raise ValueError("duplicate local replay alert rules")
        fields = dict(fields, name=RULE_NAME if table == "alert_rule" else NAME,
                      update_at=now, update_by="sre-a3-live")
        if rows:
            db.execute(f"UPDATE {table} SET " + ",".join(f"{key} = ?" for key in fields) + " WHERE id = ?",
                       (*fields.values(), rows[0][0]))
            return rows[0][0]
        fields.update(create_at=now, create_by="sre-a3-live")
        return db.execute(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",
                          tuple(fields.values())).lastrowid

    with db:
        db.execute("BEGIN IMMEDIATE")
        request = {"url": endpoint, "method": "POST", "timeout": 5000, "concurrency": 1,
                   "retry_times": 3, "retry_interval": 500,
                   "headers": {"Content-Type": "application/json", "Authorization": "Bearer " + token},
                   "request": {"body": "{{ jsonMarshal $event }}"}}
        channel = save("notify_channel", {"ident": "callback", "request_type": "http", "enable": 1,
                                          "request_config": json.dumps({"http_request_config": request})})
        notify = save("notify_rule", {"enable": 1, "user_group_ids": "[]", "pipeline_configs": "[]",
                                     "notify_configs": json.dumps([{
                                         "channel_id": channel, "template_id": 0, "severities": [2],
                                         "type": "custom", "params": {},
                                     }])})
        scope = 'cluster_id="synthetic-a3",run_id="a3-live",source="synthetic"'
        expr = (f'(1000 * {ALERT_DURATION_METRIC}{{{scope}}} > 120) and on(cluster_id,namespace,run_id,attempt_id) '
                f'({ALERT_METRIC}{{{scope}}} == {TARGET})')
        config = {"queries": [{"prom_ql": expr, "severity": 2, "var_enabled": False,
                               "recover_config": {"judge_type": 0, "recover_exp": ""}}], "inhibit": False}
        rule = save("alert_rule", {
            "group_id": group, "cate": "prometheus", "prod": "metric", "cluster": "",
            "severity": 2, "disabled": 0, "prom_for_duration": 0,
            "prom_ql": "", "prom_eval_interval": 5, "cron_pattern": "@every 5s",
            "rule_config": json.dumps(config), "notify_recovered": 1, "notify_max_number": 1,
            "note": RULE_NOTE,
            "annotations": json.dumps({"sre_step_id": str(TARGET), "summary": "训练作业已连续变慢，确认步耗时超过 120 ms",
                                       "description": RULE_NOTE, "sre_diagnostic_workflow": "training-slow-step",
                                       "sre_trigger_unit": "ms"}, ensure_ascii=False),
            "extra_config": "", "notify_version": 1, "notify_rule_ids": json.dumps([notify]),
            "datasource_queries": json.dumps([{"match_type": 0, "op": "in", "values": [source]}]),
        }, group_id=group)
    return {"rule_id": rule, "notification_rule_id": notify, "channel_id": channel}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--group", type=int, default=1)
    parser.add_argument("--source", default="sre-topology-replay")
    parser.add_argument("--callback", default="http://127.0.0.1:8086/tools/submit_nightingale_fault_alert")
    args = parser.parse_args()
    with sqlite3.connect(args.database, timeout=15) as db:
        print(json.dumps(provision(db, args.group, args.source, args.callback, os.getenv("SRE_TOOLS_TOKEN"))))


if __name__ == "__main__":
    main()
