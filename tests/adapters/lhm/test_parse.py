"""parse_tree (adapters/lhm/parse.py): LibreHardwareMonitor's data.json, in the 0.9.x layout and the old one, to a
SensorSnapshot of fans and temperatures with the CPU and GPU temperature roles."""

import json
import math
from pathlib import Path

import pytest

from system_monitor.adapters.lhm import parse_tree
from system_monitor.adapters.lhm.parse import _number
from system_monitor.domain.samples import CPU_TEMPERATURE, FAN, GPU_TEMPERATURE, TEMPERATURE, SensorInfo

FIXTURES = Path(__file__).parent / "fixtures"
CHIP, CPU, GPU = "Nuvoton NCT6798D", "Intel Core i9-14900KF", "NVIDIA GeForce RTX 4090"
NVME, HDD = "Micron_3500_MTFDKBA2T0TGD", "WDC WD101EFBX"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# (name, kind, hardware, role, value) in the tree's order: fans and temperatures only, no voltages, loads, clocks,
# powers, data or fan controls (a control is a fan's duty in %, not its speed).
EXPECTED = [
    ("Motherboard", TEMPERATURE, CHIP, "", 33.0),
    ("CPU", TEMPERATURE, CHIP, "", 44.0),  # the Super I/O's CPU socket sensor: not the CPU's own
    ("Auxiliary", TEMPERATURE, CHIP, "", None),  # NaN: an unconnected input
    ("Fan #1", FAN, CHIP, "", 1180.0),
    ("Fan #2", FAN, CHIP, "", 845.0),
    ("Fan #7", FAN, CHIP, "", 0.0),
    ("P-Core #1", TEMPERATURE, CPU, "", 41.0),
    ("CPU Package", TEMPERATURE, CPU, CPU_TEMPERATURE, 45.0),
    ("Core Max", TEMPERATURE, CPU, "", 48.0),
    ("Core Average", TEMPERATURE, CPU, "", 39.0),
    ("GPU Core", TEMPERATURE, GPU, GPU_TEMPERATURE, 41.0),
    ("GPU Memory Junction", TEMPERATURE, GPU, "", 48.0),
    ("GPU Hot Spot", TEMPERATURE, GPU, "", 51.0),
    ("GPU Fan 1", FAN, GPU, "", 0.0),
    ("GPU Fan 2", FAN, GPU, "", 0.0),
    ("Composite Temperature", TEMPERATURE, NVME, "", 37.0),
    ("Temperature #1", TEMPERATURE, NVME, "", 37.0),
    ("Temperature #2", TEMPERATURE, NVME, "", 45.0),
    ("Temperature", TEMPERATURE, HDD, "", 42.0),
]
NEW_IDS = [
    "/lpc/nct6798d/0/temperature/0",
    "/lpc/nct6798d/0/temperature/1",
    "/lpc/nct6798d/0/temperature/2",
    "/lpc/nct6798d/0/fan/0",
    "/lpc/nct6798d/0/fan/1",
    "/lpc/nct6798d/0/fan/6",
    "/intelcpu/0/temperature/0",
    "/intelcpu/0/temperature/24",
    "/intelcpu/0/temperature/25",
    "/intelcpu/0/temperature/26",
    "/gpu-nvidia/0/temperature/0",
    "/gpu-nvidia/0/temperature/2",
    "/gpu-nvidia/0/temperature/1",
    "/gpu-nvidia/0/fan/1",
    "/gpu-nvidia/0/fan/2",
    "/nvme/0/temperature/0",
    "/nvme/0/temperature/1",
    "/nvme/0/temperature/2",
    "/hdd/1/temperature/0",
]


def summary(snapshot) -> list[tuple]:
    return [(s.name, s.kind, s.hardware, s.role, snapshot.value(s)) for s in snapshot.sensors]


def test_the_0_9_layout():
    snapshot = parse_tree(load("data-0.9.6.json"))
    assert summary(snapshot) == EXPECTED
    assert [s.id for s in snapshot.sensors] == NEW_IDS
    assert snapshot.source == "LibreHardwareMonitor"
    assert snapshot.find(role=CPU_TEMPERATURE).id == "/intelcpu/0/temperature/24"
    assert snapshot.find(role=GPU_TEMPERATURE).id == "/gpu-nvidia/0/temperature/0"
    assert snapshot.find().id == "/lpc/nct6798d/0/fan/0"  # the first fan is the default sensor
    assert set(snapshot.values) == set(NEW_IDS)


