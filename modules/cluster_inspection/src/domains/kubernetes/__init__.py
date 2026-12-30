from ..model import Domain, POD

DOMAIN = Domain("kubernetes", "Kubernetes", ("容器", "K8s 节点条件", "Pod 容器", "Pod 就绪", "容器等待"),
                ("kubernetes", "kube-node"), ("kube_node_spec_unschedulable",))

CHECKS = (
    (POD,"kube_pod_container_status_restarts_total","event","BackOff","log","同 Pod 重启与退避事件并存，核对容器和退出码"),
    (POD,"kube_pod_container_status_restarts_total","event","Unhealthy","log","同 Pod 重启与探针异常并存，核对容器和探针配置"),
)
