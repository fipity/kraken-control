"""A pretend /sys/class/hwmon matching this PC, for tests and for trying the app safely."""
import os


def make(root, board=True):
    def dev(n, name, **files):
        d = os.path.join(root, f"hwmon{n}")
        os.makedirs(d, exist_ok=True)
        for k, v in {"name": name, **files}.items():
            with open(os.path.join(d, k), "w") as f:
                f.write(str(v))
        return d
    dev(0, "nvme", temp1_input=35850)
    k = dict(temp1_input=29000, fan1_input=1686, fan2_input=0, pwm1=102, pwm2=51,
             pwm1_enable=0, pwm2_enable=0)
    k.update({f"temp{c}_auto_point{i}_pwm": 0 for c in (1, 2) for i in range(1, 41)})
    dev(1, "kraken2023", **k)
    dev(2, "k10temp", temp1_input=43125, temp3_input=35625)
    dev(4, "spd5118", temp1_input=30750)
    dev(5, "spd5118", temp1_input=29750)
    dev(7, "amdgpu", temp1_input=38000, temp2_input=47000, temp3_input=50000, fan1_input=0,
        pwm1=0, pwm1_enable=2)
    dev(8, "amdgpu", temp1_input=40000)
    if board:
        labels = ["CPU Fan", "Pump Fan"] + [f"System Fan #{i}" for i in range(1, 7)]
        rpm = [1100, 0, 780, 810, 795, 0, 0, 0]
        b = {"fan_control_watchdog": 0, "temp2_input": 34000, "temp2_label": "System"}
        for i in range(8):
            b.update({f"fan{i+1}_input": rpm[i], f"fan{i+1}_label": labels[i],
                      f"pwm{i+1}": 90, f"pwm{i+1}_enable": 2})
        dev(9, "nct6687", **b)
    return root


def get(root, rel):
    with open(os.path.join(root, rel)) as f:
        return int(f.read())


def put(root, rel, value):
    with open(os.path.join(root, rel), "w") as f:
        f.write(str(value))