def test_the_old_layout_with_decimal_commas():
    """No SensorId, Type, RawValue or HardwareId: kinds from the type nodes, values from the formatted text, roles
    from the hardware icons, ids from the path."""
    snapshot = parse_tree(load("data-old-de.json"))
    assert summary(snapshot) == EXPECTED
    assert snapshot.sensors[0].id == "/Sensor/DESKTOP-DEV/ASUS PRIME Z790-P/Nuvoton NCT6798D/Temperatures/Motherboard"
    assert snapshot.sensors[7].id == "/Sensor/DESKTOP-DEV/Intel Core i9-14900KF/Temperatures/CPU Package"
    assert len({s.id for s in snapshot.sensors}) == len(EXPECTED)


def test_the_version_names_the_source():
    tree = load("data-0.9.6.json") | {"Version": "0.9.6.0"}
    assert parse_tree(tree).source == "LibreHardwareMonitor 0.9.6.0"
    assert parse_tree(tree | {"Version": ""}).source == "LibreHardwareMonitor"


@pytest.mark.parametrize("tree", [None, [], "Sensor", 42, {}, {"Text": "Sensor", "Children": None}])
def test_not_a_tree(tree):
    snapshot = parse_tree(tree)
    assert snapshot.sensors == () and snapshot.values == {} and snapshot.source == "LibreHardwareMonitor"


# --- small trees ---
def root(*hardware: dict) -> dict:
    computer = {"Text": "PC", "ImageURL": "images_icon/computer.png", "Children": list(hardware)}
    return {"id": 0, "Text": "Sensor", "Value": "Value", "ImageURL": "", "Children": [computer]}


def hw(name: str, hardware_id: str | None, image: str, *groups: dict) -> dict:
    node = {"Text": name, "Value": "", "ImageURL": f"images_icon/{image}", "Children": list(groups)}
    if hardware_id is not None:
        node["HardwareId"] = hardware_id
    return node


def group(title: str, *sensors: dict) -> dict:
    image = {"Temperatures": "temperature.png", "Fans": "fan.png"}.get(title, title.lower() + ".png")
    return {"Text": title, "Value": "", "ImageURL": f"images_icon/{image}", "Children": list(sensors)}


def sensor(name: str, sensor_id: str | None, sensor_type: str | None, raw: object = None, value: str = "x") -> dict:
    node = {"Text": name, "Value": value, "ImageURL": "images/transparent.png", "Children": []}
    if sensor_id is not None:
        node["SensorId"] = sensor_id
    if sensor_type is not None:
        node["Type"] = sensor_type
    if raw is not None:
        node["RawValue"] = raw
    return node


def temps(hardware_id: str, *names: str) -> dict:
    return group(
        "Temperatures",
        *(sensor(n, f"{hardware_id}/temperature/{i}", "Temperature", 40.0 + i) for i, n in enumerate(names)),
    )


def role_of(snapshot, role: str) -> str | None:
    found = snapshot.find(role=role)
    return found.name if found else None


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["Core (Tctl/Tdie)", "CCD1 (Tdie)", "CCD2 (Tdie)"], "Core (Tctl/Tdie)"),  # Zen 2 and later
        (["Core (Tctl)", "Core (Tdie)", "CCD1 (Tdie)"], "Core (Tdie)"),  # Zen and Zen+ X: Tctl has an offset
        (["Tctl", "Tdie"], "Tdie"),
        (["CCD1 (Tdie)", "Core (Tctl)"], "Core (Tctl)"),
        (["CPU Core #1", "Core Max", "Package"], "Package"),
        (["CPU Core #1", "Core Average", "Core Max"], "Core Max"),
        (["CPU Core #1", "CPU Core #2"], "CPU Core #1"),  # nothing known: the first
        (["P-Core #1", "CPU Package", "Core Max"], "CPU Package"),
    ],
)
def test_the_cpu_temperature_role_best_name_first(names, expected):
    snapshot = parse_tree(root(hw("AMD Ryzen 9", "/amdcpu/0", "cpu.png", temps("/amdcpu/0", *names))))
    assert role_of(snapshot, CPU_TEMPERATURE) == expected
    assert sum(1 for s in snapshot.sensors if s.role) == 1


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["GPU Memory Junction", "GPU Hot Spot", "GPU Core"], "GPU Core"),
        (["GPU Memory Junction", "GPU Hot Spot"], "GPU Hot Spot"),
        (["GPU Memory", "GPU"], "GPU"),
        (["GPU VR SoC", "GPU Memory"], "GPU VR SoC"),
    ],
)
def test_the_gpu_temperature_role_best_name_first(names, expected):
    snapshot = parse_tree(root(hw("AMD Radeon RX 7900 XTX", "/gpu-amd/0", "amd.png", temps("/gpu-amd/0", *names))))
    assert role_of(snapshot, GPU_TEMPERATURE) == expected


