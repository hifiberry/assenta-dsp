"""Predefined routings. Outputs are grouped in stereo pairs: band k of a
crossover goes to outputs 2k (from L = input 0) and 2k+1 (from R = input 1).
Outputs a routing does not use are silent, except in "swap", "mono" and
"default", which leave the other outputs on their own inputs."""


def _identity(n):
    return [[float(o == i) for i in range(n)] for o in range(n)]


def _bands(k):
    def make(n):
        m = [[0.0] * n for _ in range(n)]
        for b in range(k):
            m[2 * b][0] = 1.0
            m[2 * b + 1][1] = 1.0
        return m
    return make


def _two_one(n):
    m = [[0.0] * n for _ in range(n)]
    m[0][0] = m[1][1] = m[2][0] = m[2][1] = 1.0
    return m


def _swap(n):
    m = _identity(n)
    m[0], m[1] = m[1], m[0]
    return m


def _mono(n):
    m = _identity(n)
    m[0] = [1.0, 1.0] + [0.0] * (n - 2)
    m[1] = list(m[0])
    return m


# name: (channels needed, description, builder)
ROUTINGS = {
    "default": (1, "each input to its own output", _identity),
    "swap": (2, "L and R swapped (outputs 0 and 1)", _swap),
    "mono": (2, "outputs 0 and 1 both get L+R", _mono),
    "2.1": (3, "0: L, 1: R, 2: L+R (sub); others silent", _two_one),
    "stereo-2way": (4, "0/1: L/R band 1, 2/3: L/R band 2; others silent", _bands(2)),
    "stereo-3way": (6, "0/1, 2/3, 4/5: L/R bands 1-3; others silent", _bands(3)),
    "stereo-4way": (8, "0/1, 2/3, 4/5, 6/7: L/R bands 1-4", _bands(4)),
}


def available(n):
    return [name for name, (need, _, _) in ROUTINGS.items() if n >= need]


def describe(name):
    return ROUTINGS[name][1]


def build(name, n):
    """The [out][in] 0/1 matrix of a predefined routing for n channels."""
    if name not in ROUTINGS:
        raise ValueError("unknown routing %r (one of %s)" % (name, ", ".join(ROUTINGS)))
    need, _, make = ROUTINGS[name]
    if n < need:
        raise ValueError("routing %s needs %d channels; this board has %d" % (name, need, n))
    return make(n)
