from ..model import Domain

DOMAIN = Domain("training", "训练应用", ("作业", "阶段", "训练尝试"),
                ("framework", "hccl", "data-read-retry", "hccl-retry"))

CHECKS = (
    (("namespace","run_id","attempt_id"),"sre_training_data_wait_seconds","high","sre_training_tokens_per_second","low","同次训练取数等待升高与吞吐下降同窗，复核工作量和输入路径"),
)
