"""Per-stream finite sliding receive window over modular sequence numbers.

The sink accepts unseen frames whose wire number lies inside the current
window, including out-of-order arrivals, and rejects duplicates and late copies
that have already slid out of the window. Numbers cycle by the configured
modulus. When two copies of the same release reach the sink in the same time
batch, the primary label (``a``) wins deterministically.

The wire only carries modular numbers, so the receiver reconstructs each
arrival's absolute ordinal as its forward position from the window base and
remembers each wire number's most recent binding. A binding that advanced the
contiguous delivery prefix when it was accepted is "in line"; a binding that
filled an earlier gap is not. From that history three outcomes follow: an open
binding inside the window is a duplicate; an in-line number returning exactly
one modulus later with no gap is the ordinary rollover; and a number whose
earlier binding is behind the base out of line, or more than one modulus back,
is a delayed old copy. With a guard gap (window < modulus) that last case always
reconstructs beyond the window and is rejected; with a window spanning the full
modulus it re-enters the window and cannot be distinguished from a fresh
release, so it is accepted with an explicit ambiguity warning.
"""

# Ordering ranks so two copies arriving in one time batch pick a stable winner.
LABEL_RANK = {'a': 0, 'b': 1}


def forward_distance(number, base_number, modulus):
    """Forward modular distance from the window base, in [0, modulus)."""
    return (number - base_number) % modulus


class Receiver:
    def __init__(self, stream):
        self.stream = stream
        protection = stream.protection
        self.modulus = protection.sequence_modulus
        self.window_size = protection.receive_window
        # Absolute ordinal of the first not-yet-contiguously-delivered frame.
        self.base_ordinal = 0
        # Absolute ordinals accepted inside the window but not yet contiguous.
        self.pending = set()
        # Wire number -> (absolute ordinal, advanced contiguous prefix when bound).
        self.bindings = {}
        self.warnings = []

    @property
    def base_number(self):
        return self.base_ordinal % self.modulus

    def _warn(self, code, message, **fields):
        warning = {'stream': self.stream.id, 'code': code, 'message': message, **fields}
        self.warnings.append(warning)
        return warning

    def decide_batch(self, arrivals, stamp):
        """Process every sink arrival at one time stamp with stable tie-breaks."""
        details = []
        claimed = set()
        for copy in sorted(arrivals, key=lambda item: (forward_distance(
                item.sequence_number, self.base_number, self.modulus), LABEL_RANK[item.label])):
            details.append(self.admit(copy, stamp, claimed))
        return details

    def admit(self, copy, stamp, same_batch=None):
        """Return a journal-ready decision detail for one sink copy."""
        same_batch = set() if same_batch is None else same_batch
        modulus, window = self.modulus, self.window_size
        number = copy.sequence_number
        distance = forward_distance(number, self.base_number, modulus)
        prior = self.bindings.get(number)
        # An open binding, or the immediately preceding contiguous delivery,
        # identifies another copy of a release the receiver just handled.
        open_duplicate = prior is not None and (
            prior[0] >= self.base_ordinal
            or (prior[1] and prior[0] == self.base_ordinal - 1 and not self.pending))
        ordinal = prior[0] if open_duplicate else self.base_ordinal + distance
        # Ordinary rollover: an in-line binding returns one modulus later, the
        # contiguous prefix reaches it, and no gap is open.
        rollover = (prior is not None and not open_duplicate and not self.pending
                    and prior[1] and ordinal - prior[0] == modulus and distance == 0)
        ambiguous = False
        if distance >= window and not open_duplicate:
            accepted, reason = False, ('duplicate-or-late' if prior is not None
                                       else 'ahead-of-window')
        elif open_duplicate or number in same_batch:
            accepted, reason = False, 'duplicate'
        elif rollover:
            accepted, reason = True, 'accepted'
        elif prior is not None and prior[0] < self.base_ordinal:
            # A delayed copy reusing a number from an earlier cycle that is not
            # the contiguous rollover. A guard-gap window rejects it; a
            # full-modulus window cannot resolve the identity.
            accepted = window == modulus
            reason = 'accepted' if accepted else 'duplicate-or-late'
            ambiguous = accepted
        else:
            accepted, reason = True, 'accepted'
        detail = {'at': stamp, 'copy': copy.id, 'frame': copy.frame_id, 'label': copy.label,
                  'sequence': number, 'window_base': self.base_number,
                  'window_end': (self.base_ordinal + window - 1) % modulus, 'modulus': modulus,
                  'accepted': accepted, 'reason': reason, 'ambiguous': ambiguous}
        if ambiguous:
            detail['warning'] = self._warn(
                'sequence-reuse-ambiguity',
                f'{self.stream.id} 在 {stamp} µs 再次收到窗内序号 {number}，其第 '
                f'{prior[0] + 1} 次释放已在更早的复用周期交付，而接收窗长度 {window} 等于模数 {modulus}：'
                '无法排除旧副本跨过一个序号复用周期，无法区分晚到旧副本与新释放，接收语义存在歧义',
                frame=copy.frame_id, sequence=number, at=stamp,
                prior_ordinal=prior[0], inferred_ordinal=ordinal)
        if accepted:
            same_batch.add(number)
            in_line = not self.pending and ordinal == self.base_ordinal
            self.pending.add(ordinal)
            self.bindings[number] = (ordinal, in_line)
            self._advance()
        return detail

    def _advance(self):
        while self.base_ordinal in self.pending:
            self.pending.discard(self.base_ordinal)
            self.base_ordinal += 1
        self.pending = {ordinal for ordinal in self.pending
                        if ordinal - self.base_ordinal < self.window_size}

    def describe(self):
        return {'stream': self.stream.id, 'modulus': self.modulus,
                'window_size': self.window_size, 'window_base': self.base_number,
                'window_end': (self.base_ordinal + self.window_size - 1) % self.modulus,
                'seen': sorted(ordinal % self.modulus for ordinal in self.pending),
                'warnings': list(self.warnings),
                'reuse_safe': self.window_size < self.modulus}
