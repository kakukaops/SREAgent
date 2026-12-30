"""Shared validation rules for tool requests."""
import re

NAMESPACE = "sre-demo"
JOB_NAME = re.compile(r"[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?")
TASK_ID = re.compile(r"[a-f0-9]{32}")


class ToolError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
