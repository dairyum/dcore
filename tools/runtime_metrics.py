"""Bounded timing samples for internal command and background job logs."""
from collections import defaultdict, deque
from math import ceil
import logging


def show_http_request(record):
    """Keep unsuccessful HTTPX requests and all warning/error records visible."""
    return not (
        record.levelno == logging.INFO and str(record.msg).startswith("HTTP Request:")
        and isinstance(record.args, tuple) and len(record.args) >= 4
        and isinstance(record.args[3], int) and 200 <= record.args[3] < 300
    )


class RuntimeMetrics:
    def __init__(self):
        self.samples = defaultdict(lambda: deque(maxlen=1024))
        self.counts = defaultdict(lambda: [0, 0])
        self.depths = {}

    def observe(self, name, seconds=None, failed=False):
        counts = self.counts[name]
        counts[0] += 1
        counts[1] += int(failed)
        if seconds is not None:
            self.samples[name].append(seconds * 1000)

    def depth(self, name, value):
        self.depths[name] = value

    def flush(self):
        result = {}
        for name, (count, failures) in sorted(self.counts.items()):
            values = sorted(self.samples.get(name, ()))
            row = {"count": count, "failures": failures}
            if values:
                for percentile in (50, 95):
                    row[f"p{percentile}_ms"] = round(values[ceil(len(values) * percentile / 100) - 1], 1)
            result[name] = row
        self.counts.clear()
        self.samples.clear()
        return {"work": result, "queue_depth": self.depths.copy()}


runtime_metrics = RuntimeMetrics()
