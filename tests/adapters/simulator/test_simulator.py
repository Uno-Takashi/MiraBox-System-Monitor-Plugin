"""The simulated computer (adapters/simulator): every gateway of every scenario, plausible and deterministic."""

import threading

import pytest

from system_monitor.adapters.simulator import (
    GB,
    GPU,
    SCENARIOS,
    SENSORS,
    SimulatedCpu,
    SimulatedSensors,
    _Ticker,
    profile,
    simulated_machine,
    wave,
)
from system_monitor.application.ports import SensorOptions
from system_monitor.application.use_cases import SOURCES as FAMILIES
from system_monitor.domain.errors import NotAvailable, NotFound, SourceOffline
from system_monitor.domain.samples import CPU_TEMPERATURE, FAN, GPU_TEMPERATURE, TEMPERATURE, AdapterInfo, VolumeInfo

READS = 60  # enough reads to go through every wave's period
C = VolumeInfo("C:\\", "C:", True)


def between(value: float, low: float, high: float) -> bool:
    return low - 1e-9 <= value <= high + 1e-9


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_the_machine(scenario):
    machine = simulated_machine(scenario)
    assert machine.platform == "simulator"
    assert machine.sources == {family: f"simulator ({scenario})" for family in FAMILIES}


def test_the_default_scenario_is_the_developers_pc():
    machine = simulated_machine()
    assert machine.sources["cpu"] == "simulator (1)" and machine.gpus.gpus() == [GPU]


@pytest.mark.parametrize("scenario", ["", "2", "Busy", "off"])
def test_an_unknown_scenario(scenario):
    with pytest.raises(ValueError, match="unknown simulator scenario"):
        simulated_machine(scenario)


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_cpu(scenario):
    p, cpu = profile(scenario), simulated_machine(scenario).cpu
    for _ in range(READS):
        s = cpu.read()
        assert between(s.usage, *p.cpu) and s.cores == 32
        assert between(s.core_max, s.usage, 100.0)
        if p.utility_factor:
            assert s.utility == pytest.approx(s.usage * p.utility_factor)
        else:
            assert s.utility is None
        if p.clock:
            assert between(s.clock_mhz, p.clock * 0.9, p.clock)
        else:
            assert s.clock_mhz is None


def test_minimal_is_not_windows_and_has_no_clock():
    s = simulated_machine("minimal").cpu.read()
    assert s.utility is None and s.clock_mhz is None


def test_busy_cpu_is_busy():
    s = simulated_machine("busy").cpu.read()
    assert s.usage >= 84 and s.utility > 100  # Task Manager's utility passes 100 % in turbo
    assert s.core_max == 100.0


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_memory(scenario):
    p, memory = profile(scenario), simulated_machine(scenario).memory
    for _ in range(READS):
        s = memory.read()
        assert s.total == p.memory_total and between(s.percent, *p.memory)
        assert s.used == int(s.total * s.percent / 100) and 0 < s.used < s.total and s.swap_percent == 3.6


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_disks(scenario):
    p, disks = profile(scenario), simulated_machine(scenario).disks
    volumes = disks.volumes()
    assert volumes[0] == C and [v for v in volumes if v.system] == [C]
    for volume in volumes * 10:
        s = disks.read(volume.id)
        assert s.volume == volume and 0 < s.free < s.total and between(s.used_percent, 0, 100)
        assert s.free == int(s.total * (100 - s.used_percent) / 100)
        assert between(s.activity, *p.disk_activity)
        assert s.read_rate == pytest.approx(s.activity * 1.2e6) and s.write_rate == pytest.approx(s.read_rate * 0.3)
        assert between(s.temperature, 20, 70) and s.drive.endswith("(simulated)")
    assert disks.read("").volume == C
    with pytest.raises(NotFound, match="Z:"):
        disks.read("Z:\\")


def test_volumes_per_scenario():
    assert [v.id for v in simulated_machine("1").disks.volumes()] == ["C:\\", "D:\\", "E:\\"]
    assert simulated_machine("minimal").disks.volumes() == [C]
    with pytest.raises(NotFound):
        simulated_machine("minimal").disks.read("D:\\")
    assert simulated_machine("busy").disks.read("").used_percent == 96.2  # C: almost full
    assert simulated_machine("1").disks.read("").used_percent == 61.4


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_network(scenario):
    p, network = profile(scenario), simulated_machine(scenario).network
    assert network.adapters() == [AdapterInfo("Ethernet", "Ethernet")]
    for _ in range(READS):
        everything, ethernet = network.read(""), network.read("Ethernet")
        assert everything.adapter == AdapterInfo("", "All adapters")
        assert ethernet.adapter == AdapterInfo("Ethernet", "Ethernet")
        for s in (everything, ethernet):
            assert between(s.down_rate, *p.net_down) and between(s.up_rate, *p.net_up) and s.link_mbps == 1000.0
    with pytest.raises(NotFound, match="Wi-Fi"):
        network.read("Wi-Fi")


