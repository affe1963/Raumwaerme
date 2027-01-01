"""Experimental, pure offset-learning model: no HA wiring, persistence or actuation.

Only independent, paired readings with a known reported operating phase.
The signed correction is external minus TRV; a median is used rather than
assuming a single comparison is a calibration. The estimate is not a
guarantee of actual room temperature or proven valve position.
"""
from collections import deque
from math import isfinite
from statistics import median

MAX_AGE = 20 * 60
MAX_PAIR_GAP = 10 * 60
MIN_INTERVAL = 5 * 60
MIN_SPAN = 60 * 60
MAX_HISTORY = 30 * 86400
# At most a full day of continuous five-minute samples per device/phase
# (often much longer in practice). Only timestamp and signed difference
# are kept, not complete sensor snapshots. Existing one-hour minimum span
# continues to gate provisional proposals, never automatic calibration.
MAX_PAIRS_PER_SERIES = 288
# 16 devices in two reported phases, a generous per-instance hard limit.
MAX_SERIES = 32
MAX_ENTITY_ID_LENGTH = 255
MIN_PAIRS = 12
MAX_OFFSET = 4
MAX_SPREAD = 1


def numeric(value):
    return not isinstance(value, bool) and isinstance(value,(int,float)) and isfinite(value)


class OffsetPreview:
    def __init__(self):
        # The key includes both IDs and an explicitly known reported phase.
        # New instance on reassignment, replacement, relocation or recalibration.
        self.pairs = {}
        self.last = {}

    def _prune(self, now):
        for key, pairs in list(self.pairs.items()):
            # Keep future timestamps if a system clock moves backwards, but
            # never use them as evidence in correction() until time catches up.
            while pairs and now-pairs[0][0] > MAX_HISTORY:
                pairs.popleft()
            if not pairs:
                del self.pairs[key]
                self.last.pop(key, None)

    def add(self, now, external_id, trv_id, external, trv, external_stamp, trv_stamp, phase):
        if not (all(isinstance(eid,str) and 0 < len(eid) <= MAX_ENTITY_ID_LENGTH
                    for eid in (external_id,trv_id))
                and external_id != trv_id and phase in ("idle","heating")):
            return False
        if not all(numeric(v) for v in (now,external,trv,external_stamp,trv_stamp)):
            return False
        if not (-10 <= external <= 55 and -10 <= trv <= 55
                and 0 <= now-external_stamp <= MAX_AGE and 0 <= now-trv_stamp <= MAX_AGE
                and abs(external_stamp-trv_stamp) <= MAX_PAIR_GAP
                and abs(external-trv) <= MAX_OFFSET):
            return False
        self._prune(now)
        key=(external_id,trv_id,phase)
        last=self.last.get(key)
        if last and (now-last[0] < MIN_INTERVAL or external_stamp <= last[1] or trv_stamp <= last[2]):
            return False
        if key not in self.pairs:
            if len(self.pairs) >= MAX_SERIES:
                oldest = min(self.last, key=lambda member: self.last[member][0])
                # Retain more recent evidence if the clock just moved back.
                if now <= self.last[oldest][0]:
                    return False
                del self.pairs[oldest]
                del self.last[oldest]
            self.pairs[key] = deque(maxlen=MAX_PAIRS_PER_SERIES)
        self.last[key]=(now,external_stamp,trv_stamp)
        self.pairs[key].append((now,external-trv))
        return True

    def correction(self, now, external_id, trv_id, phase):
        if not numeric(now):
            return None
        if not (all(isinstance(eid,str) for eid in (external_id,trv_id))
                and phase in ("idle","heating")):
            return None
        self._prune(now)
        values=[p for p in self.pairs.get((external_id,trv_id,phase),())
                if 0 <= now-p[0] <= MAX_HISTORY]
        if len(values) < MIN_PAIRS or values[-1][0]-values[0][0] < MIN_SPAN:
            return None
        diffs=[v for _,v in values]
        if max(diffs)-min(diffs) > MAX_SPREAD:
            return None
        return round(median(diffs),2)
