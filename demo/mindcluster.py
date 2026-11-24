"""Read the MindCluster 26.2 job topology with explicit evidence limitations."""
import json

RESOURCES = {
    "ascendjob": ("ascendjobs.mindxdl.gitee.com", "mindxdl.gitee.com/v1", "AscendJob"),
    "volcanojob": ("jobs.batch.volcano.sh", "batch.volcano.sh/v1alpha1", "Job"),
}


def ranktable_candidates(configmap, pod, job_uid):
    metadata = configmap.get("metadata", {})
    owners = metadata.get("ownerReferences") or []
    if owners and not any(owner.get("uid") == job_uid for owner in owners):
        return []
    host_ip = pod.get("status", {}).get("hostIP")
    if not host_ip:
        return []
    raw = configmap.get("data", {}).get("hccl.json", "")
    try:
        table = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(table, dict) or table.get("status", "completed") != "completed":
        return []
    server_list = table.get("server_list")
    if not isinstance(server_list, list):
        return []
    matches = [
        server for server in server_list
        if isinstance(server, dict) and host_ip in (server.get("host_ip"), server.get("server_id"))
    ]
    if len(matches) != 1:
        return []
    devices = matches[0].get("device")
    if not isinstance(devices, list):
        return []
    return [
        {"device_id": device["device_id"], "device_ip": device.get("device_ip"),
         "hccl_rank": device["rank_id"]}
        for device in devices
        if isinstance(device, dict) and {"device_id", "rank_id"} <= device.keys()
    ]