def test_only_one_sensor_per_role():
    """Two CPU sockets, an integrated and a discrete GPU: the first best one of each gets the role."""
    tree = root(
        hw("Xeon #1", "/intelcpu/0", "cpu.png", temps("/intelcpu/0", "CPU Core #1", "Core Max")),
        hw("Xeon #2", "/intelcpu/1", "cpu.png", temps("/intelcpu/1", "CPU Package")),
        hw("Xeon #3", "/intelcpu/2", "cpu.png", temps("/intelcpu/2", "CPU Package")),
        hw("Intel UHD Graphics 770", "/gpu-intel-integrated/0", "intel.png", temps("/gpu-intel-integrated/0", "GPU")),
        hw("NVIDIA RTX A6000", "/gpu-nvidia/0", "nvidia.png", temps("/gpu-nvidia/0", "GPU Core")),
    )
    snapshot = parse_tree(tree)
    assert [(s.id, s.role) for s in snapshot.sensors if s.role] == [
        ("/intelcpu/1/temperature/0", CPU_TEMPERATURE),
        ("/gpu-nvidia/0/temperature/0", GPU_TEMPERATURE),
    ]


@pytest.mark.parametrize(
    ("hardware_id", "image", "role"),
    [
        ("/intelcpu/0", "cpu.png", CPU_TEMPERATURE),
        ("/amdcpu/0", "cpu.png", CPU_TEMPERATURE),
        ("/cpu/0", "chip.png", CPU_TEMPERATURE),
        (None, "cpu.png", CPU_TEMPERATURE),  # old layout: the icon tells
        ("/gpu-nvidia/0", "nvidia.png", GPU_TEMPERATURE),
        ("/nvidiagpu/0", "nvidia.png", GPU_TEMPERATURE),  # OpenHardwareMonitor's ids
        ("/atigpu/0", "ati.png", GPU_TEMPERATURE),
        (None, "nvidia.png", GPU_TEMPERATURE),
        (None, "ati.png", GPU_TEMPERATURE),
        ("/lpc/nct6798d/0", "chip.png", ""),
        ("/nvme/0", "hdd.png", ""),
        (None, "hdd.png", ""),
    ],
)
def test_which_hardware_is_a_cpu_or_a_gpu(hardware_id, image, role):
    tree = root(hw("Some hardware", hardware_id, image, group("Temperatures", sensor("Temperature", None, None))))
    assert parse_tree(tree).sensors[0].role == role


def test_controls_loads_and_other_types_are_skipped():
    tree = root(
        hw(
            "Nuvoton NCT6798D",
            "/lpc/nct6798d/0",
            "chip.png",
            group("Fans", sensor("Fan #1", "/lpc/nct6798d/0/fan/0", "Fan", 900.0)),
            group("Controls", sensor("Fan #1", "/lpc/nct6798d/0/control/0", "Control", 45.0)),
            group("Load", sensor("CPU Total", "/lpc/nct6798d/0/load/0", "Load", 12.0)),
            group("Fans", sensor("Pump", "/lpc/nct6798d/0/flow/0", "Flow", 100.0)),  # a type wins over its group
            group("Temperatures", sensor("Odd", "/lpc/nct6798d/0/x/0", "", 1.0)),  # an unknown type, even empty
        )
    )
    assert [s.id for s in parse_tree(tree).sensors] == ["/lpc/nct6798d/0/fan/0"]


