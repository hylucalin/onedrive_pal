"""Detect source residency transitions across the entire observed OneDrive tree."""
import collections


def same_version(left, right):
    return left[0] == right[0] and left[2][3] == right[2][3]


def visible(record):
    return len(record) > 7 and record[7] == 'visible'


def transitions(previous, current, at):
    folders = {}
    recent = []
    for path, record in current.items():
        old = previous.get(path)
        if old is None or not same_version(old, record) or visible(old):
            continue
        became_visible = visible(record)
        partial = max(0, min(record[0], record[3]) - min(old[0], old[3])) if not became_visible else 0
        if not became_visible and not partial:
            continue
        folder = path.rpartition('/')[0]
        group = folders.setdefault(folder, dict(files=0, bytes=0, from_cache_bytes=0, partial_allocation_bytes=0))
        if became_visible:
            group['files'] += 1
            group['bytes'] += record[0]
            group['from_cache_bytes'] += min(record[0], old[6])
        else:
            group['partial_allocation_bytes'] += partial
        recent.append(dict(path=path, bytes=record[0] if became_visible else partial,
                           kind='materialised' if became_visible else 'source_allocation_growth',
                           from_cache=bool(old[6]), at=at))
    return dict(at=at, folders=folders, recent=recent[-100:])


class MaterialisationTracker:
    def __init__(self):
        self.samples = collections.deque()
        self.started_at = None

    def update(self, previous, current, at, groups, errors):
        if self.started_at is None:
            self.started_at = at
        if previous is not None:
            self.samples.append(transitions(previous, current, at))
        while self.samples and self.samples[0]['at'] < at - 120:
            self.samples.popleft()
        totals = {}
        for sample in self.samples:
            for path, delta in sample['folders'].items():
                row = totals.setdefault(path, dict(path=path, files=0, bytes=0, from_cache_bytes=0,
                                                  partial_allocation_bytes=0, last_change_at=sample['at']))
                for key in ('files', 'bytes', 'from_cache_bytes', 'partial_allocation_bytes'):
                    row[key] += delta[key]
                row['last_change_at'] = sample['at']
        for row in totals.values():
            row.update(total_bytes=0, visible_bytes=0, cache_only_bytes=0)
        # Each file belongs to exactly one immediate parent, avoiding overlap.
        for path, record in current.items():
            row = totals.get(path.rpartition('/')[0])
            if row is not None:
                row['total_bytes'] += record[0]
                row['visible_bytes'] += record[0] if visible(record) else 0
                row['cache_only_bytes'] += record[6]
        for row in totals.values():
            row['progress_percent'] = 100 * row['visible_bytes'] / row['total_bytes'] if row['total_bytes'] else 100
        root = groups['']
        recent = [item for sample in reversed(self.samples) for item in reversed(sample['recent'])][:100]
        return dict(sampled_at=at, observing_since=self.started_at, window_seconds=120,
                    total_bytes=root['total_bytes'], visible_bytes=root['visible_available_bytes'],
                    cache_only_bytes=root['cache_bytes'],
                    progress_percent=100*root['visible_available_bytes']/root['total_bytes'] if root['total_bytes'] else 0,
                    files=sum(row['files'] for row in totals.values()),
                    bytes=sum(row['bytes'] for row in totals.values()),
                    partial_allocation_bytes=sum(row['partial_allocation_bytes'] for row in totals.values()),
                    folders=sorted(totals.values(), key=lambda row:(-row['last_change_at'],-row['bytes'])),
                    recent=recent, incomplete=bool(errors), baseline=previous is None)
