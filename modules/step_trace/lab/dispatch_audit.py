"""Read-only MindSpore source checks for the sampled AllGather route.

Checks are textual review anchors. They do not prove runtime ordering, linkage,
build flags, or that a particular image executes any of these paths.
"""
import argparse
import json
from pathlib import Path

FRONT = "ccsrc/pynative/forward/pyboost/"
COMMON = "ccsrc/pynative/utils/pyboost/"
ASCEND = "ops/kernel/ascend/hccl/"
PLUGIN = "ccsrc/plugin/ascend/res_manager/"
CHECKS = {
    "mint": ("python/mindspore/mint/distributed/distributed.py",
             "def all_gather_into_tensor(", "result = dist_comm_all_gather_into_tensor_op(",
             "_deal_dist_comm_outputs(result, async_op)", "return handle"),
    "owner": (FRONT+"comm_handle_py.h", "comm_handle_(std::make_shared<kernel::pyboost::CommHandle>"),
    "promise": (FRONT+"template/pyboost_comm_function.tpl", "comm_handle_py->comm_handle()->CreateEvent()",
                "DispatchOp(", "comm_handle, target, promises]", "op->set_comm_handle(comm_handle)"),
    "core": (FRONT+"template/pyboost_core_body_comm.tpl", "if (IsDispatchEnable())",
             "comm_handle_py->comm_handle()->CreateEvent()", "DispatchOp(", "promises, comm_handle, target]",
             "OpExec(${op_args}, op_run_info, comm_handle, target)"),
    "hooks": (FRONT+"template/comm_function_body.tpl", "op->set_comm_handle(comm_handle)",
              "OpRunner::CallPreHook(", "op->Call(", "OpRunner::CallPostHook("),
    "queue": ("ccsrc/pynative/utils/runtime/op_executor.cc", "backend_stage()->Push(",
              "void OpExecutor::DispatchLaunchTask", "if (need_sync)", "launch_stage()->Push("),
    "producer": (ASCEND+"pyboost/dist_comm_all_gather_into_tensor.cc", "auto run_func = [op,",
                 "HcclAdapter::GetInstance().HcclAllGather(", "CommonCommAscendFunc(", "CommonCommRunTask("),
    "launch": (ASCEND+"pyboost/comm_common.cc", "const auto &comm_handle = op->comm_handle()",
               "launch_func(hccl_comm, comm_stream_ptr)", "[func, comm_handle, comm_stream_id]",
               "func();", "comm_handle->RecordEvent(comm_stream_id)"),
    "wait": (FRONT+"comm_handle_py.cc", "wait_streams_.insert(cur_stream_id)",
             "comm_handle = comm_handle_", "WaitTaskFunc(comm_handle, cur_stream_id)"),
    "consumer": (COMMON+"comm_handle.cc", "void WaitTaskFunc(CommHandlePtr comm_handle, size_t",
                 "DispatchLaunchTask(", "comm_handle->WaitDeviceEvent(cur_stream_id)"),
    "graph_direct": (ASCEND+"hcom_ops_all_gather_into_tensor.cc", "IntoTensorKernel::Launch(",
                     "HcclAdapter::GetInstance().HcclAllGather("),
    "graph_library": (ASCEND+"hcom_all_gather.cc", "HcomAllGatherKernel::Launch(", "comm_lib->AllGather("),
    "library": (PLUGIN+"collective/ascend_collective_comm_lib.cc", "AscendCollectiveCommLib::AllGather(",
                "GetHcomByGroup(group_name)", "HcclAdapter::GetInstance().HcclAllGather("),
    "adapter": (PLUGIN+"hccl_adapter/hccl_adapter.cc", "HcclResult HcclAdapter::HcclAllGather(",
                "IsSimulation()", "MSTX_START(", "launch_hccl_all_gather_(", "MSTX_END("),
    "uneven": (ASCEND+"pyboost/dist_comm_all_gather_into_tensor_uneven.cc",
               "HcclAdapter::GetInstance().HcclAllGatherV("),
    "fused": (ASCEND+"hcom_all_gather_matmul.cc", "HcomAllGatherMatMulKernel::Launch(",
              "all_gather_matmul_func_("),
}


def audit(root):
    report = {}
    for name, (filename, *anchors) in CHECKS.items():
        path = root / filename
        row = report[name] = dict(file=filename, lines=[], status="unavailable")
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        pos = 0
        for anchor in anchors:
            pos = source.find(anchor, pos)
            if pos < 0:
                row.update(status="review_required", missing=anchor)
                break
            row["lines"].append(1 + source.count("\n", 0, pos))
            pos += len(anchor)
        else:
            row["status"] = "anchors_found"
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="MindSpore directory containing ccsrc, ops, python")
    print(json.dumps(audit(parser.parse_args().root), indent=2))
