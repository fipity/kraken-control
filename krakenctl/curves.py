"""Pure fan-curve maths. No hardware access here."""


def interpolate(points, temp):
    """Duty (0-100) for `temp` on a list of [temp, duty] points sorted by temp."""
    if temp <= points[0][0]:
        return float(points[0][1])
    for (t0, d0), (t1, d1) in zip(points, points[1:]):
        if temp <= t1:
            return d0 + (d1 - d0) * (temp - t0) / (t1 - t0)
    return float(points[-1][1])


class Smoother:
    """Exponential average so short CPU spikes do not make fans surge."""

    def __init__(self, tau=5.0):
        self.tau, self.value = tau, None

    def update(self, sample, dt):
        if sample is None:
            self.value = None
        elif self.value is None:
            self.value = float(sample)
        else:
            self.value += (sample - self.value) * min(1.0, dt / self.tau)
        return self.value


def slew(current, target, dt, up=10.0, down=3.0):
    """Limit how quickly duty changes (percent per second)."""
    if current is None:
        return target
    if target > current:
        return min(target, current + up * dt)
    return max(target, current - down * dt)


class Emergency:
    """Latches when things get too hot; releases only once properly cooler."""

    CPU_ON, CPU_OFF, COOLANT_ON, COOLANT_OFF = 95, 85, 55, 48

    def __init__(self, hold=5):
        self.hold, self.count, self.active = hold, 0, False

    def update(self, cpu, coolant):
        hot = (cpu is not None and cpu >= self.CPU_ON) or (
            coolant is not None and coolant >= self.COOLANT_ON)
        cool = (cpu is None or cpu < self.CPU_OFF) and (
            coolant is None or coolant < self.COOLANT_OFF)
        self.count = self.count + 1 if hot else 0
        if self.count >= self.hold:
            self.active = True
        elif self.active and cool:
            self.active = False
        return self.active