@pytest.mark.parametrize("scenario", ["1", "busy"])
def test_gpu(scenario):
    p, gpus = profile(scenario), simulated_machine(scenario).gpus
    assert gpus.gpus() == [GPU]
    for _ in range(READS):
        s = gpus.read("")
        assert s.gpu == GPU and gpus.read(GPU.id).gpu == GPU
        assert between(s.usage, *p.gpu) and between(s.temperature, *p.gpu_temp)
        assert 0 < s.memory_used < s.memory_total == 24 * GB
        assert between(s.fan_rpm, *p.gpu_fan) and s.fan_percent == pytest.approx(s.fan_rpm / 30)
        assert 0 < s.power_w <= s.power_limit_w == 450.0 and between(s.clock_mhz, 210, 3000)  # idle to boost
    with pytest.raises(NotFound, match="nvml:GPU-other"):
        gpus.read("nvml:GPU-other")


def test_busy_gpu_is_hot():
    s = simulated_machine("busy").gpus.read("")
    assert s.usage >= 88 and s.temperature >= 81 and s.fan_rpm >= 1900


def test_minimal_has_no_gpu():
    gpus = simulated_machine("minimal").gpus
    assert gpus.gpus() == []
    for gpu_id in ("", GPU.id):
        with pytest.raises(NotAvailable):
            gpus.read(gpu_id)


@pytest.mark.parametrize("scenario", ["1", "busy"])
def test_sensors(scenario):
    p, machine = profile(scenario), simulated_machine(scenario)
    sensors = machine.sensors(SensorOptions())
    assert machine.sensors(SensorOptions(lhm=True, lhm_port=9000)) is sensors  # one source, whatever the options
    for _ in range(READS):
        snapshot = sensors.read()
        assert snapshot.sensors == SENSORS and snapshot.source == "simulated LibreHardwareMonitor"
        assert set(snapshot.values) == {s.id for s in SENSORS}
        for s in snapshot.sensors:
            value = snapshot.value(s)
            assert between(value, 500, 2000) if s.kind == FAN else between(value, 20, 110)
        cpu, gpu = snapshot.find(role=CPU_TEMPERATURE), snapshot.find(role=GPU_TEMPERATURE)
        assert between(snapshot.value(cpu), *p.cpu_temp) and between(snapshot.value(gpu), *p.gpu_temp)
    assert [s.kind for s in snapshot.ordered()] == [FAN, FAN, TEMPERATURE, TEMPERATURE, TEMPERATURE]


def test_sensors_offline():
    sensors = simulated_machine("1").sensors(SensorOptions())
    sensors.offline = True
    with pytest.raises(SourceOffline):
        sensors.read()
    sensors.offline = False
    assert sensors.read().sensors == SENSORS


def test_minimal_has_no_sensor_source():
    with pytest.raises(NotAvailable, match="no sensor source"):
        simulated_machine("minimal").sensors(SensorOptions())


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_the_same_scenario_gives_the_same_values(scenario):
    def run() -> list[object]:
        m = simulated_machine(scenario)
        out: list[object] = []
        for _ in range(20):
            out += [m.cpu.read(), m.memory.read(), m.disks.read(""), m.network.read("")]
            if scenario != "minimal":
                out += [m.gpus.read(""), m.sensors(SensorOptions()).read().values]
        return out

    first = run()
    assert first == run()
    usages = [s.usage for s in first[:: 6 if scenario != "minimal" else 4]]
    assert len(set(usages)) > 10  # the values move


def test_the_sensor_source_has_its_own_ticker():
    """Reading sensors does not change the CPU's sequence."""
    a, b = simulated_machine("1"), simulated_machine("1")
    for _ in range(5):
        b.sensors(SensorOptions()).read()
    assert [a.cpu.read() for _ in range(5)] == [b.cpu.read() for _ in range(5)]


def test_gateways_of_one_machine_share_a_ticker():
    p, ticker = profile("1"), _Ticker()
    assert SimulatedCpu(p, ticker).read().usage == pytest.approx(wave(1, *p.cpu))
    assert SimulatedCpu(p, ticker).read().usage == pytest.approx(wave(2, *p.cpu))
    assert SimulatedSensors(p, _Ticker()).read().values[SENSORS[2].id] == pytest.approx(wave(1, *p.cpu_temp, period=19))


def test_the_ticker_counts_every_read_across_threads():
    ticker = _Ticker()
    threads = [threading.Thread(target=lambda: [ticker.tick() for _ in range(1000)]) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert ticker.tick() == 8001


@pytest.mark.parametrize(("low", "high"), [(0, 100), (18, 45), (1e3, 3e4), (-10, 10)])
@pytest.mark.parametrize("period", [1.0, 5.3, 17.0, 40.0])
@pytest.mark.parametrize("phase", [0.0, 0.25, 0.5, 0.9])
def test_wave_stays_within_its_bounds(low, high, period, phase):
    assert all(low <= wave(n, low, high, period, phase) <= high for n in range(400))


@pytest.mark.parametrize("period", [7.0, 9.0, 11.0, 13.0, 17.0, 19.0, 23.0, 29.0, 31.0, 40.0])  # the simulator's
def test_wave_uses_its_range(period):
    values = [wave(n, 1e3, 3e4, period) for n in range(1, 400)]
    assert min(values) < 1e3 + 0.2 * 29e3 and max(values) > 3e4 - 0.2 * 29e3


def test_wave_clamps_and_a_flat_range():
    assert {wave(n, 5, 5) for n in range(50)} == {5.0}
    assert wave(0, 0, 100) == 50.0
    xs = [wave(n, 0, 1, period=4.0, phase=0.0) for n in range(200)]
    assert min(xs) >= 0.0 and max(xs) <= 1.0