def test_duplicates_are_kept_once():
    fan = sensor("Fan #1", "/lpc/nct6798d/0/fan/0", "Fan", 900.0)
    again = sensor("Fan #1 (again)", "/lpc/nct6798d/0/fan/0", "Fan", 1500.0)
    snapshot = parse_tree(root(hw("Chip", "/lpc/nct6798d/0", "chip.png", group("Fans", fan, again))))
    assert [(s.name, snapshot.value(s)) for s in snapshot.sensors] == [("Fan #1", 900.0)]


def test_ids_without_type_or_raw_value():
    """A layout in between: sensor ids, but the kind from the group and the value from the text."""
    tree = root(
        hw(
            "Chip",
            None,
            "chip.png",
            group("Fans", sensor("Fan #1", "/lpc/it8688e/0/fan/0", None, value="1234 RPM")),
            group("Temperatures", sensor("System", "/lpc/it8688e/0/temperature/0", None, value="-")),
        )
    )
    snapshot = parse_tree(tree)
    assert [(s.id, s.kind, s.hardware, snapshot.value(s)) for s in snapshot.sensors] == [
        ("/lpc/it8688e/0/fan/0", FAN, "Chip", 1234.0),
        ("/lpc/it8688e/0/temperature/0", TEMPERATURE, "Chip", None),
    ]


def test_a_raw_value_wins_over_the_text():
    tree = root(
        hw(
            "CPU",
            "/intelcpu/0",
            "cpu.png",
            group("Temperatures", sensor("Core", "/c/0", "Temperature", 45.5, "113.9 °F")),
        )
    )
    assert parse_tree(tree).values == {"/c/0": 45.5}


def test_old_layout_in_fahrenheit():
    tree = root(
        hw(
            "Intel Core i7-8700K",
            None,
            "cpu.png",
            group("Temperatures", sensor("CPU Package", None, None, value="113,0 °F")),
        )
    )
    snapshot = parse_tree(tree)
    [s] = snapshot.sensors
    assert snapshot.value(s) == pytest.approx(45.0) and s.role == CPU_TEMPERATURE


def test_old_layout_skips_sensors_without_a_value_and_groups_of_other_types():
    tree = root(
        hw(
            "Chip",
            None,
            "chip.png",
            group("Fans", sensor("Fan #1", None, None, value=""), sensor("Fan #2", None, None, value="845 RPM")),
            group("Voltages", sensor("Vcore", None, None, value="1,234 V")),
            group("Controls", sensor("Fan #1", None, None, value="45,0 %")),
        )
    )
    assert [s.name for s in parse_tree(tree).sensors] == ["Fan #2"]


def test_old_layout_sub_hardware_names_the_sensors():
    board = hw(
        "ASUS PRIME Z790-P",
        None,
        "mainboard.png",
        hw("Nuvoton NCT6798D", None, "chip.png", group("Fans", sensor("Fan #1", None, None, value="1180 RPM"))),
    )
    [s] = parse_tree(root(board)).sensors
    assert s == SensorInfo(
        "/Sensor/PC/ASUS PRIME Z790-P/Nuvoton NCT6798D/Fans/Fan #1", "Fan #1", FAN, "Nuvoton NCT6798D"
    )


@pytest.mark.parametrize(
    ("value", "number"),
    [
        (45.0, 45.0),
        (1180, 1180.0),
        (-5, -5.0),
        (True, None),
        (False, None),
        (float("nan"), None),
        (float("inf"), None),
        (float("-inf"), None),
        (None, None),
        ([45.0], None),
        ("NaN", None),
        ("Infinity", None),
        ("-", None),
        ("", None),
        ("45.0", 45.0),
        ("45.0 °C", 45.0),
        ("45,0 °C", 45.0),
        ("-5,5 °C", -5.5),
        ("1180 RPM", 1180.0),
        ("113.0 °F", 45.0),
        ("32,0 °F", 0.0),
        ("1e400", 1.0),  # only plain decimals are read
    ],
)
def test_number(value, number):
    result = _number(value)
    if number is None:
        assert result is None
    else:
        assert result == pytest.approx(number) and not math.isnan(result)
