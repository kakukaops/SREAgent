from ..model import Domain

# Missing samples in every other domain are counted as collection gaps, never a second metric.
DOMAIN = Domain("collection", "采集质量", ("采集目标",))
