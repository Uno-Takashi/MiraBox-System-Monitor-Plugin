"""NVIDIA GPUs through NVML (nvidia-ml-py's `pynvml`, over the `nvml.dll` / `libnvidia-ml.so` of the driver).

Used on Windows and Linux; on a machine without an NVIDIA driver the gateway lists no GPU and a read gives
NotAvailable.
"""

from .nvml import NvmlGpus

__all__ = ["NvmlGpus"]
