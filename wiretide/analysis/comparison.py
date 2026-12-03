"""Match run outcomes by frame identity and report changed deadline slack."""
def compare_frames(base, candidate):
    old = {row['id']: row for row in base['frames']}
    new = {row['id']: row for row in candidate['frames']}
    rows = []
    for identity in sorted(old.keys() | new.keys(), key=lambda name: (name.split(':')[0], int(name.split(':')[1]))):
        before, after = old.get(identity), new.get(identity)
        a = before['slack'] if before else None
        b = after['slack'] if after else None
        delta = b - a if a is not None and b is not None else None
        rows.append({'frame': identity, 'base': before, 'candidate': after, 'slack_delta': delta,
                     'changed': before != after})
    return {'rows': rows, 'changed': sum(row['changed'] for row in rows)}
