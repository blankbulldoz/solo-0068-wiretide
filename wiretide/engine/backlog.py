"""Capacity covers waiting bytes only; append and begin account symmetrically."""
from collections import deque


class Backlog:
    def __init__(self, capacity):
        self.capacity = capacity
        self.used = 0
        self.items = deque()

    def offer(self, frame, hop):
        size = frame.stream.octets
        if self.used + size > self.capacity:
            return False
        self.items.append((frame, hop))
        self.used += size
        return True

    def head(self):
        return self.items[0] if self.items else None

    def begin(self):
        frame, hop = self.items.popleft()
        self.used -= frame.stream.octets
        return frame, hop
